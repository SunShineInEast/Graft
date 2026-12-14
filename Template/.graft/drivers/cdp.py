"""Chromium CDP messages over a loopback WebSocket."""

import base64
import hashlib
import json
import re
import secrets
import select
import socket
import time
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

from drivers.targets import matches_provider


class CDPConnectionError(RuntimeError):
    """CDP is unavailable or can no longer control the selected tab."""


class CDPTimeoutError(CDPConnectionError):
    """A specific CDP request did not finish before its deadline."""


class CDPEvaluationError(CDPConnectionError):
    """A page evaluation failed or did not return a serializable value."""


class AutoTurnError(CDPConnectionError):
    """An automatic turn that must end without resubmitting through the clipboard."""

    def __init__(self, message, *, diagnostics=()):
        super().__init__(message)
        self.diagnostics = diagnostics


class PromptSubmissionError(AutoTurnError):
    """The composer blocked submission. Ambiguous delivery uses AutoTurnError instead."""


class ChatResponseTimeout(AutoTurnError):
    """The chat service did not start or finish responding before the deadline."""


CDP_COMMAND_TIMEOUT = 4
CDP_INSERT_TIMEOUT = 30.0
CDP_EVALUATE_TIMEOUT = 8
_SOCKET_POLL = 0.2
_MAX_MESSAGE = 8 * 1024 * 1024
_WEBSOCKET_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def read_cdp_json(port, endpoint, *, timeout=CDP_COMMAND_TIMEOUT):
    url = f"http://127.0.0.1:{port}{endpoint}"
    try:
        opener = build_opener(ProxyHandler({}), _NoRedirects())
        with opener.open(url, timeout=timeout) as response:
            data = response.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError("CDP discovery response is too large")
        return json.loads(data.decode("utf-8"))
    except (OSError, HTTPException, ValueError) as error:
        raise CDPConnectionError(f"Cannot reach CDP at {url}: {error}") from error


def debugger_path(url, port, target):
    websocket = urlsplit(url)
    if (
        websocket.scheme != "ws" or websocket.hostname not in {"127.0.0.1", "localhost", "::1"}
        or websocket.username is not None or websocket.password is not None or websocket.port != port
        or websocket.query or websocket.fragment
        or not re.fullmatch(rf"/devtools/{target}/[a-zA-Z0-9_-]+", websocket.path)
    ):
        raise ValueError("Expected a loopback CDP WebSocket on the configured port")
    return websocket.path


def page_targets(port):
    targets = read_cdp_json(port, "/json")
    if not isinstance(targets, list):
        raise CDPConnectionError("Expected a list of CDP targets")
    return [target for target in targets if isinstance(target, dict) and target.get("type") == "page"]


def page_debugger_path(tab, port):
    """Keep the selected page and its debugger socket paired."""
    if tab.get("type") != "page":
        raise ValueError("Expected a CDP page target")
    path = debugger_path(tab["webSocketDebuggerUrl"], port, "page")
    if path.rsplit("/", 1)[-1] != tab.get("id"):
        raise ValueError("The debugger socket belongs to a different page")
    return path


def evaluate_value(connection, expression, **options):
    """Evaluate in the page's current default context, including after navigation."""
    response = connection.call("Runtime.evaluate", expression=expression, awaitPromise=False,
                               returnByValue=True, **options)
    if not isinstance(response, dict):
        raise CDPEvaluationError("Runtime.evaluate returned an invalid response")
    if "exceptionDetails" in response:
        details = response["exceptionDetails"] or {}
        exception = details.get("exception") or {}
        description = exception.get("description") or details.get("text") or "JavaScript evaluation failed"
        line, column = details.get("lineNumber"), details.get("columnNumber")
        position = f" (line {line + 1}, column {column + 1})" if isinstance(line, int) and isinstance(column, int) else ""
        raise CDPEvaluationError(f"Runtime.evaluate: {description}{position}")
    result = response.get("result")
    if not isinstance(result, dict) or "value" not in result:
        raise CDPEvaluationError("Runtime.evaluate returned no value from the chat page")
    return result["value"]


def browser_connection(port):
    version = read_cdp_json(port, "/json/version")
    try:
        path = debugger_path(version["webSocketDebuggerUrl"], port, "browser")
    except (AttributeError, TypeError, ValueError, KeyError) as error:
        raise CDPConnectionError("CDP discovery did not return a valid browser WebSocket") from error
    return CDPConnection(port, path)


