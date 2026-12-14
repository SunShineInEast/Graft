"""Drive an open Gemini or ChatGPT tab through the local CDP endpoint."""

import json
import time

from core.config import ConfigError, load_settings
from core.log_viewer import LiveLog
from core.parser import ParseError, contains_action_tag, fence_code_response, parse_response
from core.project_files import resolve_project_path, write_text_atomic
from core.supervisor import Supervisor
from drivers.base import BaseDriver
from drivers.cdp import (CDP_EVALUATE_TIMEOUT, CDP_INSERT_TIMEOUT, AutoTurnError, CDPConnection, CDPConnectionError, CDPEvaluationError,
                         CDPTimeoutError, ChatResponseTimeout, PromptSubmissionError, browser_connection,
                         close_provider_tabs, evaluate_value, page_targets)
from drivers.composer import (CHATGPT_BUTTON_DIAGNOSTICS, CHATGPT_COMPOSER_SCOPE, CHATGPT_END, CHATGPT_FOCUSED,
                              CHATGPT_POST_SEND, CHATGPT_SEND, CLICK_SEND, FOCUS_COMPOSER, OPEN_UPLOAD, PASTE_STATUS,
                              PROVIDER_EDITORS, UPLOAD_READY_TO_SEND, insertion_status, locate_chatgpt, prepare_composer,
                              prompt_chunks)
from drivers.provider_tabs import ordered_provider_tabs
from drivers.provider_ui import CONTEXT_GUARD, READ_UI, RETRY_UI, UI_STATUS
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
        "responses": '[data-message-author-role="assistant"], [data-chatgpt-assistant-response]',
        "users": '[data-message-author-role="user"], [data-user-message-bubble]',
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

