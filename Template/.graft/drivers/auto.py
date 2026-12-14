"""Drive an open Gemini or ChatGPT tab through the local CDP endpoint."""

import json
import time

from core.config import ConfigError, load_settings
from drivers.base import BaseDriver
from drivers.cdp import (CDP_EVALUATE_TIMEOUT, AutoTurnError, CDPConnection, CDPConnectionError, CDPTimeoutError,
                         ChatResponseTimeout, PromptSubmissionError, browser_connection, close_provider_tabs, page_targets)
from drivers.composer import (CHATGPT_BUTTON_DIAGNOSTICS, CHATGPT_FOCUSED, CHATGPT_PASTE_STATUS, CHATGPT_POST_SEND,
                              CHATGPT_SEND, CLICK_SEND, FILL_COMPOSER, FOCUS_COMPOSER, OPEN_UPLOAD, PROVIDER_EDITORS,
                              UPLOAD_READY_TO_SEND, locate_chatgpt, prepare_composer)
from drivers.provider_tabs import ordered_provider_tabs
from drivers.targets import PROVIDER_PAGES, matches_provider


_PROVIDERS = {
    "gemini": {
        "hosts": PROVIDER_PAGES["gemini"][1],
        "editor": PROVIDER_EDITORS["gemini"],
        "send": ('button.send-button, button[aria-label*="Send" i], button[aria-label*="Gửi" i], '
                 'button:has(mat-icon[fonticon="send"], mat-icon[data-mat-icon-name="send"])'),
        "stop": "button.stop-button, button[aria-label='Stop response'], button[aria-label='Stop generating']",
        "responses": "model-response",
    },
    "chatgpt": {
        "hosts": PROVIDER_PAGES["chatgpt"][1],
        "primary": "#prompt-textarea",
        "editor": PROVIDER_EDITORS["chatgpt"],
        "send": ("button#composer-submit-button", 'button[data-testid="send-button"]',
                 'button[aria-label*="Send" i], button[aria-label*="Gửi" i]'),
        "stop": 'button[data-testid="stop-button"], button[aria-label*="Stop" i]',
        "responses": "[data-message-author-role='assistant']",
    },
}

_READ_RESPONSE = """
    const replies = document.querySelectorAll(provider.responses);
    const last = replies[replies.length - 1];
    const body = last?.querySelector('.response-content, .markdown') || last;
    function render(node) {
        if (node.nodeType === Node.TEXT_NODE) return node.nodeValue;
        if (node.nodeType !== Node.ELEMENT_NODE || node.matches('button, svg')) return '';
        if (node.matches('br')) return '\\n';
        if (node.matches('pre')) return '\\n' + (node.querySelector('code') || node).textContent + '\\n';
        const text = Array.from(node.childNodes, render).join('');
        return node.matches('p, div, li') ? text + '\\n' : text;
    }
    return {count: replies.length, text: body ? render(body).trimEnd() : '',
            busy: Boolean(document.querySelector(provider.stop))};
"""

_CHATGPT_INTERRUPTION = """
    function interruption() {
        const buttons = Array.from(document.querySelectorAll('button, [role="button"]'))
            .filter(button => button.getClientRects().length && getComputedStyle(button).visibility === 'visible');
        const label = button => [button.innerText, button.getAttribute('aria-label'),
            button.getAttribute('data-testid')].filter(Boolean).join(' ').trim();
        const continueButton = buttons.find(button =>
            /continue generating|continue-generating|tiếp tục tạo/i.test(label(button)));
        if (continueButton) return {kind: 'continue', button: continueButton};
        const choice = buttons.find(button => /prefer (this )?response|choose (this )?response|select (this )?response|response [ab12]|thích phản hồi này/i.test(label(button)));
        if (choice && /which response do you prefer|bạn thích phản hồi nào/i.test(document.body?.textContent ?? '')) {
            return {kind: 'comparison', button: choice};
        }
        return null;
    }
"""

