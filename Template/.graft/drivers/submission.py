"""Prepare drafts and confirm ChatGPT and Gemini submissions on an AutoDriver."""

import json
import time

from drivers.cdp import CDP_INSERT_TIMEOUT, AutoTurnError, CDPConnectionError, CDPTimeoutError, PromptSubmissionError
from drivers.composer import (CHATGPT_BUTTON_DIAGNOSTICS, CHATGPT_END, CHATGPT_FOCUSED, CHATGPT_POST_SEND,
                              CHATGPT_SEND, CLICK_SEND, FOCUS_COMPOSER, OPEN_UPLOAD, PASTE_STATUS,
                              UPLOAD_READY_TO_SEND, insertion_status, locate_chatgpt, prepare_composer, prompt_chunks)
from drivers.provider_ui import CONTEXT_GUARD, ContextWindowFull


_READY_TIMEOUT = 5
_SEND_TIMEOUT = 2
_CHATGPT_SEND_TIMEOUT = 2.5
_CHATGPT_POST_SEND_TIMEOUT = 3
_CHATGPT_SETTLEMENT_INTERVAL = 0.5
_COMPOSER_INTERVAL = 0.1


class RetentionError(PromptSubmissionError):
    def __init__(self, metrics):
        super().__init__("chatgpt did not retain the pasted prompt")
        self.metrics = metrics


