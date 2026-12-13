"""Exchange prompts and responses through the Windows clipboard or a mock file."""

import json
import subprocess
from pathlib import Path

from core.config import ConfigError, format_status, load_settings, set_setting
from drivers.base import BaseDriver


_GET_CLIPBOARD = (
    "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
    "$text = Get-Clipboard -Raw -ErrorAction Stop; "
    "if ($null -ne $text) { [Console]::Write($text) }"
)


class UserQuit(Exception):
    """The user chose to end the interactive run."""


class SemiDriver(BaseDriver):
    name = "semi"

    def __init__(self, project_dir, mock_response=None):
        self.project_dir = Path(project_dir)
        self.mock_response = Path(mock_response) if mock_response is not None else None
        self.prompt = ""

    def send_prompt(self, prompt):
        self.prompt = prompt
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
                try:
                    self._handle_shortcut(shortcut)
                except (ConfigError, OSError) as error:
                    print(f"graft: error: {error}")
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

    def _handle_shortcut(self, shortcut):
        parts = shortcut.split(maxsplit=3)
        if parts == ["/quit"]:
            raise UserQuit
        if parts == ["/status"]:
            print(format_status(self.project_dir))
        elif parts == ["/config", "list"]:
            print(json.dumps(load_settings(), ensure_ascii=False, indent=2))
        elif len(parts) == 2 and parts[0] == "/mode":
            self._set_config("mode", parts[1])
        elif len(parts) == 4 and parts[:2] == ["/config", "set"]:
            value = parts[3]
            if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
                value = value[1:-1]
            self._set_config(parts[2], value)
        else:
            print("Shortcuts: /mode <semi|auto>, /config list, /config set <key> <value>, /status, /quit")

    def _set_config(self, key, value):
        saved = set_setting(key, value)
        print(f"Saved {key} = {json.dumps(saved, ensure_ascii=False)}")
        if key == "mode" and saved != self.name:
            print("The new mode applies to the next run.")
