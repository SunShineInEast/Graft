"""Persistent project prompt and commands shared with the clipboard driver."""

import json
import subprocess

from core.config import ConfigError, format_status, get_setting, load_settings, set_setting
from drivers.auto import AutoDriver, CDPConnectionError


_HELP = """Commands (optional leading /)
  help, status, clear, exit, quit
  mode <semi|auto> or semi / auto
  provider <gemini|chatgpt> or gemini / chatgpt
  config list | get <key> | set <key> <value>
  yes [on|off]
  Any other line is a task at the GRAFT prompt."""


class UserQuit(Exception):
    """The user chose to leave the current prompt."""


class DriverSettingsChanged(Exception):
    """The current turn needs a new driver or provider."""


def driver_settings():
    settings = load_settings()
    return tuple(settings[key] for key in ("mode", "provider", "cdp_port"))


def _display(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


class ShellCommands:
    def __init__(self, project_dir, assume_yes=False):
        self.project_dir = project_dir
        self.assume_yes = assume_yes

    def banner(self):
        settings = load_settings()
        print("GRAFT")
        for key in ("mode", "provider", "cdp_port", "auto_verify", "verify_command"):
            value = json.dumps(settings[key], ensure_ascii=False) if key == "verify_command" else _display(settings[key])
            print(f"{key}: {value}")
        print(f"--yes: {'on' if self.assume_yes else 'off'}")
        print(_HELP)

    def dispatch(self, line):
        parts = line.strip().removeprefix("/").split(maxsplit=3)
        if not parts:
            return True
        command, *args = parts
        command = command.lower()
        if command not in {"help", "status", "mode", "semi", "auto", "provider", "gemini", "chatgpt",
                           "config", "yes", "clear", "exit", "quit"}:
            return False
        try:
            self._run(command, args)
        except (ConfigError, OSError) as error:
            print(f"graft: error: {error}")
        return True

    def _run(self, command, args):
        if command in {"exit", "quit"} and not args:
            raise UserQuit
        if command == "help" and not args:
            print(_HELP)
        elif command == "status" and not args:
            self._status()
        elif command in {"semi", "auto"} and not args:
            self._save("mode", command)
        elif command in {"gemini", "chatgpt"} and not args:
            self._save("provider", command)
        elif command in {"mode", "provider"} and len(args) == 1:
            self._save(command, args[0])
        elif command == "config":
            self._config(args)
        elif command == "yes" and (not args or args in (["on"], ["off"])):
            self.assume_yes = args == ["on"] if args else not self.assume_yes
            print(f"--yes: {'on' if self.assume_yes else 'off'}")
        elif command == "clear" and not args:
            subprocess.run("cls", shell=True, check=False)
        else:
            print(_HELP)

    def _status(self):
        print(format_status(self.project_dir))
        settings = load_settings()
        print(f"auto_verify: {_display(settings['auto_verify'])}")
        print(f"verify_command: {json.dumps(settings['verify_command'], ensure_ascii=False)}")
        print(f"--yes: {'on' if self.assume_yes else 'off'}")
        if settings["mode"] == "auto":
            try:
                with AutoDriver():
                    print("CDP: reachable")
            except CDPConnectionError as error:
                print(f"CDP: unavailable ({error})")

    def _config(self, args):
        if args == ["list"]:
            print(json.dumps(load_settings(), ensure_ascii=False, indent=2))
        elif len(args) == 2 and args[0] == "get":
            print(_display(get_setting(args[1])))
        elif len(args) == 3 and args[0] == "set":
            value = args[2]
            if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
                value = value[1:-1]
            self._save(args[1], value)
        else:
            print("Usage: config list | config get <key> | config set <key> <value>")

    @staticmethod
    def _save(key, value):
        print(f"Saved {key} = {json.dumps(set_setting(key, value), ensure_ascii=False)}")


def run_shell(commands, run_task):
    commands.banner()
    while True:
        try:
            request = input("GRAFT > ").strip()
            if not commands.dispatch(request):
                try:
                    run_task(request)
                except (OSError, ValueError) as error:
                    print(f"graft: error: {error}")
        except (EOFError, UserQuit):
            return 0
        except KeyboardInterrupt:
            print()
