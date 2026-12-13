"""UTF-8 live journal and the optional Windows console that follows it."""

import ctypes
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path


class LiveLog:
    def __init__(self, project_dir):
        self.path = Path(project_dir) / ".graft" / "logs" / "live.log"
        self.process = None
        self.lock = threading.Lock()

    def write(self, message):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as output:
                output.write(f"[{time.strftime('%H:%M:%S')}] {message}\n")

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
    with Path(path).open(encoding="utf-8", errors="replace") as source:
        print("".join(deque(source, maxlen=120)), end="", flush=True)
        while True:
            line = source.readline()
            if line:
                print(line, end="", flush=True)
            else:
                time.sleep(0.2)


if __name__ == "__main__":
    follow(sys.argv[1])
