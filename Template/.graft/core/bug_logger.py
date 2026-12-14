"""Keep a small UTF-8 history of failures and their resolutions."""

import re
from collections import deque
from datetime import datetime
from threading import Lock

from core.project_files import resolve_project_path, write_text_atomic


_LOCK = Lock()
_LIMIT = 200
_CONTROL = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]")
_RESOLVED_LINE = re.compile(r"^\[[^\]]+\] \[RESOLVED\] ")
DEBUG_REQUEST = (
    "Diagnose and fix the project failures. Start by issuing @@@READ: .graft/logs/bug_report.log@@@. "
    "In the following turns, inspect the relevant project source, patch the cause, and verify the fix."
)


def _summary(value, count=1):
    lines = (str(value).splitlines() or [""])
    kept = [line for line in lines if "[DUMP]" not in line and line.strip()]
    return [_CONTROL.sub("", line).strip()[:500] for line in kept[-count:]]


class BugLog:
    def __init__(self, root):
        self.root = root

    def _path(self):
        return resolve_project_path(self.root, ".graft/logs/bug_report.log")

    def _read(self):
        try:
            with self._path().open(encoding="utf-8", errors="replace") as source:
                return deque((line.rstrip("\r\n") for line in source if "[DUMP]" not in line), maxlen=_LIMIT)
        except FileNotFoundError:
            return deque(maxlen=_LIMIT)

    def read(self):
        with _LOCK:
            return "\n".join(self._read())

    def ensure_file(self):
        with _LOCK:
            path = self._path()
            if not path.exists():
                write_text_atomic(path, "")

    def _append(self, event, lines, *, previous=None):
        with _LOCK:
            history = self._read()
            if previous is not None and (not history or _RESOLVED_LINE.match(history[-1]) or
                                         "\n".join(history) != previous):
                return
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            history.extend(f"[{stamp}] [{event}] {line}" for line in lines)
            write_text_atomic(self._path(), "\n".join(history) + "\n")

    def failure(self, kind, error, *, details=()):
        lines = _summary(error, 3) or ["No diagnostic text available"]
        for detail in details:
            lines.extend(_summary(detail))
        self._append(kind, lines)

    def command(self, kind, command, result):
        if result["exit_code"] == 0:
            return
        label = " ".join(_summary(command))
        lines = [f"{label} (exit_code={result['exit_code']})"]
        for stream in ("stderr", "stdout"):
            lines.extend(f"{stream}: {line}" for line in _summary(result[stream], 6))
        self._append(kind, lines)

    def resolved(self, source, previous):
        self._append("RESOLVED", [source + " succeeded"], previous=previous)
