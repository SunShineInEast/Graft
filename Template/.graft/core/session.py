"""Run a bounded GRAFT conversation and journal each completed turn."""

import json
import sys
import time

from core.config import ConfigError, get_setting, load_settings
from core.parser import ParseError, parse_response
from core.patcher import apply_file_action
from core.project_files import read_project_file
from core.runner import run_command
from core.state import StateError, sync_project_tree, update_project_state
from drivers.auto import AutoDriver, CDPConnectionError
from drivers.semi import SemiDriver, UserQuit


def _approve_run(command):
    print(f"AI requested RUN: {command!r}")
    try:
        return input("Run this command? [y/N] ").strip().lower() in {"y", "yes"}
    except EOFError:
        return False


def _apply_actions(project_dir, response, assume_yes):
    try:
        actions = parse_response(response)
    except ParseError as error:
        return [{"type": "PARSE", "ok": False, "error": str(error)}], False

    reports = []
    for action in actions:
        kind = action["type"]
        if kind == "DONE":
            return reports, True
        if kind == "RUN":
            command = action["command"]
            if assume_yes or _approve_run(command):
                result = run_command(project_dir, command)
                reports.append({**action, **result, "ok": result["exit_code"] == 0})
            else:
                reports.append({**action, "ok": False, "skipped": True, "error": "RUN was declined"})
        elif kind == "READ":
            reports.append(read_project_file(project_dir, action["path"]))
        elif kind == "STATE":
            try:
                update_project_state(project_dir, action["content"])
                reports.append({"type": "STATE", "ok": True})
            except (StateError, OSError, UnicodeError) as error:
                reports.append({"type": "STATE", "ok": False, "error": str(error)})
        else:
            reports.append(apply_file_action(project_dir, action))
    return reports, False


def _verify_changes(project_dir, reports):
    if not any(report["ok"] and report["type"] in {"WRITE", "PATCH"} for report in reports):
        return None
    settings = load_settings()
    command = settings["verify_command"]
    if settings["auto_verify"] is not True or not isinstance(command, str) or not command.strip():
        return None
    result = run_command(project_dir, command)
    return {"type": "VERIFY", "command": command, **result, "ok": result["exit_code"] == 0}


def _fallback(project_dir, mock_response, error):
    print(f"Warning: {error}. Falling back to semi for this session.", file=sys.stderr)
    return SemiDriver(project_dir, mock_response)


def run_session(project_dir, request, mock_response, max_turns, *, assume_yes=False):
    mode = get_setting("mode")
    if mode == "semi":
        driver = SemiDriver(project_dir, mock_response)
        return _run_turns(project_dir, request, mock_response, max_turns, mode, driver, assume_yes)
    if mode != "auto":
        raise ConfigError("mode must be 'semi' or 'auto'")

    print("mode: auto", flush=True)
    try:
        auto = AutoDriver()
    except CDPConnectionError as error:
        driver = _fallback(project_dir, mock_response, error)
        return _run_turns(project_dir, request, mock_response, max_turns, mode, driver, assume_yes)

    with auto:
        driver = auto
        if mock_response is not None:
            print("CDP is reachable. Using the mock response without submitting a prompt.")
            driver = SemiDriver(project_dir, mock_response)
        return _run_turns(project_dir, request, mock_response, max_turns, mode, driver, assume_yes)


def _run_turns(project_dir, request, mock_response, max_turns, mode, driver, assume_yes):
    graft_dir = project_dir / ".graft"
    logs = graft_dir / "logs"
    logs.mkdir(exist_ok=True)
    run_id = time.time_ns()
    previous = "No previous turn."
    failed_verification = None

    for turn in range(1, max_turns + 1):
        rules = sync_project_tree(project_dir)
        prompt = f"{rules}\n\n## User request\n\n{request}\n\n## Previous turn results\n\n{previous}"
        try:
            try:
                driver.send_prompt(prompt)
                response = driver.receive_response()
            except CDPConnectionError as error:
                driver.close()
                driver = _fallback(project_dir, mock_response, error)
                driver.send_prompt(prompt)
                response = driver.receive_response()
        except UserQuit:
            print("GRAFT run stopped by user.")
            return 0

        reports, done = _apply_actions(project_dir, response, assume_yes)
        verification = _verify_changes(project_dir, reports)
        if verification is not None:
            reports.append(verification)
            failed_verification = None if verification["ok"] else verification
        waiting_for_read = any(report["type"] == "READ" for report in reports)
        if done and failed_verification is not None:
            reports.append({"type": "DONE", "ok": False, "error": "Fix the verification failure before DONE"})
        elif done and waiting_for_read:
            reports.append({"type": "DONE", "ok": False, "error": "Review the READ result in the next turn before DONE"})
        elif done:
            reports.append({"type": "DONE", "ok": True})
        record = {
            "turn": turn, "mode": mode, "driver": driver.name,
            "request": request, "response": response, "results": reports,
        }
        log_path = logs / f"run-{run_id}-turn-{turn:02}.json"
        with log_path.open("x", encoding="utf-8") as log:
            json.dump(record, log, ensure_ascii=False, indent=2)
            log.write("\n")
        previous = json.dumps(reports, ensure_ascii=False, indent=2)
        print(f"Turn {turn} ({log_path.relative_to(project_dir)})\n{previous}")
        if failed_verification is not None and verification is None:
            previous += "\n\n## Unresolved verification failure\n\n"
            previous += json.dumps(failed_verification, ensure_ascii=False, indent=2)
        if done and failed_verification is None and not waiting_for_read:
            sync_project_tree(project_dir)
            return 0 if all(report["ok"] for report in reports) else 1

    sync_project_tree(project_dir)
    reason = "with an unresolved verification failure" if failed_verification is not None else "before DONE"
    print(f"Reached the limit of {max_turns} turn(s) {reason}.")
    return 1
