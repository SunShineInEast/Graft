"""Command-line interface for GRAFT."""

import argparse
import json
from pathlib import Path

from core.bug_logger import BugLog
from core.config import ConfigError, format_status, get_setting, load_settings, set_setting
from core.session import run_session
from core.shell import ShellCommands, run_shell
from core.state import StateError
from drivers.browser import BrowserError, BrowserManager
from drivers.cdp import AutoTurnError


def _print_value(value):
    if isinstance(value, str):
        print(value)
    else:
        print(json.dumps(value, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="Manage GRAFT project settings.")
    parser.add_argument("--mode", choices=("semi", "auto"), help="Save the startup mode.")
    parser.add_argument("--provider", choices=("gemini", "chatgpt"), help="Save the startup provider.")
    parser.add_argument("-y", "--yes", dest="startup_yes", action="store_true", help="Approve RUN commands at the GRAFT prompt.")
    parser.add_argument("--no-log-window", action="store_true", help="Keep the live log on disk without opening a console automatically.")
    parser.add_argument("--max-turns", dest="startup_max_turns", type=int, default=5, help="Maximum turns per task at the GRAFT prompt.")
    parser.add_argument("--mock-response", dest="shell_mock", type=Path, help="Use a UTF-8 reply for tasks at the GRAFT prompt.")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("status", help="Show the project directory and current settings.")
    commands.add_parser("show", aliases=["login"], help="Show the isolated Edge window.")
    commands.add_parser("hide", help="Move the isolated Edge window offscreen.")
    config = commands.add_parser("config", help="Read or update settings.")
    actions = config.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="Print all settings as JSON.")
    getter = actions.add_parser("get", help="Print the value of one setting.")
    getter.add_argument("key")
    setter = actions.add_parser("set", help="Save a new value for one setting.")
    setter.add_argument("key")
    setter.add_argument("value")
    run = commands.add_parser("run", help="Run a bounded GRAFT conversation.")
    run.add_argument("request", help="Task to send to the AI.")
    run.add_argument("--mock-response", type=Path, help="Use a UTF-8 test reply in either mode.")
    run.add_argument("--max-turns", type=int, help="Maximum number of turns (default: 5).")
    run.add_argument("-y", "--yes", action="store_true", help="Approve all AI-generated RUN commands.")
    args = parser.parse_args()
    project_dir = Path(__file__).resolve().parents[1]
    browser = BrowserManager(project_dir)

    try:
        if args.mode is not None:
            set_setting("mode", args.mode)
        if args.provider is not None:
            set_setting("provider", args.provider)
        if args.command is None:
            if args.startup_max_turns < 1:
                parser.error("--max-turns must be at least 1")
            shell_commands = ShellCommands(project_dir, args.startup_yes, browser=browser)
            return run_shell(shell_commands, lambda request, control: run_session(
                project_dir, request, args.shell_mock, args.startup_max_turns, commands=shell_commands, control=control,
            ), no_log_window=args.no_log_window)
        if args.command == "status":
            print(format_status(project_dir))
        elif args.command in {"show", "login"}:
            browser.show_browser()
            if browser.owns_browser:
                try:
                    input("Press Enter to close this standalone GRAFT browser. ")
                except EOFError:
                    pass
        elif args.command == "hide":
            browser.hide_browser()
        elif args.command == "run":
            max_turns = args.startup_max_turns if args.max_turns is None else args.max_turns
            if max_turns < 1:
                run.error("--max-turns must be at least 1")
            shell_commands = ShellCommands(project_dir, args.yes or args.startup_yes, browser=browser)
            return run_session(project_dir, args.request, args.mock_response, max_turns, commands=shell_commands)
        elif args.action == "list":
            print(json.dumps(load_settings(), ensure_ascii=False, indent=2))
        elif args.action == "get":
            _print_value(get_setting(args.key))
        else:
            _print_value(set_setting(args.key, args.value))
            if args.key == "provider" and get_setting("mode") == "auto":
                ShellCommands.activate_provider_tab(bugs=BugLog(project_dir))
    except (BrowserError, ConfigError, AutoTurnError, StateError, OSError, UnicodeError) as error:
        parser.exit(1, f"graft: error: {error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "\nGRAFT run interrupted.\n")
    finally:
        browser.close_managed_browser()


if __name__ == "__main__":
    raise SystemExit(main())
