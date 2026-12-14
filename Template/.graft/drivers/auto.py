"""Drive an open Gemini or ChatGPT tab through the local CDP endpoint."""

import json
import time

from core.config import ConfigError, load_settings
from core.supervisor import Supervisor
from drivers.base import BaseDriver
from drivers.cdp import (CDP_EVALUATE_TIMEOUT, AutoTurnError, CDPConnection, CDPConnectionError, CDPTimeoutError,
                         browser_connection, close_provider_tabs, evaluate_value, page_targets)
from drivers.dom_scripts import load_script
from drivers.provider_tabs import ordered_provider_tabs
from drivers.provider_ui import READ_UI, ContextWindowFull
from drivers.responses import ResponsePolling
from drivers.selectors import PROVIDERS
from drivers.submission import PromptSubmission, RetentionError
from drivers.targets import matches_provider


class AutoDriver(PromptSubmission, ResponsePolling, BaseDriver):
    name = "auto"

    def __init__(self, *, target_id=None, excluded_targets=(), checkpoint=None, progress=None, clock=None, project_dir=None):
        settings = load_settings()
        self.port = settings["cdp_port"]
        self.provider = settings["provider"]
        self.response_timeout = settings["response_timeout"]
        self.start_timeout = settings["start_timeout"]
        self._supervisor = Supervisor(settings) if settings["local_supervisor_url"].strip() else None
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ConfigError("cdp_port must be an integer from 1 to 65535")
        if not isinstance(self.provider, str) or self.provider not in PROVIDERS:
            raise ConfigError("provider must be 'gemini' or 'chatgpt'")
        self._connection = None
        self._page_path = None
        page_targets(self.port)
        self._target_id = target_id
        self._excluded_targets = excluded_targets
        self._checkpoint = checkpoint if checkpoint is not None else lambda: None
        self._progress = progress
        self._project_dir = project_dir
        self._clock = clock if clock is not None else lambda: time.monotonic()
        self._images_pending = False
        self._chatgpt_sent_at = None
        self._chatgpt_started = False
        self._baseline = {"count": 0}
        self._chatgpt_prompt_sample = ""
        self._chatgpt_runtime_errors = []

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
            if self._page_path:
                self._open_page(self._page_path)
            else:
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

    def _record_runtime_error(self, error):
        if self.provider == "chatgpt":
            self._chatgpt_runtime_errors.append(str(error))
            del self._chatgpt_runtime_errors[:-12]

    def _evaluate(self, body, prompt=None, *, retry_timeout=False, deadline=None, **options):
        try:
            return self._evaluate_in_page(body, prompt, retry_timeout=retry_timeout, deadline=deadline, **options)
        except CDPConnectionError as error:
            self._record_runtime_error(error)
            raise

    def _evaluate_in_page(self, body, prompt, *, retry_timeout, deadline, **options):
        self._checkpoint()
        if self._connection is None:
            if self._page_path is not None and deadline is not None:
                self._open_page(self._page_path, deadline=deadline)
            else:
                self._connect()
        provider = json.dumps(PROVIDERS[self.provider])
        script = f"{load_script('evaluate')}({provider}, {json.dumps(prompt)}, (provider, prompt) => {{\n{body}\n}})"
        params = dict(options)
        if deadline is not None:
            params["response_timeout"] = self._evaluation_budget(deadline)
        try:
            value = evaluate_value(self._connection, script, **params)
        except CDPTimeoutError as error:
            if not retry_timeout or self._page_path is None:
                raise
            self._record_runtime_error(error)
            if self._progress is not None:
                self._progress(f"{self.provider} DOM check timed out; retrying once")
            self.close()
            remaining = self._evaluation_budget(deadline) if deadline is not None else 0.8
            time.sleep(min(0.8, remaining))
            self._checkpoint()
            self._open_page(self._page_path, deadline=deadline)
            if deadline is not None:
                params["response_timeout"] = self._evaluation_budget(deadline)
            value = evaluate_value(self._connection, script, **params)
        if isinstance(value, dict) and "graftError" in value:
            raise CDPConnectionError(value["graftError"])
        return value

    def _evaluation_budget(self, deadline):
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise CDPTimeoutError("The deadline for checking the chat page expired")
        return min(CDP_EVALUATE_TIMEOUT, remaining)

    def page_command(self, method, **params):
        self.activate_tab()
        return self._connection.call(method, **params)

    def navigate_chat(self, url):
        """Retry navigation on the same page socket path, before any prompt is sent."""
        retries = 0
        while True:
            try:
                result = self.page_command("Page.navigate", url=url)
                if result.get("errorText"):
                    raise CDPConnectionError(result["errorText"])
                self.wait_for_page(url, result.get("loaderId"))
                return
            except CDPConnectionError as error:
                transient = (isinstance(error, CDPTimeoutError) or isinstance(error.__cause__, OSError)
                             or "net::ERR_" in str(error) or "context was destroyed" in str(error))
                if not transient or not self._page_path or retries >= 2:
                    raise
                self.close()
                retries = self._backoff("navigation error", retries)

    def wait_for_page(self, url, loader_id=None):
        deadline = self._clock() + 15
        script = f"{load_script('page_ready')}({json.dumps(url)})"
        while self._clock() < deadline:
            self._checkpoint()
            if loader_id is not None:
                tree = self.page_command("Page.getFrameTree", response_timeout=self._evaluation_budget(deadline))
                if tree.get("frameTree", {}).get("frame", {}).get("loaderId") != loader_id:
                    time.sleep(0.1)
                    continue
            self.activate_tab()
            if evaluate_value(self._connection, script, response_timeout=self._evaluation_budget(deadline)) is True:
                return
            time.sleep(0.1)
        raise CDPTimeoutError(f"The new {self.provider} chat page did not finish loading")

    def _diagnose_failure(self, error):
        """Check even a disabled composer for quota notices. Never repeat a submitted prompt."""
        status = {}
        try:
            result = self._evaluate(READ_UI, deadline=self._clock() + 2)
            if isinstance(result, dict):
                status = result
        except CDPConnectionError:
            pass
        if self.provider == "chatgpt" and status.get("issue") == "context_full":
            raise ContextWindowFull("ChatGPT: Context window full") from error
        supervisor = self._supervisor
        label = supervisor.classify(self.provider, status.get("buttons", [])) if supervisor else ""
        report = self._progress or print
        if label:
            report(f"[SUPERVISOR] {self.provider}: {label}")
        if "rate_limited" in str(error) or status.get("issue") == "rate_limited" or label == "rate_limited":
            other = "gemini" if self.provider == "chatgpt" else "chatgpt"
            raise AutoTurnError(f"{self.provider}: rate_limited. Wait for quota reset or switch with /provider {other}.",
                                diagnostics=getattr(error, "diagnostics", ())) from error

    def _backoff(self, issue, retries, deadline=None):
        if retries >= 2:
            raise AutoTurnError(f"{self.provider}: {issue} after 2 retries")
        delay = 2 ** retries
        report = self._progress or print
        report(f"[CHAT] {self.provider}: {issue}, retry {retries + 1}/2 in {delay}s")
        time.sleep(delay if deadline is None else min(delay, max(0, deadline - self._clock())))
        self._checkpoint()
        return retries + 1