_RESOLVE_CHATGPT_INTERRUPTION = _CHATGPT_INTERRUPTION + """
    const current = interruption();
    if (!current?.button || current.kind !== prompt || current.button.disabled ||
        current.button.getAttribute('aria-disabled') === 'true') return false;
    current.button.click();
    return true;
"""

_READ_CHATGPT_RESPONSE = _CHATGPT_INTERRUPTION + """
    const replies = document.querySelectorAll('[data-message-author-role="assistant"]');
    const last = replies[replies.length - 1];
    const users = document.querySelectorAll('[data-message-author-role="user"]');
    const code = last ? Array.from(last.querySelectorAll('pre code'), block => block.textContent).join('\\n') : '';
    function render(node) {
        if (node.nodeType === Node.TEXT_NODE) return node.nodeValue;
        if (node.nodeType !== Node.ELEMENT_NODE ||
            node.matches('button, svg, [role="toolbar"], [aria-hidden="true"]')) return '';
        if (node.matches('pre')) return '\\n' + (node.querySelector('code') ?? node).textContent + '\\n';
        if (node.matches('br')) return '\\n';
        const text = Array.from(node.childNodes, render).join('');
        return node.matches('p, div, li') ? text + '\\n' : text;
    }
    return {count: replies.length, userCount: users.length,
            assistantId: last?.getAttribute('data-message-id') ?? '',
            userId: users[users.length - 1]?.getAttribute('data-message-id') ?? '',
            text: last ? render(last).trimEnd() : '', code, interruption: interruption()?.kind ?? '',
            busy: Boolean(document.querySelector(provider.stop))};
"""

_READY_TIMEOUT = 5
_SEND_TIMEOUT = 2
_CHATGPT_SEND_TIMEOUT = 2.5
_CHATGPT_POST_SEND_TIMEOUT = 3
_CHATGPT_SETTLEMENT_INTERVAL = 0.5
_COMPOSER_INTERVAL = 0.1
_RESPONSE_INTERVAL = 0.6
_RESPONSE_STABLE_TIME = 2


