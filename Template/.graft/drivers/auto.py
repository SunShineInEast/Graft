"""Drive an open Gemini or ChatGPT tab through the local CDP endpoint."""

import json
import time

from core.config import ConfigError, load_settings
from drivers.base import BaseDriver
from drivers.cdp import CDP_COMMAND_TIMEOUT, CDPConnection, CDPConnectionError, browser_connection, debugger_path, page_targets
from drivers.composer import (CHATGPT_CLICK_SEND, CHATGPT_EDITORS, CHATGPT_ENTER_STATUS, CHATGPT_FOCUSED,
                              CLICK_SEND, FILL_COMPOSER, FOCUS_COMPOSER, OPEN_UPLOAD,
                              UPLOAD_READY_TO_SEND, locate_chatgpt, prepare_composer)
from drivers.targets import PROVIDER_PAGES, matches_provider


_PROVIDERS = {
    "gemini": {
        "hosts": PROVIDER_PAGES["gemini"][1],
        "editor": "rich-textarea [contenteditable=true], .ql-editor[contenteditable=true]",
        "send": ('button.send-button, button[aria-label*="Send" i], button[aria-label*="Gửi" i], '
                 'button:has(mat-icon[fonticon="send"], mat-icon[data-mat-icon-name="send"])'),
        "stop": "button.stop-button, button[aria-label='Stop response'], button[aria-label='Stop generating']",
        "responses": "model-response",
    },
    "chatgpt": {
        "hosts": PROVIDER_PAGES["chatgpt"][1],
        "primary": "#prompt-textarea",
        "editor": CHATGPT_EDITORS,
        "send": "button[data-testid='send-button']",
        "stop": "button[data-testid='stop-button']",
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

_READ_CHATGPT_RESPONSE = """
    const replies = document.querySelectorAll(provider.responses);
    const last = replies[replies.length - 1];
    const blocks = last ? [...last.querySelectorAll('pre code')] : [];
    const visible = last?.innerText?.trimEnd() || '';
    let code = '';
    if (blocks.length === 1) {
        const block = blocks[0];
        const pre = block.closest('pre');
        function hasProse(node) {
            if (node.nodeType === Node.TEXT_NODE) return Boolean(node.textContent.trim());
            if (node.nodeType !== Node.ELEMENT_NODE || node === pre ||
                node.matches('button, svg, [role="toolbar"], [aria-hidden="true"]')) return false;
            return Array.from(node.childNodes).some(hasProse);
        }
        if (!hasProse(last) || visible.trim() === (block.innerText ?? '').trim()) code = block.textContent ?? '';
    }
    return {count: replies.length, text: visible || code, code,
            busy: Boolean(document.querySelector(provider.stop))};
"""

_READY_TIMEOUT = 5
_SEND_TIMEOUT = 2
_COMPOSER_INTERVAL = 0.1
_RESPONSE_INTERVAL = 0.6
_RESPONSE_TIMEOUT = 120
_RESPONSE_STABLE_TIME = 2


class AutoDriver(BaseDriver):
    name = "auto"

    def __init__(self, *, target_id=None, excluded_targets=(), checkpoint=None, progress=None, clock=None):
        settings = load_settings()
        self.port = settings["cdp_port"]
        self.provider = settings["provider"]
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ConfigError("cdp_port must be an integer from 1 to 65535")
        if not isinstance(self.provider, str) or self.provider not in _PROVIDERS:
            raise ConfigError("provider must be 'gemini' or 'chatgpt'")
        self._connection = None
        self._targets = page_targets(self.port)
        self._target_id = target_id
        self._excluded_targets = excluded_targets
        self._checkpoint = checkpoint if checkpoint is not None else lambda: None
        self._progress = progress
        self._clock = clock if clock is not None else lambda: time.monotonic()
        self._images_pending = False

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
        targets = self._targets
        deadline = time.monotonic() + 8
        while self._target_id and not any(tab.get("id") == self._target_id and
                                          matches_provider(tab.get("url"), self.provider) for tab in targets):
            self._checkpoint()
            if time.monotonic() >= deadline:
                raise CDPConnectionError("The GRAFT-BTW tab did not navigate to the selected provider")
            time.sleep(0.2)
            targets = page_targets(self.port)
        for target in targets:
            if not matches_provider(target.get("url"), self.provider):
                continue
            try:
                path = debugger_path(target["webSocketDebuggerUrl"], self.port, "page")
            except (AttributeError, KeyError, TypeError, ValueError):
                continue
            target_id = target.get("id") or path.rsplit("/", 1)[-1]
            if not isinstance(target_id, str):
                continue
            if self._target_id and target_id != self._target_id:
                continue
            if not self._target_id and target_id in self._excluded_targets:
                continue
            try:
                if not self._target_id:
                    with browser_connection(self.port) as browser:
                        browser.call("Target.activateTarget", targetId=target_id)
                self._connection = CDPConnection(self.port, path)
                return
            except CDPConnectionError as error:
                last_error = error
        if last_error is not None:
            raise last_error
        raise CDPConnectionError(f"No open {self.provider} tab with a loopback CDP WebSocket on port {self.port}")

    def _evaluate(self, body, prompt=None, **options):
        self._checkpoint()
        if self._connection is None:
            self._connect()
        provider = json.dumps(_PROVIDERS[self.provider])
        script = f"""((provider, prompt) => {{
            if (location.protocol !== 'https:' || !provider.hosts.includes(location.hostname))
                return {{graftError: 'The CDP tab navigated away from the configured provider'}};
            {body}
        }})({provider}, {json.dumps(prompt)})"""
        response = self._connection.call("Runtime.evaluate", expression=script, awaitPromise=False,
                                         returnByValue=True, **options)
        if not isinstance(response, dict) or "exceptionDetails" in response:
            raise CDPConnectionError("CDP could not access the chat page")
        result = response.get("result")
        if not isinstance(result, dict) or "value" not in result:
            raise CDPConnectionError("CDP returned no value from the chat page")
        value = result["value"]
        if isinstance(value, dict) and "graftError" in value:
            raise CDPConnectionError(value["graftError"])
        return value

    @staticmethod
    def _validate_response(response):
        if (
            not isinstance(response, dict)
            or type(response.get("count")) is not int
            or not isinstance(response.get("text"), str)
            or type(response.get("busy")) is not bool
            or not isinstance(response.get("code", ""), str)
        ):
            raise CDPConnectionError("CDP returned an invalid chat response")
        return response

    def _response_script(self):
        return _READ_CHATGPT_RESPONSE if self.provider == "chatgpt" else _READ_RESPONSE

    def _read_response(self, **options):
        return self._validate_response(self._evaluate(self._response_script(), **options))

    def _poll_composer(self, script, timeout):
        deadline = self._clock() + timeout
        result = {"ready": False, "reason": "the composer did not respond"}
        while (remaining := deadline - self._clock()) > 0:
            sample = self._evaluate(script, response_timeout=min(remaining, CDP_COMMAND_TIMEOUT))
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

    def _send_chatgpt(self, prompt):
        ready = self._poll_composer(locate_chatgpt(self._response_script()), _READY_TIMEOUT)
        if not ready["ready"]:
            raise CDPConnectionError(f"ChatGPT composer was not ready: {ready.get('reason')}")
        self._baseline = self._validate_response(ready.get("baseline"))
        self._connection.click(ready["x"], ready["y"])
        if self._evaluate(CHATGPT_FOCUSED) is not True:
            raise CDPConnectionError("ChatGPT composer did not receive focus")
        if ready.get("draft"):
            self._connection.key("a", "KeyA", 65, modifiers=2)
            self._connection.key("Backspace", "Backspace", 8)
        self._connection.call("Input.insertText", text=prompt)
        if self._images_pending and not self._poll_composer(UPLOAD_READY_TO_SEND, 15)["ready"]:
            raise CDPConnectionError("ChatGPT did not finish preparing the image attachment")
        self._connection.key("Enter", "Enter", 13)
        if not self._poll_composer(CHATGPT_ENTER_STATUS, _SEND_TIMEOUT)["ready"]:
            submitted = self._poll_composer(CHATGPT_CLICK_SEND, _SEND_TIMEOUT)
            if not submitted["ready"]:
                raise CDPConnectionError(f"Could not send the ChatGPT prompt: {submitted.get('reason')}")

    def send_prompt(self, prompt):
        self.activate_tab()
        if self.provider == "chatgpt":
            try:
                self._send_chatgpt(prompt)
            finally:
                self._images_pending = False
            return
        prepared = self._poll_composer(prepare_composer(self._response_script()), _READY_TIMEOUT)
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

    def receive_response(self):
        started = self._clock()
        deadline = started + _RESPONSE_TIMEOUT
        previous = None
        changed = started
        displayed = -1
        try:
            while (now := self._clock()) < deadline:
                elapsed = int(now - started)
                if elapsed != displayed:
                    status = f"[AUTO | {self.provider.upper()}] Waiting for response... {elapsed}s"
                    if self._progress is None:
                        print("\r" + status, end="", flush=True)
                    else:
                        self._progress(status)
                    displayed = elapsed
                reply = self._read_response(response_timeout=min(CDP_COMMAND_TIMEOUT, deadline - now))
                now = self._clock()
                new_reply = reply["count"] > self._baseline["count"]
                complete = not reply["busy"] and bool(reply["text"].strip())
                if self.provider == "chatgpt":
                    snapshot = (reply["count"], reply["text"], reply.get("code")) if new_reply and complete else None
                    if snapshot is not None and snapshot == previous:
                        return reply.get("code") or reply["text"]
                    previous = snapshot
                else:
                    snapshot = (reply["count"], reply["text"])
                    if snapshot != previous or reply["busy"]:
                        changed = now
                        previous = snapshot
                    fresh = new_reply or reply["text"] != self._baseline["text"]
                    if fresh and complete and now - changed >= _RESPONSE_STABLE_TIME:
                        return reply["text"]
                time.sleep(max(0, min(_RESPONSE_INTERVAL, deadline - now)))
        finally:
            if self._progress is None:
                print(flush=True)
        raise CDPConnectionError(f"Timed out waiting for a new {self.provider} reply")
