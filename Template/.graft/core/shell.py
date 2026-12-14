"""Persistent project prompt and commands shared with the clipboard driver."""

import json
import subprocess
import sys
from threading import Lock

from core.bug_logger import BugLog
from core.config import ConfigError, change_allowlist, format_status, format_turns, get_setting, load_settings, set_setting
from core.log_viewer import LiveLog
from core.terminal import Terminal
from core.work import TurnCounters
from drivers.auto import AutoDriver, CDPConnectionError
from drivers.browser import BrowserError, BrowserManager
from drivers.targets import PROVIDER_PAGES


_HELP = """Commands (a leading / is required)
  /help, /status, /show (/login), /hide, /tile, /rotate, /clear, /exit, /quit
  /refresh (/reload), /refresh log, /newchat
  /log clear (/clear log), /log clean (/log strip), /log tail [N], /log copy
  /btw <question>, /steer <instructions>, /pause, /resume, /cancel
  /run <command>, /tree, /read <file>, /diff
  /allowlist | /allowlist remove <number> | /allowlist clear
  /buglog, /debug (/fix-bug)
  Attach a file with @path or @"path with spaces"; use /clip for a clipboard image.
  RUN approvals: /accept (/y), /deny (/n) (alias /d), /always (/a).
  /reply <answer> answers ASK. /reply alone reads a pending clipboard response.
  /afk [on|off] lets a configured local supervisor answer ASK for this session.
  /mode <semi|auto>, /semi, /auto
  /provider <gemini|chatgpt>, /gemini, /chatgpt
  /config list | /config get <key> | /config set <key> <value>
  Turn limits: max_turns (0 = unlimited), chat_turn_limit (0 = no automatic new chat)
  /yes [on|off]
  Text without a leading / is a task at the GRAFT prompt."""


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
    def __init__(self, project_dir, assume_yes=False, *, browser=None, turn_overrides=None):
        self.project_dir = project_dir
        self.assume_yes = assume_yes
        self.browser = browser if browser is not None else BrowserManager(project_dir)
        self.log = LiveLog(project_dir)
        self.bugs = BugLog(project_dir)
        self.terminal = Terminal()
        self.browser.notify_warning = self._browser_warning
        self.broker = None
        self._standalone_ask = None
        self.auto_input = Lock()
        self.turns = TurnCounters()
        self.turn_overrides = dict(turn_overrides or {})

    def settings(self):
        return {**load_settings(), **self.turn_overrides}

    @property
    def pending_ask(self):
        return self._standalone_ask or (self.broker.pending_ask if self.broker else None)

    def wait_for_answer(self, pending, control):
        message = (f"[ASK] {pending.question}\nAt GRAFT > type your answer, /reply <answer>, or /cancel.")
        self.log.write("[ASK] Waiting for user answer")
        if self.broker is not None and control is not None:
            return self.broker.ask("ask", message, control, context=pending)
        self._standalone_ask = pending
        try:
            self.notify(message)
            while True:
                line = input("GRAFT > ").strip()
                if not line:
                    continue
                if not line.startswith("/"):
                    return line
                verb, *args = line.split(maxsplit=1)
                if verb.lower() == "/cancel":
                    raise UserQuit
                if verb.lower() == "/reply" and args:
                    return args[0]
                self.dispatch(line)
        except EOFError as error:
            raise UserQuit from error
        finally:
            self._standalone_ask = None

    def prepare_browser(self):
        if get_setting("mode") == "auto":
            try:
                self.browser.ensure_browser_running()
            except BrowserError as error:
                self.bugs.failure("CDP", error)
                self.log.write(f"Warning: {error}. Tasks can fall back to semi.")
                print(f"Warning: {error}. Tasks can fall back to semi.", file=sys.stderr)
            else:
                self._activate_when_idle()

    def notify(self, message):
        self.terminal.notify(message)

    def _browser_warning(self, message):
        self.log.write(message)
        self.notify(message)

    def _activate_when_idle(self):
        if self.auto_input.acquire(blocking=False):
            try:
                self.activate_provider_tab(self.log.write, excluded_targets=self.browser.side_targets, bugs=self.bugs)
            finally:
                self.auto_input.release()

    @staticmethod
    def activate_provider_tab(log=None, *, excluded_targets=(), bugs=None):
        try:
            with AutoDriver(excluded_targets=excluded_targets) as driver:
                driver.activate_tab()
        except CDPConnectionError as error:
            if bugs is not None:
                bugs.failure("CDP", error)
            message = f"Warning: Could not activate the provider tab: {error}"
            if log is not None:
                log(message)
            print(message, file=sys.stderr)

    def banner(self):
        settings = self.settings()
        print("GRAFT")
        for key in ("mode", "provider", "cdp_port", "auto_verify", "verify_command", "afk_auto_ask",
                    "auto_launch_browser", "background_browser", "browser_profile_dir"):
            value = json.dumps(settings[key], ensure_ascii=False) if key == "verify_command" else _display(settings[key])
            print(f"{key}: {value}")
        print(format_turns(settings, self.turns.task_turn, self.turns.count(settings["provider"])))
        print(f"--yes: {'on' if self.assume_yes else 'off'}")
        print(_HELP)

    def dispatch(self, line):
        if not line.startswith("/"):
            return False
        parts = line.split(maxsplit=3)
        command, *args = parts
        typed = command
        command = command[1:].lower()
        if command not in {"help", "status", "show", "login", "hide", "mode", "semi", "auto", "provider", "gemini", "chatgpt",
                           "config", "yes", "afk", "clear", "exit", "quit", "tile", "rotate", "refresh", "reload", "newchat",
                           "allowlist", "log", "buglog"}:
            print(f"Unknown command {typed!r}. Type /help for available commands.")
            return True
        try:
            self._run(command, args)
        except (BrowserError, CDPConnectionError, ConfigError, OSError, subprocess.SubprocessError, ValueError) as error:
            if isinstance(error, (BrowserError, CDPConnectionError)):
                self.bugs.failure("CDP", error)
            self.log.write(f"Warning: {error}")
            print(f"graft: error: {error}")
        return True

    def _run(self, command, args):
        if command in {"exit", "quit"} and not args:
            raise UserQuit
        if command == "help" and not args:
            print(_HELP)
        elif command == "status" and not args:
            self._status()
        elif command == "buglog" and not args:
            print(self.bugs.read() or "No bugs have been logged.")
        elif command in {"show", "login"} and not args:
            self.browser.show_browser()
        elif command == "hide" and not args:
            self.browser.hide_browser()
        elif command == "tile" and not args:
            print(f"Window layout: {self.browser.tile()}")
        elif command == "rotate" and not args:
            print(f"Window layout: {self.browser.rotate()}")
        elif command == "refresh" and args == ["log"]:
            self.log.open()
        elif command == "log" or (command == "clear" and args == ["log"]):
            self._manage_log(args if command == "log" else ["clear"])
        elif command in {"refresh", "reload", "newchat"} and not args:
            self._browser_page(command)
        elif command == "allowlist":
            self._allowlist(args)
        elif command in {"semi", "auto"} and not args:
            self._save("mode", command)
        elif command in {"gemini", "chatgpt"} and not args:
            self._save("provider", command)
        elif command in {"mode", "provider"} and len(args) == 1:
            self._save(command, args[0])
        elif command == "config":
            self._config(args)
        elif command == "afk" and (not args or args in (["on"], ["off"])):
            if args:
                self.turn_overrides["afk_auto_ask"] = args == ["on"]
            print(f"afk_auto_ask: {_display(self.settings()['afk_auto_ask'])}")
        elif command == "yes" and (not args or args in (["on"], ["off"])):
            self.assume_yes = args == ["on"] if args else not self.assume_yes
            print(f"--yes: {'on' if self.assume_yes else 'off'}")
        elif command == "clear" and not args:
            subprocess.run("cls", shell=True, check=False)
        else:
            print(_HELP)

    def _manage_log(self, args):
        if args == ["clear"]:
            self.log.clear()
            self.notify("Live log cleared.")
        elif args in (["clean"], ["strip"]):
            self.log.clean()
            self.notify("Live log cleaned.")
        elif args == ["copy"]:
            self.log.copy()
            self.notify("Clean live log copied to the clipboard.")
        elif args[:1] == ["tail"] and len(args) <= 2:
            count = int(args[1]) if len(args) == 2 else 20
            self.notify(self.log.tail(count) or "Live log is empty.")
        else:
            self.notify("Usage: log clear | clean | strip | tail [N] | copy")

    def _status(self):
        settings = self.settings()
        if pending := self.pending_ask:
            print(f"[ASK] Waiting for user answer (turn {pending.turn}): {pending.question}")
        print(format_status(self.project_dir, settings=settings, task_turn=self.turns.task_turn,
                            chat_turn=self.turns.count(settings["provider"])))
        print(f"auto_verify: {_display(settings['auto_verify'])}")
        print(f"verify_command: {json.dumps(settings['verify_command'], ensure_ascii=False)}")
        print(f"--yes: {'on' if self.assume_yes else 'off'}")
        if settings["mode"] == "auto":
            try:
                with AutoDriver():
                    print("CDP: reachable")
            except CDPConnectionError as error:
                self.bugs.failure("CDP", error)
                print(f"CDP: unavailable ({error})")

    def _browser_page(self, command):
        self.browser.ensure_browser_running()
        with self.auto_input, AutoDriver(excluded_targets=self.browser.side_targets) as driver:
            if command == "newchat":
                self.new_chat(driver)
            else:
                driver.page_command("Page.reload", ignoreCache=True)

    def new_chat(self, driver):
        """Navigate under auto_input and reset only after the new page is ready."""
        url = PROVIDER_PAGES[driver.provider][0] + ("/app" if driver.provider == "gemini" else "/")
        driver.navigate_chat(url)
        self.turns.reset_chat(driver.provider)

    @staticmethod
    def _allowlist(args):
        if not args:
            commands = get_setting("allowed_commands")
            if not commands:
                print("Allowlist is empty.")
            for number, command in enumerate(commands, 1):
                print(f"{number}. {command!r}")
        elif args == ["clear"]:
            change_allowlist(list.clear)
            print("Allowlist cleared.")
        elif len(args) == 2 and args[0] == "remove" and args[1].isascii() and args[1].isdigit():
            number = int(args[1])

            def remove(commands):
                if not 1 <= number <= len(commands):
                    raise ConfigError("Allowlist entry is out of range")
                commands.pop(number - 1)

            change_allowlist(remove)
            print(f"Removed allowlist entry {number}.")
        else:
            print("Usage: /allowlist [remove <number> | clear]")

    def _config(self, args):
        if args == ["list"]:
            print(json.dumps(self.settings(), ensure_ascii=False, indent=2))
        elif len(args) == 2 and args[0] == "get":
            print(_display(self.turn_overrides[args[1]] if args[1] in self.turn_overrides else get_setting(args[1])))
        elif len(args) == 3 and args[0] == "set":
            value = args[2]
            if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
                value = value[1:-1]
            self._save(args[1], value)
        else:
            print("Usage: /config list | /config get <key> | /config set <key> <value>")

    def _save(self, key, value):
        saved = set_setting(key, value)
        self.turn_overrides.pop(key, None)
        print(f"Saved {key} = {json.dumps(saved, ensure_ascii=False)}")
        if key == "mode" and saved == "auto":
            self.prepare_browser()
        elif key == "provider" and get_setting("mode") == "auto":
            self._activate_when_idle()


def run_shell(commands, run_task, *, no_log_window=False):
    from core.repl import run_repl

    return run_repl(commands, run_task, no_log_window=no_log_window)
