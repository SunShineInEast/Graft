"""Drive an open Gemini or ChatGPT tab through the local CDP endpoint."""

import json
import re
import time
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

from core.config import ConfigError, load_settings
from drivers.base import BaseDriver
from drivers.cdp import CDPConnection, CDPConnectionError


_PROVIDERS = {
    "gemini": {
        "hosts": ["gemini.google.com"],
        "editor": "rich-textarea [contenteditable=true], .ql-editor[contenteditable=true]",
        "send": "button.send-button, button[aria-label='Send message']",
        "stop": "button.stop-button, button[aria-label='Stop response'], button[aria-label='Stop generating']",
        "responses": "model-response",
    },
    "chatgpt": {
        "hosts": ["chatgpt.com", "chat.openai.com"],
        "editor": "#prompt-textarea",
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

_SEND_PROMPT = """
    const editor = document.querySelector(provider.editor);
    if (!editor || document.querySelector(provider.stop)) return 'Chat is not ready';
    if ((editor.value ?? editor.textContent).trim()) return 'The chat editor already contains a draft';
    editor.focus();
    if (!document.execCommand('insertText', false, prompt)) return 'Could not fill the chat editor';
    for (let attempt = 0; attempt < 10; attempt++) {
        const button = document.querySelector(provider.send);
        if (button && !button.disabled && button.getAttribute('aria-disabled') !== 'true') {
            button.click();
            return 'sent';
        }
        await new Promise(resolve => setTimeout(resolve, 50));
    }
    return 'The chat send button is unavailable';
"""


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class AutoDriver(BaseDriver):
    name = "auto"

    def __init__(self):
        settings = load_settings()
        self.port = settings["cdp_port"]
        self.provider = settings["provider"]
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ConfigError("cdp_port must be an integer from 1 to 65535")
        if not isinstance(self.provider, str) or self.provider not in _PROVIDERS:
            raise ConfigError("provider must be 'gemini' or 'chatgpt'")
        self._endpoint = f"http://127.0.0.1:{self.port}/json"
        self._connection = None
        self._targets = self._get_targets()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _get_targets(self):
        try:
            opener = build_opener(ProxyHandler({}), _NoRedirects())
            with opener.open(self._endpoint, timeout=2) as response:
                data = response.read(1024 * 1024 + 1)
            if len(data) > 1024 * 1024:
                raise ValueError("CDP target list is too large")
            targets = json.loads(data.decode("utf-8"))
            if not isinstance(targets, list):
                raise ValueError("expected a list of CDP targets")
            return targets
        except (OSError, HTTPException, ValueError) as error:
            raise CDPConnectionError(f"Cannot reach CDP at {self._endpoint}: {error}") from error

    def _connect(self):
        hosts = _PROVIDERS[self.provider]["hosts"]
        last_error = None
        for target in self._targets:
            if not isinstance(target, dict) or target.get("type") != "page":
                continue
            try:
                page = urlsplit(target["url"])
                websocket = urlsplit(target["webSocketDebuggerUrl"])
                valid_socket = (
                    websocket.scheme == "ws" and websocket.hostname in {"127.0.0.1", "localhost", "::1"}
                    and websocket.username is None and websocket.password is None
                    and websocket.port == self.port and not websocket.query and not websocket.fragment
                    and re.fullmatch(r"/devtools/page/[a-zA-Z0-9_-]+", websocket.path)
                )
            except (AttributeError, KeyError, TypeError, ValueError):
                continue
            if page.scheme == "https" and page.hostname in hosts and valid_socket:
                try:
                    self._connection = CDPConnection(self.port, websocket.path)
                    return
                except CDPConnectionError as error:
                    last_error = error
        if last_error is not None:
            raise last_error
        raise CDPConnectionError(f"No open {self.provider} tab with a loopback CDP WebSocket on port {self.port}")

    def _evaluate(self, body, prompt=None):
        if self._connection is None:
            self._connect()
        provider = json.dumps(_PROVIDERS[self.provider])
        script = f"""(async (provider, prompt) => {{
            if (location.protocol !== 'https:' || !provider.hosts.includes(location.hostname))
                return {{graftError: 'The CDP tab navigated away from the configured provider'}};
            {body}
        }})({provider}, {json.dumps(prompt)})"""
        response = self._connection.call("Runtime.evaluate", expression=script, awaitPromise=True, returnByValue=True)
        if not isinstance(response, dict) or "exceptionDetails" in response:
            raise CDPConnectionError("CDP could not access the chat page")
        result = response.get("result")
        if not isinstance(result, dict) or "value" not in result:
            raise CDPConnectionError("CDP returned no value from the chat page")
        value = result["value"]
        if isinstance(value, dict) and "graftError" in value:
            raise CDPConnectionError(value["graftError"])
        return value

    def _read_response(self):
        response = self._evaluate(_READ_RESPONSE)
        if (
            not isinstance(response, dict)
            or type(response.get("count")) is not int
            or not isinstance(response.get("text"), str)
            or type(response.get("busy")) is not bool
        ):
            raise CDPConnectionError("CDP returned an invalid chat response")
        return response

    def send_prompt(self, prompt):
        self._baseline = self._read_response()
        result = self._evaluate(_SEND_PROMPT, prompt)
        if result != "sent":
            raise CDPConnectionError(f"Could not send the {self.provider} prompt: {result}")

    def receive_response(self):
        deadline = time.monotonic() + 120
        previous = ""
        changed = time.monotonic()
        while time.monotonic() < deadline:
            reply = self._read_response()
            text = reply["text"]
            if text != previous or reply["busy"]:
                changed = time.monotonic()
                previous = text
            fresh = reply["count"] > self._baseline["count"] or text != self._baseline["text"]
            if fresh and text and not reply["busy"] and time.monotonic() - changed >= 2:
                return text
            time.sleep(0.5)
        raise CDPConnectionError(f"Timed out waiting for a new {self.provider} reply")
