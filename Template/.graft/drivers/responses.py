"""Poll provider responses, handle interruptions and record ChatGPT diagnostics."""

import json
import time

from core.log_viewer import LiveLog
from core.parser import ParseError, contains_action_tag, fence_code_response, parse_response
from core.project_files import resolve_project_path, write_text_atomic
from drivers.cdp import AutoTurnError, CDPConnectionError, CDPEvaluationError, ChatResponseTimeout
from drivers.composer import CHATGPT_COMPOSER_SCOPE
from drivers.dom_scripts import load_script
from drivers.provider_ui import RETRY_UI, UI_STATUS, ContextWindowFull


_READ_RESPONSE = load_script("gemini_response")
_CHATGPT_INTERRUPTION = load_script("chatgpt_interruption")
_RESOLVE_CHATGPT_INTERRUPTION = _CHATGPT_INTERRUPTION + load_script("resolve_interruption")
_READ_CHATGPT_RESPONSE = _CHATGPT_INTERRUPTION + CHATGPT_COMPOSER_SCOPE + load_script("chatgpt_response")

_DEBUG_CAPTURE_TIMEOUT = 3
_RESPONSE_INTERVAL = 0.6
_RESPONSE_STABLE_TIME = 2
_CHATGPT_DOM_ERROR_LIMIT = 3
_CHATGPT_DEBUG_PATH = ".graft/logs/chatgpt_debug.json"
_CHATGPT_POLL_DEBUG_PATH = ".graft/logs/chatgpt_poll_debug.json"