_READ_CHATGPT_RESPONSE = _CHATGPT_INTERRUPTION + CHATGPT_COMPOSER_SCOPE + """
    const replies = Array.from(document.querySelectorAll(provider.responses));
    const users = document.querySelectorAll(provider.users);
    const turnSelector = 'article[data-testid^="conversation-turn-"]';
    const userSelector = provider.users + ', [data-turn="user"], [data-testid="user-message"]';
    const codeSelector = 'pre, .cm-content, [data-code-block-source]';
    const main = document.querySelector('main, [role="main"]');
    const articles = Array.from(document.querySelectorAll('article'))
        .filter(article => article.matches(turnSelector) || main?.contains(article));
    const pres = Array.from((main ?? document).querySelectorAll(codeSelector));
    const user = users[users.length - 1] ?? Array.from(document.querySelectorAll(userSelector)).pop();
    const newConversation = prompt?.baselinePath === '/' && /^\\/c\\/[^/]+\\/?$/.test(location.pathname);
    const baselineCount = newConversation ? 0 : (prompt?.baselineCount ?? 0);
    const normalize = text => text.replace(/\\r\\n?/g, '\\n');
    const actionControls = 'button, [role="button"], svg, [role="toolbar"], [aria-hidden="true"], ' +
        '[data-conversation-role], [data-markdown-copy="exclude"]';
    const adSelector = '[aria-label="Ad" i], [aria-label="Sponsored" i], [data-testid="ad"], ' +
        '[data-testid^="ad-"], [data-testid*="advertisement" i], [data-ad]';
    const adLabel = /^(Ad|This might also interest you\\.)$/i;
    function isAdOnly(reply) {
        if (reply.closest(adSelector)) return true;
        if (reply.matches('aside, [role="complementary"]') &&
            Array.from(reply.querySelectorAll('div, span, p')).some(label =>
                !label.childElementCount && !label.closest('pre, code') && adLabel.test(label.textContent.trim()))) return true;
        const firstLine = normalize(reply.innerText ?? reply.textContent).trimStart().split('\\n', 1)[0];
        return adLabel.test(firstLine.trim());
    }
    const turnId = node => node?.getAttribute('data-message-id') ?? node?.getAttribute('data-content-search-unit-key') ??
        node?.querySelector('[data-response-body]')?.getAttribute('data-response-body') ??
        node?.closest('[data-accepted-prompt-id]')?.getAttribute('data-accepted-prompt-id') ??
        node?.closest(turnSelector)?.getAttribute('data-testid') ?? '';
    const userTurn = user?.closest('article') ?? user;
    const newUser = Boolean(user && (newConversation || users.length > (prompt?.baselineUserCount ?? 0) ||
        (turnId(user) && turnId(user) !== prompt?.baselineUserId)));
    const afterUser = reply => !userTurn || (!userTurn.contains(reply) &&
        Boolean(userTurn.compareDocumentPosition(reply) & Node.DOCUMENT_POSITION_FOLLOWING));
    const visible = node => node.getClientRects().length && getComputedStyle(node).visibility === 'visible';
    function isReply(node) {
        const article = node.closest('article, aside, [role="complementary"]');
        if (!visible(node) || !afterUser(node) || node.closest(userSelector) || node.querySelector(userSelector) ||
            isAdOnly(node) || (article && article !== node && isAdOnly(article))) return false;
        // During hydration the prompt bubble may briefly have no role attribute.
        const text = (article?.textContent ?? node.textContent ?? '').replace(/\\s+/g, ' ');
        return !prompt?.promptSample || !text.includes(prompt.promptSample);
    }
    const assistantIndex = replies.findLastIndex((reply, index) => {
        const changed = replies.length === baselineCount && index === replies.length - 1 && prompt?.baselineAssistantId &&
            turnId(reply) && turnId(reply) !== prompt.baselineAssistantId;
        return (index >= baselineCount || newUser || changed) && isReply(reply);
    });
    let articleIndex = assistantIndex < 0 ? articles.findLastIndex((article, index) =>
        (newUser || index >= (newConversation ? 0 : prompt?.baselineArticleCount ?? 0)) && isReply(article)) : -1;
    const preIndex = assistantIndex < 0 ? pres.findLastIndex((pre, index) =>
        (newUser || index >= (newConversation ? 0 : prompt?.baselinePreCount ?? 0)) && isReply(pre)) : -1;
    if (articleIndex >= 0 && preIndex >= 0 && !articles[articleIndex].matches(turnSelector) &&
        !articles[articleIndex].querySelector(codeSelector + ', .markdown')) articleIndex = -1;
    const candidate = replies[assistantIndex] ?? articles[articleIndex] ?? pres[preIndex];
    const last = candidate ?? (prompt?.debug ? replies.findLast(reply => !isAdOnly(reply)) : null);
    const adNodes = new Set(last?.querySelectorAll(adSelector) ?? []);
    for (const label of last?.querySelectorAll('div, span, p') ?? []) {
        if (label.childElementCount || label.closest('pre, code') || !adLabel.test(label.textContent.trim())) continue;
        const aside = label.closest('aside, [role="complementary"]');
        const card = aside ?? label.parentElement;
        adNodes.add(card && card !== last && !card.matches('.markdown') && (aside || !card.querySelector('pre, .markdown'))
            ? card : label);
    }
    const hiddenLayer = '[hidden], [aria-hidden="true"]';
    const uiLabel = /^(Plain text|text|Copy|Copy code|Wrap)$/i;
    const blocks = new Map();

    function displayText(node, extractPre = false) {
        if (node.nodeType === Node.TEXT_NODE) return node.nodeValue;
        if (node.nodeType !== Node.ELEMENT_NODE || adNodes.has(node) ||
            node.matches(actionControls + ', ' + hiddenLayer)) return '';
        if (node.childElementCount === 0 && uiLabel.test(node.textContent.trim())) return '';
        if (node.matches('br')) return '\\n';
        if (extractPre && blocks.has(node)) return blocks.get(node).text;
        const descendants = actionControls + ', ' + hiddenLayer + (extractPre ? ', ' + codeSelector : '');
        if (!node.querySelector(descendants) && !Array.from(adNodes).some(ad => node.contains(ad)))
            return node.innerText ?? node.textContent ?? '';
        return Array.from(node.childNodes, child => {
            const text = displayText(child, extractPre);
            return text && child.nodeType === Node.ELEMENT_NODE && child.matches('p, div, li, pre, blockquote')
                ? text + '\\n' : text;
        }).join('');
    }
    function mirrorText(mirror) {
        if (!mirror) return '';
        const lines = Array.from(mirror.querySelectorAll('.cm-line'))
            .filter(line => !line.closest(hiddenLayer)).map(line => line.textContent);
        return normalize(lines.length ? lines.join('\\n') : (mirror.innerText ?? mirror.textContent));
    }
    function cleanBlock(text) {
        const lines = text.replace(/^(?:[ \\t]*(?:Plain text|text|Copy code|Copy|Wrap))+[ \\t]*(?=@@@|<<<)/i, '').split('\\n');
        const first = lines.findIndex(line => line.trim());
        let start = first;
        while (start >= 0 && start < lines.length && uiLabel.test(lines[start].trim())) start++;
        const last = lines.findLastIndex(line => line.trim());
        let end = last;
        while (end >= start && end >= 0 && uiLabel.test(lines[end].trim())) end--;
        if (end >= 0 && end < last && /(?:@@@|>>>|\\x60{3,4})$/.test(lines[end].trim())) {
            lines.splice(end + 1, last - end);
        }
        return lines.slice(start > first ? start : 0).join('\\n');
    }
    const raw = {pre_code: [], cm_content: [], pre: []};
    const codeBlocks = last?.matches(codeSelector) ? [last] : last?.querySelectorAll(codeSelector) ?? [];
    for (const block of codeBlocks) {
        if (!block.getClientRects().length || block.closest(hiddenLayer) ||
            Array.from(adNodes).some(ad => ad.contains(block))) continue;
        // A single widget may nest pre, a source div and a CodeMirror view.
        if (block !== last && block.parentElement?.closest(codeSelector)) continue;
        const mirror = block.matches('.cm-content') ? block : Array.from(block.querySelectorAll('.cm-content'))
            .find(node => !node.closest(hiddenLayer));
        const cm = mirrorText(mirror);
        const code = normalize(block.querySelector('code')?.textContent ?? '');
        const plain = !mirror && !code.trim() ? normalize(displayText(block)) : '';
        if (prompt?.debug) {
            if (code) raw.pre_code.push(code);
            if (cm) raw.cm_content.push(cm);
            if (block.matches('pre')) raw.pre.push(normalize(block.innerText ?? block.textContent));
        }
        // An empty CodeMirror widget may still have a hidden copy of an older value.
        blocks.set(block, {text: cleanBlock(mirror ? cm : (code.trim() ? code : plain))});
    }
    const markdown = Array.from(last?.querySelectorAll('[data-markdown-text-style="assistant-message"], .markdown') ?? [])
        .find(node => !Array.from(adNodes).some(ad => ad.contains(node))) ?? last;
    const assistantTurn = last?.closest(turnSelector) ?? last;
    const extracted = Array.from(blocks.values());
    const editor = document.querySelector(provider.primary) ?? document.querySelector(provider.editor);
    const idleSelector = 'button[data-testid="send-button"], button[aria-label*="Send" i], ' +
        'button[aria-label*="Voice" i], button[data-testid="composer-speech-button"]';
    const idleButton = Array.from(document.querySelectorAll(idleSelector)).find(visible);
    const scope = composerScope(editor) ?? document.querySelector('[data-testid="composer"], [data-type="unified-composer"]') ??
        idleButton?.closest('form') ?? idleButton?.parentElement;
    const composerIdle = Array.from(scope?.querySelectorAll(idleSelector) ?? []).some(visible);
    const stopVisible = Array.from(document.querySelectorAll(provider.stop)).some(button => visible(button) &&
        (!composerIdle || !scope || scope.contains(button) || button.matches('button[data-testid="stop-button"]')));
    const result = {url: location.href, path: location.pathname, count: replies.length, userCount: users.length,
            articleCount: articles.length, preCount: pres.length, assistantIndex, assistantId: turnId(last), userId: turnId(user),
            candidateSource: assistantIndex >= 0 ? 'assistant' : articleIndex >= 0 ? 'article' : preIndex >= 0 ? 'pre' : '',
            candidateIndex: assistantIndex >= 0 ? assistantIndex : articleIndex >= 0 ? articleIndex : preIndex,
            composerIdle,
            text: markdown ? normalize(displayText(markdown, true)) : '', code: extracted.map(block => block.text).join('\\n'),
            interruption: interruption()?.kind ?? '',
            busy: stopVisible,
            streaming: Boolean(last?.closest('.result-streaming') || assistantTurn?.querySelector('.result-streaming'))};
    if (prompt?.debug) {
        const allPres = document.querySelectorAll('pre');
        const lastPre = allPres[allPres.length - 1];
        const allArticles = document.querySelectorAll('article');
        const lastArticle = allArticles[allArticles.length - 1] ?? lastPre?.parentElement;
        result.document_title = document.title;
        result.article_count = allArticles.length;
        result.pre_count = allPres.length;
        result.visible_buttons = Array.from(document.querySelectorAll('button')).filter(visible).map(button =>
            ({tag: button.tagName.toLowerCase(), testid: button.getAttribute('data-testid'),
                ariaLabel: button.getAttribute('aria-label')}));
        result.last_pre = normalize(lastPre?.innerText ?? lastPre?.textContent ?? '');
        result.last_article_outer_html = Array.from(lastArticle?.outerHTML ?? '').slice(0, 4000).join('');
        result.composer_button_test_ids = Array.from(scope?.querySelectorAll('button[data-testid]') ?? [])
            .filter(visible).map(button => button.getAttribute('data-testid'));
        result.assistant_outer_html = Array.from(assistantTurn?.outerHTML ?? '').slice(0, 4000).join('');
        for (const [source, values] of Object.entries(raw)) result[source] = values.join('\\n');
        result.assistant_raw = normalize(last?.textContent ?? '');
    }
    return result;
"""

