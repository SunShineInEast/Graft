"""Phase 1 command-line interface for GRAFT."""

import argparse
import json
from pathlib import Path

from core.config import ConfigError, get_setting, load_settings, set_setting


def _print_value(value):
    if isinstance(value, str):
        print(value)
    else:
        print(json.dumps(value, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="Manage GRAFT project settings.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Show the project directory and current settings.")
    config = commands.add_parser("config", help="Read or update settings.")
    actions = config.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="Print all settings as JSON.")
    getter = actions.add_parser("get", help="Print the value of one setting.")
    getter.add_argument("key")
    setter = actions.add_parser("set", help="Save a new value for one setting.")
    setter.add_argument("key")
    setter.add_argument("value")
    args = parser.parse_args()

    try:
        if args.command == "status":
            settings = load_settings()
            print(f"project_dir: {Path(__file__).resolve().parents[1]}")
            for key in ("mode", "provider", "cdp_port"):
                print(f"{key}: {settings[key]}")
        elif args.action == "list":
            print(json.dumps(load_settings(), ensure_ascii=False, indent=2))
        elif args.action == "get":
            _print_value(get_setting(args.key))
        else:
            _print_value(set_setting(args.key, args.value))
    except (ConfigError, OSError) as error:
        parser.exit(1, f"graft: error: {error}\n")


if __name__ == "__main__":
    main()