class ResponsePolling:
    """Track a submitted turn against the baseline captured before sending."""

    @staticmethod
    def _validate_response(response):
        if (
            not isinstance(response, dict)
            or type(response.get("count")) is not int
            or not isinstance(response.get("text"), str)
            or type(response.get("busy")) is not bool
            or not isinstance(response.get("code", ""), str)
            or not isinstance(response.get("interruption", ""), str)
            or type(response.get("userCount", 0)) is not int
            or type(response.get("assistantIndex", -1)) is not int
            or not isinstance(response.get("userId", ""), str)
            or not isinstance(response.get("assistantId", ""), str)
        ):
            raise CDPEvaluationError("CDP returned an invalid chat response")
        return response

    def _response_script(self):
        script = _READ_CHATGPT_RESPONSE if self.provider == "chatgpt" else _READ_RESPONSE
        return (UI_STATUS + "const snapshot = (() => {" + script + "})();\n"
                "snapshot.issue = providerStatus().issue; return snapshot;")

    def _read_response(self, *, debug=False, **options):
        chatgpt = self.provider == "chatgpt"
        context = {"baselineCount": self._baseline["count"], "baselinePath": self._baseline.get("path"),
                   "baselineArticleCount": self._baseline.get("articleCount", 0),
                   "baselinePreCount": self._baseline.get("preCount", 0),
                   "baselineUserCount": self._baseline.get("userCount", 0),
                   "baselineAssistantId": self._baseline.get("assistantId", ""),
                   "baselineUserId": self._baseline.get("userId", ""), "promptSample": self._chatgpt_prompt_sample,
                   "debug": debug} if chatgpt else None
        result = self._evaluate(self._response_script(), context, **options)
        try:
            return self._validate_response(result)
        except CDPEvaluationError as error:
            self._record_runtime_error(error)
            raise

    def _write_chatgpt_debug(self, reason, last_reply, *, started, event, error=None, fresh=True, metrics=None):
        if self._project_dir is None:
            return
        write_event = self._progress if self._progress is not None else LiveLog(self._project_dir).write
        capture = last_reply or {}
        elapsed = round(self._clock() - started, 3)
        if fresh:
            try:
                capture = self._read_response(debug=True, deadline=self._clock() + _DEBUG_CAPTURE_TIMEOUT)
            except CDPConnectionError as capture_error:
                capture = {**capture, "capture_error": str(capture_error)}
        diagnostic = {
            "reason": event,
            "url": capture.get("url") or self._baseline.get("url"),
            "assistant_count": capture.get("count"),
            "baseline_count": self._baseline["count"],
            "assistant_index": capture.get("assistantIndex", -1),
            "composer_button_test_ids": capture.get("composer_button_test_ids", []),
            "pre_code": capture.get("pre_code", ""),
            "cm_content": capture.get("cm_content", ""),
            "pre": capture.get("pre", ""),
            "extracted_text": capture.get("code") or capture.get("text", ""),
            "assistant_outer_html": capture.get("assistant_outer_html", "")[:4000],
        }
        if "capture_error" in capture:
            diagnostic["capture_error"] = capture["capture_error"]
        poll = {
            **diagnostic, "elapsed_sec": elapsed, "current_url": diagnostic["url"],
            "cdp_target_id": self._page_path.rsplit("/", 1)[-1] if self._page_path else self._target_id,
            "blocking_reason": reason, "baseline_assistant_count": diagnostic["baseline_count"],
            "current_assistant_count": diagnostic["assistant_count"], "assistant_raw": capture.get("assistant_raw", ""),
            "candidate_source": capture.get("candidateSource", ""), "composer_idle": capture.get("composerIdle"),
            "document_title": capture.get("document_title"), "article_count": capture.get("article_count"),
            "pre_count": capture.get("pre_count"), "visible_buttons": capture.get("visible_buttons", []),
            "last_pre": capture.get("last_pre", ""),
            "last_article_outer_html": capture.get("last_article_outer_html", "")[:4000],
            "runtime_evaluate_errors": self._chatgpt_runtime_errors.copy(),
        }
        if error is not None:
            poll["error"] = str(error)
        if metrics:
            poll.update(metrics)
            event += " " + " ".join(f"{key}={value}" for key, value in metrics.items())
        snapshots = [(_CHATGPT_POLL_DEBUG_PATH, poll)]
        if event in {"empty extraction", "response timeout"}:
            snapshots.append((_CHATGPT_DEBUG_PATH, diagnostic))
        for relative_path, contents in snapshots:
            try:
                path = resolve_project_path(self._project_dir, relative_path)
                write_text_atomic(path, json.dumps(contents, ensure_ascii=False, indent=2) + "\n")
            except (OSError, ValueError, RuntimeError) as write_error:
                write_event(f"[CHATGPT] Could not save debug log: {write_error}")
            else:
                write_event(f"[CHATGPT] {event}: {relative_path}")

    def receive_response(self, *, prefer_code=True):
        try:
            return self._receive_response(prefer_code=prefer_code)
        except ContextWindowFull:
            raise
        except CDPConnectionError as error:
            self._diagnose_failure(error)
            if isinstance(error, AutoTurnError):
                raise
            raise AutoTurnError(f"Could not read the submitted {self.provider} turn: {error}") from error

    def _receive_response(self, *, prefer_code):
        started = self._clock()
        chatgpt = self.provider == "chatgpt"
        sent_at = self._chatgpt_sent_at if chatgpt and self._chatgpt_sent_at is not None else started
        deadline = sent_at + self.response_timeout
        start_deadline = sent_at + self.start_timeout
        reply_started = self._chatgpt_started
        previous = None
        handled = None
        dom_errors = []
        last_reply = None
        logged_empty = False
        reason = "no_new_assistant"
        changed = started
        retries = 0
        report = self._progress if self._progress is not None else print
        report(f"Waiting for {self.provider} response...")
        while (now := self._clock()) < deadline:
            poll_deadline = min(deadline, start_deadline) if chatgpt and not reply_started else deadline
            if now >= poll_deadline:
                break
            try:
                reply = self._read_response(deadline=poll_deadline)
            except CDPConnectionError as error:
                if isinstance(error, AutoTurnError):
                    raise
                if not isinstance(error, CDPEvaluationError):
                    previous = None
                    if chatgpt:
                        self._write_chatgpt_debug("cdp_error", last_reply, started=started,
                                                  event="poll exception", error=error, fresh=False)
                    self.close()
                    if self._clock() < poll_deadline:
                        retries = self._backoff("CDP connection error", retries, poll_deadline)
                    continue
                if not chatgpt:
                    raise
                previous = None
                reason = "cdp_error"
                dom_errors.append(f"DOM check {len(dom_errors) + 1}: {error}")
                fatal = len(dom_errors) > _CHATGPT_DOM_ERROR_LIMIT
                self._write_chatgpt_debug(reason, last_reply, started=started, event="poll exception",
                                          error=error, fresh=fatal)
                if fatal:
                    raise AutoTurnError(f"ChatGPT response DOM check failed {len(dom_errors)} times in a row",
                                        diagnostics=dom_errors) from error
                time.sleep(max(0, min(_RESPONSE_INTERVAL, poll_deadline - self._clock())))
                continue
            dom_errors.clear()
            now = self._clock()
            issue = reply.get("issue")
            if chatgpt and issue == "context_full":
                raise ContextWindowFull("ChatGPT: Context window full")
            if issue == "rate_limited":
                raise AutoTurnError(f"{self.provider}: rate_limited")
            if issue in {"network_error", "regenerate_needed"}:
                retries = self._backoff(issue, retries, deadline)
                previous = None
                if self._clock() >= deadline:
                    break
                # Recheck after backoff. Only the provider's own recovery button may be clicked.
                recovered = self._evaluate(RETRY_UI, deadline=deadline)
                if recovered.get("issue") == "rate_limited":
                    raise AutoTurnError(f"{self.provider}: rate_limited")
                start_deadline = min(deadline, self._clock() + self.start_timeout)
                time.sleep(min(_RESPONSE_INTERVAL, max(0, deadline - self._clock())))
                continue
            if chatgpt:
                last_reply = reply
                source = reply.get("candidateSource", "")
                candidate_index = reply.get("candidateIndex", reply.get("assistantIndex", -1))
                new_reply = candidate_index >= 0
                code = reply.get("code", "")
                text = reply["text"]
                if prefer_code and contains_action_tag(code):
                    text = fence_code_response(code)
                elif prefer_code and contains_action_tag(text):
                    text = fence_code_response(text)
                complete = bool(text.strip())
                reply_started = reply_started or reply["busy"] or new_reply
                interruption = reply.get("interruption")
                if not new_reply:
                    reason = "no_new_assistant"
                elif reply["busy"]:
                    reason = "stop_still_visible"
                elif interruption:
                    reason = f"interruption_{interruption}"
                elif not (text.strip() or code.strip()):
                    reason = "empty_extract"
                else:
                    reason = "awaiting_idle_confirmation" if complete else "parse_rejected"
                if interruption in {"continue", "comparison"} and (new_reply or interruption == "comparison"):
                    marker = (interruption, reply["count"], reply["text"])
                    try:
                        if marker != handled and self._evaluate(_RESOLVE_CHATGPT_INTERRUPTION, interruption,
                                                                deadline=deadline):
                            handled = marker
                    except CDPConnectionError as error:
                        self._write_chatgpt_debug("cdp_error", reply, started=started, event="poll exception",
                                                  error=error)
                        raise
                    previous = None
                else:
                    handled = None
                    idle = not reply["busy"] and (reply.get("composerIdle") or not reply.get("streaming"))
                    identity = (reply.get("path"), source, candidate_index, reply.get("assistantId"))
                    snapshot = (identity, text) if new_reply and idle else None
                    if snapshot is not None and snapshot == previous:
                        if complete:
                            if prefer_code and "@@@" in text:
                                try:
                                    parse_response(text, enforce_workflow=True)
                                except ParseError as error:
                                    self._write_chatgpt_debug("parse_rejected", reply, started=started,
                                                              event="parse exception", error=error)
                            report(f"Response received in {now - started:.1f}s")
                            return text
                        if not logged_empty and not (text.strip() or code.strip()):
                            self._write_chatgpt_debug("empty_extract", reply, started=started, event="empty extraction")
                            logged_empty = True
                    previous = snapshot
            else:
                new_reply = reply["count"] > self._baseline["count"]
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
        if chatgpt:
            self._write_chatgpt_debug(reason, last_reply, started=started, event="response timeout")
            if not reply_started and start_deadline <= deadline:
                raise ChatResponseTimeout(f"ChatGPT did not start responding within {self.start_timeout} seconds after sending")
            raise ChatResponseTimeout(f"ChatGPT did not complete its response within {self.response_timeout} seconds")
        raise ChatResponseTimeout(f"Timed out waiting for a new {self.provider} reply")
