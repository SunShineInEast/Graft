"""Command-line interface for GRAFT."""

import argparse
import json
from pathlib import Path

from core.config import ConfigError, format_status, get_setting, load_settings, set_setting
from core.session import run_session
from core.shell import ShellCommands, run_shell
from core.state import StateError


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
    parser.add_argument("--mock-response", dest="shell_mock", type=Path, help="Use a UTF-8 reply for tasks at the GRAFT prompt.")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("status", help="Show the project directory and current settings.")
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
    run.add_argument("--max-turns", type=int, default=5, help="Maximum number of turns (default: 5).")
    run.add_argument("-y", "--yes", action="store_true", help="Approve all AI-generated RUN commands.")
    args = parser.parse_args()
    project_dir = Path(__file__).resolve().parents[1]

    try:
        if args.mode is not None:
            set_setting("mode", args.mode)
        if args.provider is not None:
            set_setting("provider", args.provider)
        if args.command is None:
            shell_commands = ShellCommands(project_dir, args.startup_yes)
            return run_shell(shell_commands, lambda request: run_session(
                project_dir, request, args.shell_mock, 5, commands=shell_commands,
            ))
        if args.command == "status":
            print(format_status(project_dir))
        elif args.command == "run":
            if args.max_turns < 1:
                run.error("--max-turns must be at least 1")
            return run_session(project_dir, args.request, args.mock_response, args.max_turns,
                               assume_yes=args.yes or args.startup_yes)
        elif args.action == "list":
            print(json.dumps(load_settings(), ensure_ascii=False, indent=2))
        elif args.action == "get":
            _print_value(get_setting(args.key))
        else:
            _print_value(set_setting(args.key, args.value))
    except (ConfigError, StateError, OSError, UnicodeError) as error:
        parser.exit(1, f"graft: error: {error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "\nGRAFT run interrupted.\n")


if __name__ == "__main__":
    raise SystemExit(main())
