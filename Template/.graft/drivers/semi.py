"""Exchange prompts and responses through the Windows clipboard or a mock file."""

import subprocess
from pathlib import Path

from core.shell import DriverSettingsChanged, ShellCommands, UserQuit, driver_settings
from drivers.base import BaseDriver


_GET_CLIPBOARD = (
    "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
    "$text = Get-Clipboard -Raw -ErrorAction Stop; "
    "if ($null -ne $text) { [Console]::Write($text) }"
)


class SemiDriver(BaseDriver):
    name = "semi"

    def __init__(self, project_dir, mock_response=None, *, commands=None):
        self.project_dir = Path(project_dir)
        self.mock_response = Path(mock_response) if mock_response is not None else None
        self.prompt = ""
        self.commands = commands if commands is not None else ShellCommands(self.project_dir)
        self.settings = driver_settings()

    def send_prompt(self, prompt):
        self.prompt = prompt
        self.settings = driver_settings()
        print(f"[SEMI | {self.settings[1].upper()}]")
        if self.mock_response is not None:
            return
        result = subprocess.run(
            ["clip.exe"], input=prompt.encode("utf-16"), capture_output=True,
        )
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise OSError(f"clip.exe failed (exit {result.returncode}): {detail}")
        print("Prompt copied. Paste it into the AI, then copy the AI response.")

    def receive_response(self):
        if self.mock_response is not None:
            return self.mock_response.read_text(encoding="utf-8").removeprefix("\ufeff")

        while True:
            try:
                shortcut = input("Press Enter to read the clipboard, or type a shortcut: ").strip()
            except EOFError as error:
                raise UserQuit from error
            if shortcut:
                if not self.commands.dispatch(shortcut):
                    print("Type help for commands or press Enter to read the clipboard.")
                if driver_settings() != self.settings:
                    raise DriverSettingsChanged
                continue

            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", _GET_CLIPBOARD],
                capture_output=True, encoding="utf-8", errors="replace",
            )
            if result.returncode:
                print(f"Could not read the clipboard: {result.stderr.strip()}")
                continue
            response = result.stdout.removeprefix("\ufeff")
            if not response.strip() or response.strip() == self.prompt.strip():
                print("Copy the AI response to the clipboard before continuing.")
                continue
            return response
