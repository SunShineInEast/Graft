"""Chromium CDP messages over a loopback WebSocket."""

import base64
import hashlib
import json
import secrets
import socket
import time


class CDPConnectionError(RuntimeError):
    """CDP is unavailable or can no longer control the selected tab."""


_TIMEOUT = 2
_MAX_MESSAGE = 8 * 1024 * 1024
_WEBSOCKET_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class CDPConnection:
    def __init__(self, port, path):
        self._socket = None
        self._buffer = bytearray()
        self._next_id = 0
        deadline = time.monotonic() + _TIMEOUT
        try:
            self._socket = socket.create_connection(("127.0.0.1", port), timeout=_TIMEOUT)
            self._handshake(port, path, deadline)
        except (OSError, ValueError) as error:
            self.close()
            raise CDPConnectionError(f"WebSocket handshake failed: {error}") from error

    def close(self):
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    def _set_timeout(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("CDP timed out")
        self._socket.settimeout(remaining)

    def _receive(self, deadline):
        self._set_timeout(deadline)
        chunk = self._socket.recv(65536)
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
        self._set_timeout(deadline)
        self._socket.sendall(request.encode("ascii"))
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
        self._set_timeout(deadline)
        self._socket.sendall(header + mask + masked)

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

    def call(self, method, **params):
        deadline = time.monotonic() + _TIMEOUT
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
                    raise ValueError(response["error"])
                return response["result"]
            raise TimeoutError("CDP timed out")
        except (OSError, ValueError, KeyError) as error:
            self.close()
            raise CDPConnectionError(f"{method}: {error}") from error