class PromptSubmission:
    """Send one prompt using the driver's existing CDP connection and clock."""

    def _poll_composer(self, script, timeout, *, retry_timeout=False):
        deadline = self._clock() + timeout
        result = {"ready": False, "reason": "the composer did not respond"}
        while self._clock() < deadline:
            sample = self._evaluate(script, retry_timeout=retry_timeout)
            if not isinstance(sample, dict) or type(sample.get("ready")) is not bool:
                raise CDPConnectionError("CDP returned an invalid composer status")
            result = sample
            if result["ready"]:
                break
            time.sleep(max(0, min(_COMPOSER_INTERVAL, deadline - self._clock())))
        return result

    def attach_images(self, files):
        if not files:
            return
        self.activate_tab()
        if self.provider == "chatgpt":
            # The full-context dialog may block the upload control itself.
            self._composer_step("return {};", None)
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

    def _composer_step(self, script, prompt, **options):
        result = self._evaluate(CONTEXT_GUARD + script, prompt, **options)
        if result.get("issue") == "context_full":
            raise ContextWindowFull("ChatGPT: Context window full")
        return result

    def _settled_chatgpt_composer(self):
        script = locate_chatgpt(self._response_script())
        deadline = self._clock() + _READY_TIMEOUT
        ready = self._composer_step(script, False, retry_timeout=True, deadline=deadline)
        while deadline - self._clock() >= _CHATGPT_SETTLEMENT_INTERVAL:
            time.sleep(_CHATGPT_SETTLEMENT_INTERVAL)
            ready = self._composer_step(script, True, retry_timeout=True, deadline=deadline)
            if ready["ready"]:
                return ready
        raise PromptSubmissionError(f"ChatGPT composer was not ready: {ready.get('reason')}")

    def _focus_chatgpt(self, ready):
        self._connection.click(ready["x"], ready["y"])
        if self._evaluate(CHATGPT_FOCUSED, retry_timeout=True) is not True:
            raise PromptSubmissionError("ChatGPT composer did not receive focus")

    def _retained_chatgpt_draft(self, prompt):
        def normalized(text):
            return " ".join(text.split())

        expected = len(normalized(prompt))
        deadline = self._clock() + 1.5
        script = insertion_status("chatgpt")
        while True:
            sample = self._evaluate(script, deadline=deadline)
            draft = sample.get("draft") or sample.get("innerText") or sample.get("value", "")
            actual = len(normalized(draft))
            if actual and (actual * 4 >= expected * 3 or
                           (sample.get("ready") and len("".join(draft.split())) >= 80)):
                return draft
            remaining = deadline - self._clock()
            if remaining <= 0.15:
                break
            time.sleep(0.15)
        raise RetentionError({
            "expected_length": expected, "innerText_length": len(normalized(sample.get("innerText", ""))),
            "value_length": len(normalized(sample.get("value", ""))), "send_disabled": sample.get("sendDisabled"),
        })

    def _insert_prompt(self, prompt):
        inserted = 0
        for chunk in prompt_chunks(prompt):
            if inserted:
                time.sleep(0.05)
            self._checkpoint()
            if inserted and self.provider == "chatgpt" and self._evaluate(CHATGPT_END) is not True:
                raise PromptSubmissionError("Could not move the ChatGPT caret to the end")
            inserted += len(chunk)
            try:
                self._connection.call("Input.insertText", text=chunk, response_timeout=CDP_INSERT_TIMEOUT)
            except CDPTimeoutError:
                # CDPConnection.call closes the socket on timeout. Reattach to the same tab.
                self.close()
                self.activate_tab()
                if self.provider == "chatgpt" and inserted == len(prompt):
                    return self._retained_chatgpt_draft(prompt)
                status = self._poll_composer(insertion_status(self.provider), _SEND_TIMEOUT)
                draft = status.get("draft", "")
                if inserted < len(prompt) and draft.split() == prompt[:inserted].split():
                    continue
                if status["ready"] and len(draft) * 5 >= len(prompt) * 4:
                    if self._progress:
                        self._progress(f"[CHAT] Insert timeout recovered ({len(draft)}/{len(prompt)} characters)")
                    return draft
                raise
        if self.provider == "chatgpt":
            return self._retained_chatgpt_draft(prompt)
        status = self._evaluate(PASTE_STATUS, prompt, retry_timeout=True)
        if status != "verified":
            raise PromptSubmissionError(f"{self.provider} did not retain the pasted prompt")
        return prompt

    def _paste_chatgpt(self, prompt, *, clear_draft):
        if clear_draft:
            self._connection.key("a", "KeyA", 65, modifiers=2)
            self._connection.key("Backspace", "Backspace", 8)
        return self._insert_prompt(prompt)

    def _send_chatgpt(self, prompt):
        self._chatgpt_sent_at = None
        self._chatgpt_started = False
        self._chatgpt_runtime_errors.clear()
        self._chatgpt_prompt_sample = " ".join(prompt.split())[:120]
        ready = self._settled_chatgpt_composer()
        self._baseline = self._validate_response(ready.get("baseline"))
        if self._baseline.get("issue") == "context_full":
            raise ContextWindowFull("ChatGPT: Context window full")
        if self._baseline.get("issue") == "rate_limited":
            raise AutoTurnError("chatgpt: rate_limited")
        self._focus_chatgpt(ready)
        draft = self._paste_chatgpt(prompt, clear_draft=ready["draft"])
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
                outcome = self._composer_step(CHATGPT_SEND, {**baseline, "mode": mode, "draft": draft, "expected": prompt},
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
            except ContextWindowFull:
                raise
            except CDPConnectionError as error:
                last_error = error
                self.close()
            # Verify even when CDP failed to acknowledge a click or key press.
            try:
                if self._verify_chatgpt_send():
                    return
            except ContextWindowFull:
                raise
            except CDPConnectionError as error:
                last_error = error
                self.close()
        diagnostics = self._chatgpt_button_diagnostics()
        if last_error is not None:
            diagnostics.append(f"CDP: {last_error}")
            raise AutoTurnError("ChatGPT submission could not be confirmed after a CDP error",
                                diagnostics=diagnostics) from last_error
        raise PromptSubmissionError("ChatGPT could not send the prompt after 2 attempts", diagnostics=diagnostics)

    def _wait_chatgpt_send(self, baseline):
        deadline = self._clock() + _CHATGPT_SEND_TIMEOUT
        while self._clock() < deadline:
            try:
                button = self._composer_step(CHATGPT_SEND, baseline, retry_timeout=True, deadline=deadline)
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
            result = self._composer_step(CHATGPT_POST_SEND, baseline, retry_timeout=True, deadline=deadline)
            if result["ready"]:
                self._chatgpt_started = result["started"]
                return True
            time.sleep(max(0, min(_COMPOSER_INTERVAL, deadline - self._clock())))
        return False

    def send_prompt(self, prompt):
        started = self._clock()
        try:
            try:
                self._submit(prompt)
            except CDPConnectionError as error:
                if isinstance(error, AutoTurnError) and not isinstance(error, PromptSubmissionError):
                    raise
                self._diagnose_failure(error)
                if self._progress:
                    self._progress("[CHAT] Retrying prompt once with a cleared composer")
                self._checkpoint()
                self.close()
                self._submit(prompt)
        except ContextWindowFull:
            raise
        except RetentionError as error:
            self._write_chatgpt_debug("retention_failed", None, started=started, event="Retention failed",
                                      error=error, fresh=False, metrics=error.metrics)
            self._diagnose_failure(error)
            raise
        except CDPConnectionError as error:
            self._diagnose_failure(error)
            raise
        finally:
            self._images_pending = False

    def _submit(self, prompt):
        self.activate_tab()
        if self.provider == "chatgpt":
            started = self._clock()
            try:
                self._send_chatgpt(prompt)
            except CDPConnectionError as error:
                if self._chatgpt_runtime_errors:
                    self._write_chatgpt_debug("cdp_error", None, started=started, event="send exception", error=error)
                raise
            return
        prepared = self._poll_composer(prepare_composer(self._response_script()), _READY_TIMEOUT, retry_timeout=True)
        if not prepared["ready"]:
            raise CDPConnectionError(f"{self.provider} composer was not ready within 5 seconds: {prepared.get('reason')}")
        self._baseline = self._validate_response(prepared.get("baseline"))
        if self._baseline.get("issue") == "rate_limited":
            raise AutoTurnError("gemini: rate_limited")
        self._insert_prompt(prompt)

        wait_time = 15 if self._images_pending else _SEND_TIMEOUT
        try:
            submitted = self._poll_composer(CLICK_SEND, wait_time)
        except CDPConnectionError as error:
            raise AutoTurnError(f"Could not confirm Gemini submission: {error}") from error
        if submitted["ready"]:
            return
        if self._evaluate(FOCUS_COMPOSER) is True:
            try:
                self._connection.key("Enter", "Enter", 13)
            except CDPConnectionError as error:
                raise AutoTurnError(f"Could not confirm Gemini submission: {error}") from error
            return
        raise CDPConnectionError(f"Could not send the {self.provider} prompt: {submitted.get('reason')}")
