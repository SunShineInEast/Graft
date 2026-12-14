"""Exchange prompts and responses through the Windows clipboard or a mock file."""

import subprocess
import time
from contextlib import nullcontext
from pathlib import Path

from core.shell import DriverSettingsChanged, ShellCommands, UserQuit, driver_settings
from core.work import held
from drivers.base import BaseDriver


_GET_CLIPBOARD = (
    "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
    "$text = Get-Clipboard -Raw -ErrorAction Stop; "
    "if ($null -ne $text) { [Console]::Write($text) }"
)


class SemiDriver(BaseDriver):
    name = "semi"

    def __init__(self, project_dir, mock_response=None, *, commands=None, control=None, label="GRAFT"):
        self.project_dir = Path(project_dir)
        self.mock_response = Path(mock_response) if mock_response is not None else None
        self.prompt = ""
        self.commands = commands if commands is not None else ShellCommands(self.project_dir)
        self.settings = driver_settings()
        self.control = control
        self.label = label
        self.images = []

    def clipboard_access(self):
        broker = self.commands.broker
        if self.mock_response is None and self.control is not None and broker is not None:
            return held(broker.clipboard, self.control)
        return nullcontext()

    def attach_images(self, files):
        self.images = files

    def send_prompt(self, prompt):
        self.prompt = prompt
        self.settings = driver_settings()
        self.commands.notify(f"[SEMI | {self.settings[1].upper()}]")
        if self.mock_response is not None:
            return
        result = subprocess.run(
            ["clip.exe"], input=prompt.encode("utf-16"), capture_output=True,
        )
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise OSError(f"clip.exe failed (exit {result.returncode}): {detail}")
        suffix = "\nAttach these images manually: " + ", ".join(map(str, self.images)) if self.images else ""
        self.commands.notify(f"[{self.label}] Prompt copied. Paste it into the AI, then copy the AI response.{suffix}")
        self.images = []

    def receive_response(self):
        started = time.monotonic()
        self.commands.log.write(f"Waiting for {self.settings[1]} response...")
        response = self._receive_response()
        self.commands.log.write(f"Response received in {time.monotonic() - started:.1f}s")
        return response

    def _receive_response(self):
        if self.mock_response is not None:
            return self.mock_response.read_text(encoding="utf-8").removeprefix("\ufeff")

        while True:
            if self.control is not None and self.commands.broker is not None:
                self.commands.broker.ask("clipboard", f"[{self.label}] Copy the AI response, then type /reply or press Enter.", self.control)
                if self.label == "GRAFT" and driver_settings() != self.settings:
                    raise DriverSettingsChanged
                shortcut = ""
            else:
                try:
                    shortcut = input("Press Enter to read the clipboard, or type a shortcut: ").strip()
                except EOFError as error:
                    raise UserQuit from error
            if shortcut:
                if not self.commands.dispatch(shortcut):
                    self.commands.notify("Type /help for commands or press Enter to read the clipboard.")
                if driver_settings() != self.settings:
                    raise DriverSettingsChanged
                continue

            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", _GET_CLIPBOARD],
                capture_output=True, encoding="utf-8", errors="replace",
            )
            if result.returncode:
                self.commands.notify(f"Could not read the clipboard: {result.stderr.strip()}")
                continue
            response = result.stdout.removeprefix("\ufeff")
            if not response.strip() or response.strip() == self.prompt.strip():
                self.commands.notify("Copy the AI response to the clipboard before continuing.")
                continue
            return response
