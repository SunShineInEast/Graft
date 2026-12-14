"""Load and update the project's UTF-8 settings file."""

import json
import re
import threading
import time
from pathlib import Path


DEFAULT_SETTINGS = {
    "mode": "semi",
    "provider": "gemini",
    "cdp_port": 9222,
    "auto_verify": False,
    "verify_command": "",
    "auto_launch_browser": True,
    "background_browser": True,
    "browser_profile_dir": "",
    "allowed_commands": [],
    "open_log_window": True,
    "protected_paths": [".env", "*.pem", "*.key"],
    "response_timeout": 180,
    "start_timeout": 45,
}
SETTINGS_PATH = Path(__file__).resolve().parents[1] / "settings.json"
_LOCK = threading.RLock()


class ConfigError(ValueError):
    """The settings file or a requested setting is invalid."""


def _save(settings):
    contents = json.dumps(settings, ensure_ascii=False, indent=2) + "\n"
    temporary_path = SETTINGS_PATH.with_suffix(f".{time.time_ns()}.tmp")
    temporary_file = temporary_path.open("x", encoding="utf-8")
    try:
        with temporary_file:
            temporary_file.write(contents)
        temporary_path.replace(SETTINGS_PATH)
    finally:
        temporary_path.unlink(missing_ok=True)


def _read():
    try:
        contents = SETTINGS_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return DEFAULT_SETTINGS.copy(), True
    except UnicodeDecodeError as error:
        raise ConfigError(f"Invalid UTF-8 in {SETTINGS_PATH}") from error

    try:
        settings = json.loads(contents)
    except json.JSONDecodeError as error:
        raise ConfigError(f"Invalid JSON in {SETTINGS_PATH}: {error}") from error
    if not isinstance(settings, dict):
        raise ConfigError(f"Expected a JSON object in {SETTINGS_PATH}")
    needs_save = not DEFAULT_SETTINGS.keys() <= settings.keys()
    return {**DEFAULT_SETTINGS, **settings}, needs_save


def load_settings():
    with _LOCK:
        settings, needs_save = _read()
        for key in ("auto_launch_browser", "background_browser", "browser_profile_dir", "open_log_window", "allowed_commands"):
            value = settings[key]
            if type(value) is not type(DEFAULT_SETTINGS[key]):
                raise ConfigError(f"Invalid type for {key} in settings.json")
        for key in ("allowed_commands", "protected_paths"):
            _validate_string_list(key, settings[key])
        for key in ("response_timeout", "start_timeout"):
            settings[key] = _coerce(key, settings[key])
        if needs_save:
            _save(settings)
        return settings


def _validate_string_list(key, value):
    if not isinstance(value, list) or any(not isinstance(entry, str) for entry in value):
        raise ConfigError(f"{key} must be a JSON array of strings")
    return value


def change_allowlist(change):
    with _LOCK:
        values = load_settings()["allowed_commands"].copy()
        change(values)
        return set_setting("allowed_commands", values)


def get_setting(key):
    settings = load_settings()
    if key not in settings:
        raise ConfigError(f"Unknown setting: {key}")
    return settings[key]


def format_status(project_dir):
    settings = load_settings()
    fields = [f"project_dir: {project_dir}"]
    fields.extend(f"{key}: {settings[key]}" for key in ("mode", "provider", "cdp_port"))
    return "\n".join(fields)


def _coerce(key, value):
    if key == "mode" and value not in ("semi", "auto"):
        raise ConfigError("mode must be 'semi' or 'auto'")
    if key == "provider" and value not in ("gemini", "chatgpt"):
        raise ConfigError("provider must be 'gemini' or 'chatgpt'")
    if key == "cdp_port":
        message = "cdp_port must be an integer from 1 to 65535"
        if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value.strip()):
            try:
                value = int(value)
            except ValueError as error:
                raise ConfigError(message) from error
        if type(value) is not int or not 1 <= value <= 65535:
            raise ConfigError(message)
    if key in {"response_timeout", "start_timeout"}:
        if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 10:
            value = int(value)
        if type(value) is not int or value <= 0:
            raise ConfigError(f"{key} must be a positive integer in seconds")
    if key in {"allowed_commands", "protected_paths"}:
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError as error:
                raise ConfigError(f"{key} must be a JSON array of strings") from error
        return _validate_string_list(key, value)
    if key in {"auto_verify", "auto_launch_browser", "background_browser", "open_log_window"} and type(value) is not bool:
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in ("true", "false"):
                return normalized == "true"
        raise ConfigError(f"{key} must be 'true' or 'false'")
    if key in {"verify_command", "browser_profile_dir"} and not isinstance(value, str):
        raise ConfigError(f"{key} must be a string")
    return value


def set_setting(key, value):
    if key not in DEFAULT_SETTINGS:
        raise ConfigError(f"Unknown setting: {key}")
    value = _coerce(key, value)
    with _LOCK:
        settings, _ = _read()
        settings[key] = value
        _save(settings)
    return value