class AutoDriver(BaseDriver):
    name = "auto"

    def __init__(self, *, target_id=None, excluded_targets=(), checkpoint=None, progress=None, clock=None):
        settings = load_settings()
        self.port = settings["cdp_port"]
        self.provider = settings["provider"]
        self.response_timeout = settings["response_timeout"]
        self.start_timeout = settings["start_timeout"]
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ConfigError("cdp_port must be an integer from 1 to 65535")
        if not isinstance(self.provider, str) or self.provider not in _PROVIDERS:
            raise ConfigError("provider must be 'gemini' or 'chatgpt'")
        self._connection = None
        self._page_path = None
        page_targets(self.port)
        self._target_id = target_id
        self._excluded_targets = excluded_targets
        self._checkpoint = checkpoint if checkpoint is not None else lambda: None
        self._progress = progress
        self._clock = clock if clock is not None else lambda: time.monotonic()
        self._images_pending = False
        self._chatgpt_sent_at = None
        self._chatgpt_started = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def activate_tab(self):
        if self._connection is None:
            self._connect()

    def _connect(self):
        last_error = None
        targets = page_targets(self.port)
        deadline = time.monotonic() + 8
        while self._target_id and not any(tab.get("id") == self._target_id and
                                          matches_provider(tab.get("url"), self.provider) for tab in targets):
            self._checkpoint()
            if time.monotonic() >= deadline:
                raise CDPConnectionError("The GRAFT-BTW tab did not navigate to the selected provider")
            time.sleep(0.2)
            targets = page_targets(self.port)
        if self._target_id:
            targets = [tab for tab in targets if tab.get("id") == self._target_id]
        excluded = () if self._target_id else self._excluded_targets
        for target, path in ordered_provider_tabs(self.port, targets, self.provider, excluded=excluded,
                                                checkpoint=self._checkpoint):
            target_id = target["id"]
            try:
                if not self._target_id:
                    with browser_connection(self.port) as browser:
                        browser.call("Target.activateTarget", targetId=target_id)
                        self._open_page(path)
                        close_provider_tabs(self.port, browser, self.provider, keep=target_id, excluded=self._excluded_targets)
                else:
                    self._open_page(path)
                return
            except CDPConnectionError as error:
                self.close()
                last_error = error
        if last_error is not None:
            raise last_error
        raise CDPConnectionError(f"No open {self.provider} tab with a loopback CDP WebSocket on port {self.port}")

    def _open_page(self, path, *, deadline=None):
        options = {"timeout": self._evaluation_budget(deadline)} if deadline is not None else {}
        connection = CDPConnection(self.port, path, **options)
        try:
            if not self._target_id:
                options = {"response_timeout": self._evaluation_budget(deadline)} if deadline is not None else {}
                connection.call("Page.bringToFront", **options)
        except BaseException:
            connection.close()
            raise
        self._connection = connection
        self._page_path = path

    def _evaluate(self, body, prompt=None, *, retry_timeout=False, deadline=None, **options):
        self._checkpoint()
        if self._connection is None:
            if self._page_path is not None and deadline is not None:
                self._open_page(self._page_path, deadline=deadline)
            else:
                self._connect()
        provider = json.dumps(_PROVIDERS[self.provider])
        script = f"""((provider, prompt) => {{
            if (location.protocol !== 'https:' || !provider.hosts.includes(location.hostname))
                return {{graftError: 'The CDP tab navigated away from the configured provider'}};
            {body}
        }})({provider}, {json.dumps(prompt)})"""
        params = {"expression": script, "awaitPromise": False, "returnByValue": True, **options}
        if deadline is not None:
            params["response_timeout"] = self._evaluation_budget(deadline)
        try:
            response = self._connection.call("Runtime.evaluate", **params)
        except CDPTimeoutError:
            if not retry_timeout or self._page_path is None:
                raise
            if self._progress is not None:
                self._progress(f"{self.provider} DOM check timed out; retrying once")
            self.close()
            remaining = self._evaluation_budget(deadline) if deadline is not None else 0.8
            time.sleep(min(0.8, remaining))
            self._checkpoint()
            self._open_page(self._page_path, deadline=deadline)
            if deadline is not None:
                params["response_timeout"] = self._evaluation_budget(deadline)
            response = self._connection.call("Runtime.evaluate", **params)
        if not isinstance(response, dict) or "exceptionDetails" in response:
            raise CDPConnectionError("CDP could not access the chat page")
        result = response.get("result")
        if not isinstance(result, dict) or "value" not in result:
            raise CDPConnectionError("CDP returned no value from the chat page")
        value = result["value"]
        if isinstance(value, dict) and "graftError" in value:
            raise CDPConnectionError(value["graftError"])
        return value

    def _evaluation_budget(self, deadline):
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise CDPTimeoutError("The deadline for checking the chat page expired")
        return min(CDP_EVALUATE_TIMEOUT, remaining)

    @staticmethod
    def _validate_response(response):
        if (
            not isinstance(response, dict)
            or type(response.get("count")) is not int
            or not isinstance(response.get("text"), str)
            or type(response.get("busy")) is not bool
            or not isinstance(response.get("code", ""), str)
            or not isinstance(response.get("interruption", ""), str)
        ):
            raise CDPConnectionError("CDP returned an invalid chat response")
        return response

    def _response_script(self):
        return _READ_CHATGPT_RESPONSE if self.provider == "chatgpt" else _READ_RESPONSE

    def _read_response(self, **options):
        return self._validate_response(self._evaluate(self._response_script(), retry_timeout=True, **options))

    def _poll_composer(self, script, timeout, *, retry_timeout=False):
        deadline = self._clock() + timeout
        result = {"ready": False, "reason": "the composer did not respond"}
        while (remaining := deadline - self._clock()) > 0:
            sample = self._evaluate(script, retry_timeout=retry_timeout)
            if not isinstance(sample, dict) or type(sample.get("ready")) is not bool:
                raise CDPConnectionError("CDP returned an invalid composer status")
            result = sample
            if result["ready"]:
                break
            time.sleep(max(0, min(_COMPOSER_INTERVAL, deadline - self._clock())))
        return result

    def page_command(self, method, **params):
        self.activate_tab()
        return self._connection.call(method, **params)

    def wait_for_page(self, url, loader_id=None):
        deadline = self._clock() + 15
        script = f"""(() => {{
            const target = new URL({json.dumps(url)});
            return document.readyState === 'complete' && location.origin === target.origin &&
                location.pathname.replace(/\\/$/, '') === target.pathname.replace(/\\/$/, '');
        }})()"""
        while self._clock() < deadline:
            self._checkpoint()
            if loader_id is not None:
                tree = self.page_command("Page.getFrameTree", response_timeout=self._evaluation_budget(deadline))
                if tree.get("frameTree", {}).get("frame", {}).get("loaderId") != loader_id:
                    time.sleep(0.1)
                    continue
            value = self.page_command("Runtime.evaluate", expression=script, awaitPromise=False,
                                      returnByValue=True, response_timeout=self._evaluation_budget(deadline))
            if value.get("result", {}).get("value") is True:
                return
            time.sleep(0.1)
        raise CDPTimeoutError(f"The new {self.provider} chat page did not finish loading")

    def attach_images(self, files):
        if not files:
            return
        self.activate_tab()
        if self._connection.set_file_inputs(files):
            self._images_pending = True
            return
        self._evaluate(OPEN_UPLOAD)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self._checkpoint()
            if self._connection.set_file_inputs(files):
                self._images_pending = True
                return
            time.sleep(0.2)
        raise CDPConnectionError(f"Could not find the image upload input for {self.provider}")

    def _settled_chatgpt_composer(self):
        script = locate_chatgpt(self._response_script())
        deadline = self._clock() + _READY_TIMEOUT
        ready = self._evaluate(script, False, retry_timeout=True, deadline=deadline)
        while deadline - self._clock() >= _CHATGPT_SETTLEMENT_INTERVAL:
            time.sleep(_CHATGPT_SETTLEMENT_INTERVAL)
            ready = self._evaluate(script, True, retry_timeout=True, deadline=deadline)
            if ready["ready"]:
                return ready
        raise CDPConnectionError(f"ChatGPT composer was not ready: {ready.get('reason')}")

    def _focus_chatgpt(self, ready):
        self._connection.click(ready["x"], ready["y"])
        if self._evaluate(CHATGPT_FOCUSED, retry_timeout=True) is not True:
            raise CDPConnectionError("ChatGPT composer did not receive focus")

    def _insert_chatgpt(self, prompt):
        self._connection.call("Input.insertText", text=prompt)
        status = self._evaluate(CHATGPT_PASTE_STATUS, prompt, retry_timeout=True)
        if status == "verified":
            time.sleep(0.4)
            status = self._evaluate(CHATGPT_PASTE_STATUS, prompt, retry_timeout=True)
        return status

    def _paste_chatgpt(self, prompt, *, clear_draft):
        if clear_draft:
            self._connection.key("a", "KeyA", 65, modifiers=2)
            self._connection.key("Backspace", "Backspace", 8)
        status = self._insert_chatgpt(prompt)
        if status in {"empty", "unavailable"}:
            time.sleep(0.5)
            self._focus_chatgpt(self._settled_chatgpt_composer())
            status = self._evaluate(CHATGPT_PASTE_STATUS, prompt, retry_timeout=True)
            if status == "empty":
                status = self._insert_chatgpt(prompt)
        if status != "verified":
            raise PromptSubmissionError("ChatGPT did not retain the pasted prompt after checking the composer")

    def _send_chatgpt(self, prompt):
        self._chatgpt_sent_at = None
        self._chatgpt_started = False
        ready = self._settled_chatgpt_composer()
        self._baseline = self._validate_response(ready.get("baseline"))
        self._focus_chatgpt(ready)
        self._paste_chatgpt(prompt, clear_draft=ready["draft"])
        if self._images_pending and not self._poll_composer(UPLOAD_READY_TO_SEND, 15, retry_timeout=True)["ready"]:
            raise CDPConnectionError("ChatGPT did not finish preparing the image attachment")
        button_mode = "mouse"
        last_error = None
        for _ in range(2):
            try:
                baseline = {**self._baseline, "allowEmpty": self._chatgpt_sent_at is not None}
                button = self._wait_chatgpt_send(baseline)
                if button["state"] == "submitted":
                    self._chatgpt_started = button["started"]
                    return
                mode = button_mode if button["state"] == "ready" else "enter"
                started = self._clock()
                outcome = self._evaluate(CHATGPT_SEND, {**baseline, "mode": mode, "draft": prompt},
                                         deadline=started + _CHATGPT_POST_SEND_TIMEOUT)
                state = outcome["state"]
                if state == "submitted":
                    self._chatgpt_started = outcome["started"]
                    return
                if state in {"ready", "focused", "clicked"}:
                    self._chatgpt_sent_at = started
                if state == "ready":
                    button_mode = "dom"
                    self._connection.click(outcome["x"], outcome["y"], timeout=_CHATGPT_POST_SEND_TIMEOUT)
                elif state == "focused":
                    self._connection.key("Enter", "Enter", 13, modifiers=0, timeout=_CHATGPT_POST_SEND_TIMEOUT)
                elif state != "clicked":
                    continue
            except CDPConnectionError as error:
                last_error = error
                self.close()
            # Verify even when CDP failed to acknowledge a click or key press.
            try:
                if self._verify_chatgpt_send():
                    return
            except CDPConnectionError as error:
                last_error = error
                self.close()
        diagnostics = self._chatgpt_button_diagnostics()
        if last_error is not None:
            diagnostics.append(f"CDP: {last_error}")
        raise PromptSubmissionError("ChatGPT could not send the prompt after 2 attempts", diagnostics=diagnostics)

    def _wait_chatgpt_send(self, baseline):
        deadline = self._clock() + _CHATGPT_SEND_TIMEOUT
        while self._clock() < deadline:
            try:
                button = self._evaluate(CHATGPT_SEND, baseline, retry_timeout=True, deadline=deadline)
            except CDPTimeoutError:
                self.close()
                break
            if button["state"] in {"ready", "submitted"}:
                return button
            time.sleep(max(0, min(_COMPOSER_INTERVAL, deadline - self._clock())))
        return {"state": "unavailable"}

    def _chatgpt_button_diagnostics(self):
        try:
            buttons = self._evaluate(CHATGPT_BUTTON_DIAGNOSTICS, deadline=self._clock() + _CHATGPT_POST_SEND_TIMEOUT)
        except CDPConnectionError as error:
            return [f"Could not inspect ChatGPT composer buttons: {error}"]
        return [f"ChatGPT composer buttons ({len(buttons)}):",
                *(json.dumps(button, ensure_ascii=False) for button in buttons)]

    def _verify_chatgpt_send(self):
        deadline = self._clock() + _CHATGPT_POST_SEND_TIMEOUT
        baseline = {**self._baseline, "allowEmpty": self._chatgpt_sent_at is not None}
        while self._clock() < deadline:
            try:
                result = self._evaluate(CHATGPT_POST_SEND, baseline, retry_timeout=True, deadline=deadline)
            except CDPTimeoutError:
                self.close()
                break
            if result["ready"]:
                self._chatgpt_started = result["started"]
                return True
            time.sleep(max(0, min(_COMPOSER_INTERVAL, deadline - self._clock())))
        return False

    def send_prompt(self, prompt):
        self.activate_tab()
        if self.provider == "chatgpt":
            try:
                self._send_chatgpt(prompt)
            finally:
                self._images_pending = False
            return
        prepared = self._poll_composer(prepare_composer(self._response_script()), _READY_TIMEOUT, retry_timeout=True)
        if not prepared["ready"]:
            raise CDPConnectionError(f"{self.provider} composer was not ready within 5 seconds: {prepared.get('reason')}")
        self._baseline = self._validate_response(prepared.get("baseline"))
        if self._evaluate(FILL_COMPOSER, prompt) is not True:
            raise CDPConnectionError(f"Could not fill the {self.provider} chat editor")

        wait_time = 15 if self._images_pending else _SEND_TIMEOUT
        self._images_pending = False
        submitted = self._poll_composer(CLICK_SEND, wait_time)
        if submitted["ready"]:
            return
        enter = submitted.get("enter") is True
        if self.provider == "gemini":
            enter = self._evaluate(FOCUS_COMPOSER) is True
        if enter:
            self._connection.key("Enter", "Enter", 13)
            return
        raise CDPConnectionError(f"Could not send the {self.provider} prompt: {submitted.get('reason')}")

    def receive_response(self, *, prefer_code=True):
        try:
            return self._receive_response(prefer_code=prefer_code)
        except AutoTurnError:
            raise
        except CDPConnectionError as error:
            if self.provider == "chatgpt" and self._chatgpt_sent_at is not None:
                raise AutoTurnError(f"Could not read the submitted ChatGPT turn: {error}") from error
            raise

    def _receive_response(self, *, prefer_code):
        started = self._clock()
        chatgpt = self.provider == "chatgpt"
        sent_at = self._chatgpt_sent_at if chatgpt and self._chatgpt_sent_at is not None else started
        deadline = sent_at + self.response_timeout
        start_deadline = sent_at + self.start_timeout
        reply_started = self._chatgpt_started
        previous = None
        handled = None
        changed = started
        report = self._progress if self._progress is not None else print
        report(f"Waiting for {self.provider} response...")
        while (now := self._clock()) < deadline:
            poll_deadline = min(deadline, start_deadline) if chatgpt and not reply_started else deadline
            if now >= poll_deadline:
                break
            try:
                reply = self._read_response(deadline=poll_deadline)
            except CDPTimeoutError:
                if self._clock() < poll_deadline:
                    raise
                break
            now = self._clock()
            new_reply = reply["count"] > self._baseline["count"]
            if chatgpt:
                reply_id = reply.get("assistantId")
                new_reply = new_reply or bool(reply_id and reply_id != self._baseline.get("assistantId"))
                code = reply.get("code", "")
                text = code if prefer_code and code.strip() else reply["text"]
                complete = not reply["busy"] and bool(text.strip())
                reply_started = reply_started or reply["busy"] or new_reply
                interruption = reply.get("interruption")
                if interruption in {"continue", "comparison"} and (new_reply or interruption == "comparison"):
                    marker = (interruption, reply["count"], reply["text"])
                    if marker != handled and self._evaluate(_RESOLVE_CHATGPT_INTERRUPTION, interruption,
                                                            deadline=deadline):
                        handled = marker
                    previous = None
                else:
                    handled = None
                    snapshot = (reply["count"], reply_id, text) if new_reply and complete else None
                    if snapshot is not None and snapshot == previous:
                        report(f"Response received in {now - started:.1f}s")
                        return text
                    previous = snapshot
            else:
                complete = not reply["busy"] and bool(reply["text"].strip())
                snapshot = (reply["count"], reply["text"])
                if snapshot != previous or reply["busy"]:
                    changed = now
                    previous = snapshot
                fresh = new_reply or reply["text"] != self._baseline["text"]
                if fresh and complete and now - changed >= _RESPONSE_STABLE_TIME:
                    report(f"Response received in {now - started:.1f}s")
                    return reply["text"]
            next_deadline = min(deadline, start_deadline) if chatgpt and not reply_started else deadline
            time.sleep(max(0, min(_RESPONSE_INTERVAL, next_deadline - self._clock())))
        if chatgpt and not reply_started and start_deadline <= deadline:
            raise ChatResponseTimeout(f"ChatGPT did not start responding within {self.start_timeout} seconds after sending")
        if chatgpt:
            raise ChatResponseTimeout(f"ChatGPT did not complete its response within {self.response_timeout} seconds")
        raise CDPConnectionError(f"Timed out waiting for a new {self.provider} reply")
