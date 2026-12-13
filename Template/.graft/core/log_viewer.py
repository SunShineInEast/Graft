"""UTF-8 live journal and the optional Windows console that follows it."""

import ctypes
import json
import re
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path


_TIMESTAMPED = re.compile(r"^(\[\d{2}:\d{2}:\d{2}\] )(.*)$")


def compact(lines):
    for line in lines:
        entry = _TIMESTAMPED.match(line.rstrip("\r\n"))
        if not entry:
            continue  # Raw continuation lines from earlier versions of GRAFT.
        stamp, message = entry.groups()
        if (message.startswith(("[DUMP]", "{", "[RUN stdout]", "[RUN stderr]", "[VERIFY stdout]", "[VERIFY stderr]"))
                or re.fullmatch(r"\[AUTO \| [^]]+\] Waiting for response\.\.\. \d+s", message)):
            continue
        if match := re.fullmatch(r"(\[[A-Z_]+\]) (\{.*\})", message):
            try:
                detail = json.loads(match[2])
                label = detail.get("path") or detail.get("command")
                message = match[1] + (f" {label!r}" if label else "")
            except (AttributeError, ValueError):
                pass
        yield stamp + message + "\n"


class LiveLog:
    def __init__(self, project_dir):
        self.path = Path(project_dir) / ".graft" / "logs" / "live.log"
        self.process = None
        self.lock = threading.Lock()

    def write(self, message, *, detail=False):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            prefix = f"[{time.strftime('%H:%M:%S')}] " + ("[DUMP] " if detail else "")
            with self.path.open("a", encoding="utf-8") as output:
                output.writelines(prefix + line + "\n" for line in str(message).splitlines() or [""])

    def dump(self, message):
        self.write(message, detail=True)

    def _lines(self):
        try:
            return self.path.read_text(encoding="utf-8").splitlines(keepends=True)
        except FileNotFoundError:
            return []

    def _replace(self, text):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(text, encoding="utf-8")

    def clear(self):
        with self.lock:
            self._replace("")

    def clean(self):
        with self.lock:
            self._replace("".join(compact(self._lines())))

    def tail(self, count=20):
        if count < 1:
            raise ValueError("log tail requires a positive line count")
        with self.lock:
            return "".join(self._lines()[-count:])

    def copy(self):
        with self.lock:
            text = "".join(compact(self._lines()))
        subprocess.run(["clip.exe"], input=text.encode("utf-16"), check=True, timeout=10)

    def open(self):
        if self.process is not None and self.process.poll() is None:
            return
        self.write("Live Log opened")
        self.process = subprocess.Popen(
            [sys.executable, "-u", str(Path(__file__).resolve()), str(self.path)],
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )

    def close(self):
        process = self.process
        self.process = None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)


def follow(path):
    ctypes.windll.kernel32.SetConsoleTitleW("GRAFT Live Log")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    path = Path(path)
    anchor = None
    while True:
        lines, anchor, rewritten = _read_tail(path, anchor)
        if rewritten:
            subprocess.run("cls", shell=True, check=False)
        if lines:
            print("".join(lines), end="", flush=True)
        time.sleep(0.2)


def _read_tail(path, anchor):
    try:
        with path.open(encoding="utf-8", errors="replace") as source:
            rewritten = False
            if anchor is not None:
                start, expected, _ = anchor
                source.seek(start)
                if source.readline() != expected:
                    anchor = None
                    rewritten = True
            source.seek(anchor[2] if anchor is not None else 0)
            lines = [] if anchor is not None else deque(maxlen=120)
            while True:
                start = source.tell()
                line = source.readline()
                if not line.endswith("\n"):
                    break
                lines.append(line)
                anchor = start, line, source.tell()
            return lines, anchor, rewritten
    except FileNotFoundError:
        return [], None, anchor is not None


if __name__ == "__main__":
    follow(sys.argv[1])
