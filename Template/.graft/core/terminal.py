"""Single-reader Windows prompt with synchronized background output."""

import ctypes
import os
import re
import shutil
import sys
import time
import unicodedata
from ctypes import wintypes
from threading import Lock


PROMPT = "GRAFT > "
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_ENABLE_VT = 0x0004


class _KeyEvent(ctypes.Structure):
    _fields_ = [("down", wintypes.BOOL), ("repeat", wintypes.WORD), ("key", wintypes.WORD),
                ("scan", wintypes.WORD), ("character", wintypes.WCHAR), ("modifiers", wintypes.DWORD)]


class _ConsoleEvent(ctypes.Structure):
    _fields_ = [("kind", wintypes.WORD), ("key", _KeyEvent)]


class _ConsoleInput:
    def __init__(self):
        self.kernel = ctypes.windll.kernel32
        self.kernel.GetStdHandle.argtypes = (wintypes.DWORD,)
        self.kernel.GetStdHandle.restype = wintypes.HANDLE
        self.handle = self.kernel.GetStdHandle(-10)
        self.kernel.GetNumberOfConsoleInputEvents.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        self.kernel.ReadConsoleInputW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ConsoleEvent),
                                                wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
        if not self.kernel.GetNumberOfConsoleInputEvents(self.handle, ctypes.byref(wintypes.DWORD())):
            raise ctypes.WinError()

    def read(self):
        count = wintypes.DWORD()
        if not self.kernel.GetNumberOfConsoleInputEvents(self.handle, ctypes.byref(count)):
            raise ctypes.WinError()
        if not count.value:
            return None
        record = _ConsoleEvent()
        if not self.kernel.ReadConsoleInputW(self.handle, ctypes.byref(record), 1, ctypes.byref(count)):
            raise ctypes.WinError()
        return record.key if count.value and record.kind == 1 and record.key.down else None


def _width(text):
    return sum(0 if unicodedata.combining(char) else
               2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1 for char in text)


class Terminal:
    def __init__(self):
        self.lock = Lock()
        self._active = False
        self._line = ""
        self._cursor = 0
        self._drawn_width = 0
        self._mode = None
        self._keys = None
        if os.name == "nt" and sys.stdin.isatty() and sys.stdout.isatty():
            try:
                self._keys = _ConsoleInput()
            except OSError:
                pass
            if self._keys is not None:
                self._mode = self._enable_vt()

    @staticmethod
    def _enable_vt():
        kernel = ctypes.windll.kernel32
        kernel.GetStdHandle.argtypes = (wintypes.DWORD,)
        kernel.GetStdHandle.restype = wintypes.HANDLE
        kernel.GetConsoleMode.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel.SetConsoleMode.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        handle = kernel.GetStdHandle(-11)
        mode = wintypes.DWORD()
        if kernel.GetConsoleMode(handle, ctypes.byref(mode)) and kernel.SetConsoleMode(handle, mode.value | _ENABLE_VT):
            return handle, mode.value
        return None

    def close(self):
        if self._mode is not None:
            ctypes.windll.kernel32.SetConsoleMode(*self._mode)

    def _write(self, text):
        sys.stdout.write(text)
        sys.stdout.flush()

    def _erase(self):
        self._write("\r\x1b[2K" if self._mode is not None else "\r" + " " * self._drawn_width + "\r")

    def _draw(self):
        # Keep the editable prompt on one physical row, including wide characters.
        line = self._line.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
        prefix = self._line[:self._cursor].encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
        cursor = len(prefix)
        width = max(1, shutil.get_terminal_size((80, 24)).columns - len(PROMPT) - 1)
        start = cursor
        used = 0
        while start and used + _width(line[start - 1]) <= width:
            start -= 1
            used += _width(line[start])
        end = cursor
        while end < len(line) and used + _width(line[end]) <= width:
            used += _width(line[end])
            end += 1
        displayed = PROMPT + line[start:end]
        self._drawn_width = _width(displayed)
        self._write(displayed + "\b" * _width(line[cursor:end]))

    def notify(self, message):
        text = _CONTROLS.sub("", str(message).replace("\r\n", "\n").replace("\r", "\n"))
        with self.lock:
            if self._active:
                if self._keys is None:
                    self._write("\n")
                else:
                    self._erase()
            self._write(text.rstrip("\n") + "\n")
            if self._active and self._keys is not None:
                self._draw()

    def read_line(self):
        if self._keys is None:
            with self.lock:
                self._active = True
            try:
                return input(PROMPT)
            finally:
                with self.lock:
                    self._active = False
        history = getattr(self, "_history", [])
        history_index = len(history)
        with self.lock:
            self._line = ""
            self._cursor = 0
            self._active = True
            self._draw()
        try:
            while True:
                event = self._keys.read()
                if event is None:
                    time.sleep(0.025)
                    continue
                key = event.character
                if key in {"\r", "\n"}:
                    if self._line.strip() and (not history or history[-1] != self._line):
                        self._history = (history + [self._line])[-200:]
                    return self._line.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
                if key == "\x03":
                    raise KeyboardInterrupt
                if key in {"\x04", "\x1a"} and not self._line:
                    raise EOFError
                with self.lock:
                    if key == "\x00":
                        if event.key in {38, 40}:  # VK_UP, VK_DOWN
                            history_index = min(len(history), max(0, history_index + (-1 if event.key == 38 else 1)))
                            self._line = history[history_index] if history_index < len(history) else ""
                            self._cursor = len(self._line)
                        else:
                            self._edit_special(event.key)
                    elif key == "\b" and self._cursor:
                        self._line = self._line[:self._cursor - 1] + self._line[self._cursor:]
                        self._cursor -= 1
                    elif key >= " ":
                        self._line = self._line[:self._cursor] + key * event.repeat + self._line[self._cursor:]
                        self._cursor += event.repeat
                    self._erase()
                    self._draw()
        finally:
            with self.lock:
                self._active = False
                self._write("\n")

    def _edit_special(self, key):
        if key == 37:  # VK_LEFT
            self._cursor = max(0, self._cursor - 1)
        elif key == 39:  # VK_RIGHT
            self._cursor = min(len(self._line), self._cursor + 1)
        elif key == 36:  # VK_HOME
            self._cursor = 0
        elif key == 35:  # VK_END
            self._cursor = len(self._line)
        elif key == 46:  # VK_DELETE
            self._line = self._line[:self._cursor] + self._line[self._cursor + 1:]