def close_page_if_unchanged(port, browser, tab, *, keeper=None):
    target, url = tab["id"], tab["url"]
    tabs = page_targets(port)
    if keeper is not None:
        keep, provider = keeper
        if not any(item.get("id") == keep and matches_provider(item.get("url"), provider) for item in tabs):
            raise CDPConnectionError(f"The selected {provider} tab is no longer open")
    if not any(item.get("id") == target and item.get("url") == url for item in tabs):
        return
    try:
        browser.call("Target.closeTarget", targetId=target)
    except CDPConnectionError:
        if any(item.get("id") == target and item.get("url") == url for item in page_targets(port)):
            raise


def close_provider_tabs(port, browser, provider, *, keep, excluded=()):
    """Close same-provider pages only while the chosen page is still present."""
    for attempt in range(4):
        tabs = page_targets(port)
        provider_tabs = [tab for tab in tabs if matches_provider(tab.get("url"), provider)]
        if not any(tab.get("id") == keep for tab in provider_tabs):
            raise CDPConnectionError(f"The selected {provider} tab is no longer open")
        extras = [tab for tab in provider_tabs if isinstance(tab.get("id"), str) and tab["id"]
                  and tab["id"] != keep and tab["id"] not in excluded]
        if not extras:
            return
        if attempt == 3:
            break
        for tab in extras:
            if tab["id"] not in excluded:
                close_page_if_unchanged(port, browser, tab, keeper=(keep, provider))
    raise CDPConnectionError(f"Could not leave a single {provider} tab open")