_READY_TIMEOUT = 5
_SEND_TIMEOUT = 2
_CHATGPT_SEND_TIMEOUT = 2.5
_CHATGPT_POST_SEND_TIMEOUT = 3
_CHATGPT_SETTLEMENT_INTERVAL = 0.5
_COMPOSER_INTERVAL = 0.1
_RESPONSE_INTERVAL = 0.6
_RESPONSE_STABLE_TIME = 2
_CHATGPT_DOM_ERROR_LIMIT = 3
_CHATGPT_DEBUG_PATH = ".graft/logs/chatgpt_debug.json"
_CHATGPT_POLL_DEBUG_PATH = ".graft/logs/chatgpt_poll_debug.json"
_CHATGPT_POLL_DEBUG_DELAY = 5.0


class RetentionError(PromptSubmissionError):
    def __init__(self, metrics):
        super().__init__("chatgpt did not retain the pasted prompt")
        self.metrics = metrics


class ContextWindowFull(AutoTurnError):
    """The current conversation no longer accepts messages."""


class AutoDriver(BaseDriver):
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
        if not isinstance(self.provider, str) or self.provider not in _PROVIDERS:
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
        provider = json.dumps(_PROVIDERS[self.provider])
        script = f"""((provider, prompt) => {{
            if (location.protocol !== 'https:' || !provider.hosts.includes(location.hostname))
                return {{graftError: 'The CDP tab navigated away from the configured provider'}};
            {body}
        }})({provider}, {json.dumps(prompt)})"""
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
                capture = self._read_response(debug=True, deadline=self._clock() + _CHATGPT_POST_SEND_TIMEOUT)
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
        snapshots = [(_CHATGPT_POLL_DEBUG_PATH, poll)] if event != "empty extraction" else []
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
            self.activate_tab()
            if evaluate_value(self._connection, script, response_timeout=self._evaluation_budget(deadline)) is True:
                return
            time.sleep(0.1)
        raise CDPTimeoutError(f"The new {self.provider} chat page did not finish loading")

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
        enter = submitted.get("enter") is True
        if self.provider == "gemini":
            enter = self._evaluate(FOCUS_COMPOSER) is True
        if enter:
            try:
                self._connection.key("Enter", "Enter", 13)
            except CDPConnectionError as error:
                raise AutoTurnError(f"Could not confirm Gemini submission: {error}") from error
            return
        raise CDPConnectionError(f"Could not send the {self.provider} prompt: {submitted.get('reason')}")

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

    def _backoff(self, issue, retries, deadline=None):
        if retries >= 2:
            raise AutoTurnError(f"{self.provider}: {issue} after 2 retries")
        delay = 2 ** retries
        report = self._progress or print
        report(f"[CHAT] {self.provider}: {issue}, retry {retries + 1}/2 in {delay}s")
        time.sleep(delay if deadline is None else min(delay, max(0, deadline - self._clock())))
        self._checkpoint()
        return retries + 1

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
        refresh_error_snapshot = False
        poll_snapshot_at = started + _CHATGPT_POLL_DEBUG_DELAY
        reason = "no_new_assistant"
        changed = started
        retries = 0
        report = self._progress if self._progress is not None else print
        report(f"Waiting for {self.provider} response...")
        while (now := self._clock()) < deadline:
            poll_deadline = min(deadline, start_deadline) if chatgpt and not reply_started else deadline
            if now >= poll_deadline:
                break
            take_snapshot = chatgpt and now >= poll_snapshot_at
            if chatgpt and not take_snapshot:
                poll_deadline = min(poll_deadline, poll_snapshot_at)
            try:
                reply = self._read_response(deadline=poll_deadline, debug=take_snapshot or refresh_error_snapshot)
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
                refresh_error_snapshot = True
                if take_snapshot:
                    poll_snapshot_at = float("inf")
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
                if take_snapshot:
                    self._write_chatgpt_debug(reason, reply, started=started, event="poll snapshot", fresh=False)
                    poll_snapshot_at = float("inf")
                elif refresh_error_snapshot:
                    self._write_chatgpt_debug("cdp_error", reply, started=started, event="poll recovered", fresh=False)
                refresh_error_snapshot = False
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
            if chatgpt:
                next_deadline = min(next_deadline, poll_snapshot_at)
            time.sleep(max(0, min(_RESPONSE_INTERVAL, next_deadline - self._clock())))
        if chatgpt:
            self._write_chatgpt_debug(reason, last_reply, started=started, event="response timeout")
            if not reply_started and start_deadline <= deadline:
                raise ChatResponseTimeout(f"ChatGPT did not start responding within {self.start_timeout} seconds after sending")
            raise ChatResponseTimeout(f"ChatGPT did not complete its response within {self.response_timeout} seconds")
        raise ChatResponseTimeout(f"Timed out waiting for a new {self.provider} reply")
