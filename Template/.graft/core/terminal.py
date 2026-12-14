"""Use one native input reader and print background events between prompt redraws."""

import ctypes
import os
import re
import shutil
import sys
from ctypes import wintypes
from threading import Lock


PROMPT = "GRAFT > "
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_ENABLE_VT = 0x0004


class Terminal:
    def __init__(self):
        self.lock = Lock()
        self._waiting = False
        self._mode = None
        self._initialized = False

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

    def print_async(self, message):
        text = _CONTROLS.sub("", str(message).replace("\r\n", "\n").replace("\r", "\n")).rstrip()
        if not text:
            return
        with self.lock:
            if self._waiting:
                width = shutil.get_terminal_size((80, 24)).columns
                clear = "\r\x1b[2K" if self._mode is not None else "\r" + " " * max(1, width - 1) + "\r"
                text = clear + text + "\n" + PROMPT
            else:
                text += "\n"
            sys.stdout.write(text)
            sys.stdout.flush()

    notify = print_async

    def read_line(self):
        with self.lock:
            if not self._initialized:
                self._initialized = True
                if os.name == "nt" and sys.stdout.isatty():
                    self._mode = self._enable_vt()
            self._waiting = True
        try:
            return input(PROMPT)
        finally:
            with self.lock:
                self._waiting = False