class CDPConnection:
    def __init__(self, port, path, *, timeout=CDP_COMMAND_TIMEOUT):
        self._socket = None
        self._buffer = bytearray()
        self._next_id = 0
        deadline = time.monotonic() + timeout
        try:
            self._socket = socket.create_connection(("127.0.0.1", port), timeout=timeout)
            self._socket.setblocking(False)
            self._handshake(port, path, deadline)
        except (OSError, ValueError) as error:
            self.close()
            raise CDPConnectionError(f"WebSocket handshake failed: {error}") from error
        except KeyboardInterrupt:
            self.close()
            raise

    def close(self):
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def click(self, x, y, *, timeout=CDP_COMMAND_TIMEOUT):
        self._dispatch_input("Input.dispatchMouseEvent", ("mousePressed", "mouseReleased"), timeout=timeout,
                             x=x, y=y, button="left", clickCount=1)

    def key(self, name, code, virtual_code, *, modifiers=0, timeout=CDP_COMMAND_TIMEOUT):
        self._dispatch_input("Input.dispatchKeyEvent", ("rawKeyDown", "keyUp"), timeout=timeout,
                             key=name, code=code, modifiers=modifiers,
                             windowsVirtualKeyCode=virtual_code, nativeVirtualKeyCode=virtual_code)

    def _dispatch_input(self, method, events, *, timeout, **params):
        deadline = time.monotonic() + timeout
        for event in events:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CDPTimeoutError(f"{method}: input timed out")
            self.call(method, response_timeout=remaining, type=event, **params)

    def set_file_inputs(self, files):
        root = self.call("DOM.getDocument", depth=0)["root"]["nodeId"]
        for selector in ('input[type="file"][accept*="image"]', 'input[type="file"]'):
            node = self.call("DOM.querySelector", nodeId=root, selector=selector)["nodeId"]
            if node:
                self.call("DOM.setFileInputFiles", nodeId=node, files=[str(path) for path in files])
                return True
        return False

    def _wait_socket(self, deadline, *, writing=False):
        readers, writers = ([], [self._socket]) if writing else ([self._socket], [])
        # A short select interval lets Python process Ctrl+C even when Edge is silent.
        while (remaining := deadline - time.monotonic()) > 0:
            readable, writable, _ = select.select(readers, writers, [], min(remaining, _SOCKET_POLL))
            if readable or writable:
                return
        raise TimeoutError("CDP timed out")

    def _send(self, payload, deadline):
        remaining = memoryview(payload)
        while remaining:
            self._wait_socket(deadline, writing=True)
            try:
                sent = self._socket.send(remaining)
            except BlockingIOError:
                continue
            if not sent:
                raise ConnectionError("browser closed the WebSocket")
            remaining = remaining[sent:]

    def _receive(self, deadline):
        while True:
            self._wait_socket(deadline)
            try:
                chunk = self._socket.recv(65536)
                break
            except BlockingIOError:
                continue
        if not chunk:
            raise ConnectionError("browser closed the WebSocket")
        self._buffer.extend(chunk)

    def _take(self, size, deadline):
        while len(self._buffer) < size:
            self._receive(deadline)
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data

    def _handshake(self, port, path, deadline):
        key = base64.b64encode(secrets.token_bytes(16))
        request = (
            f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
            f"Sec-WebSocket-Key: {key.decode('ascii')}\r\n\r\n"
        )
        self._send(request.encode("ascii"), deadline)
        while b"\r\n\r\n" not in self._buffer:
            if len(self._buffer) >= 16384:
                raise ValueError("oversized WebSocket handshake")
            self._receive(deadline)
        size = self._buffer.index(b"\r\n\r\n") + 4
        status, *headers = self._take(size, deadline).split(b"\r\n")
        fields = {name.lower(): value.strip() for name, value in (
            line.split(b":", 1) for line in headers if line
        )}
        accept = base64.b64encode(hashlib.sha1(key + _WEBSOCKET_GUID).digest())
        if (
            status.split()[1:2] != [b"101"]
            or fields.get(b"upgrade", b"").lower() != b"websocket"
            or b"upgrade" not in fields.get(b"connection", b"").lower().replace(b" ", b"").split(b",")
            or fields.get(b"sec-websocket-accept") != accept
        ):
            raise ValueError("browser refused the WebSocket upgrade")

    def _send_frame(self, opcode, payload, deadline):
        size = len(payload)
        if size < 126:
            header = bytes((0x80 | opcode, 0x80 | size))
        elif size < 65536:
            header = bytes((0x80 | opcode, 0xFE)) + size.to_bytes(2, "big")
        else:
            header = bytes((0x80 | opcode, 0xFF)) + size.to_bytes(8, "big")
        mask = secrets.token_bytes(4)
        masked = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
        self._send(header + mask + masked, deadline)

    def _read_message(self, deadline):
        message = bytearray()
        fragmented = False
        while True:
            first, size = self._take(2, deadline)
            finished = bool(first & 0x80)
            opcode = first & 0x0F
            if first & 0x70 or size & 0x80:
                raise ValueError("invalid CDP WebSocket frame")
            if opcode >= 8 and (not finished or size > 125):
                raise ValueError("invalid CDP WebSocket control frame")
            if size >= 126:
                size = int.from_bytes(self._take(2 if size == 126 else 8, deadline), "big")
            if size > _MAX_MESSAGE - len(message):
                raise ValueError("CDP WebSocket message is too large")
            payload = self._take(size, deadline)
            if opcode == 8:
                raise ConnectionError("browser closed the WebSocket")
            if opcode == 9:
                self._send_frame(10, payload, deadline)
                continue
            if opcode == 10:
                continue
            if opcode != (0 if fragmented else 1):
                raise ValueError("unexpected CDP WebSocket opcode")
            message.extend(payload)
            if finished:
                return json.loads(message.decode("utf-8"))
            fragmented = True

    def call(self, method, *, response_timeout=None, **params):
        if self._socket is None:
            raise CDPConnectionError(f"{method}: CDP WebSocket is closed")
        limit = {"Runtime.evaluate": CDP_EVALUATE_TIMEOUT,
                 "Input.insertText": CDP_INSERT_TIMEOUT}.get(method, CDP_COMMAND_TIMEOUT)
        deadline = time.monotonic() + (limit if response_timeout is None else min(response_timeout, limit))
        self._next_id += 1
        request_id = self._next_id
        payload = json.dumps({"id": request_id, "method": method, "params": params}).encode("utf-8")
        try:
            self._send_frame(1, payload, deadline)
            while time.monotonic() < deadline:
                response = self._read_message(deadline)
                if not isinstance(response, dict):
                    raise ValueError("invalid CDP response")
                if response.get("method") in {"Inspector.detached", "Inspector.targetCrashed"}:
                    raise ConnectionError(f"browser reported {response['method']}")
                if response.get("id") != request_id:
                    continue
                if "error" in response:
                    raise CDPConnectionError(f"{method}: {response['error']}")
                return response["result"]
            raise TimeoutError("CDP timed out")
        except TimeoutError as error:
            self.close()
            raise CDPTimeoutError(f"{method}: {error}") from error
        except (OSError, ValueError, KeyError) as error:
            self.close()
            raise CDPConnectionError(f"{method}: {error}") from error
        except KeyboardInterrupt:
            self.close()
            raise
