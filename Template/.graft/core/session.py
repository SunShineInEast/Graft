"""Run a bounded GRAFT conversation and journal each completed turn."""

import json
import sys
import time

from core.config import ConfigError, get_setting
from core.parser import ParseError, parse_response
from core.patcher import apply_file_action
from core.runner import run_command
from drivers.auto import AutoDriver, CDPConnectionError
from drivers.semi import SemiDriver, UserQuit


def _apply_actions(project_dir, response):
    try:
        actions = parse_response(response)
    except ParseError as error:
        return [{"type": "PARSE", "ok": False, "error": str(error)}], False

    reports = []
    for action in actions:
        kind = action["type"]
        if kind == "DONE":
            reports.append({"type": "DONE", "ok": True})
            return reports, True
        if kind == "RUN":
            result = run_command(project_dir, action["command"])
            reports.append({**action, **result, "ok": result["exit_code"] == 0})
        else:
            reports.append(apply_file_action(project_dir, action))
    return reports, False


def _fallback(project_dir, mock_response, error):
    print(f"Warning: {error}. Falling back to semi for this session.", file=sys.stderr)
    return SemiDriver(project_dir, mock_response)


def run_session(project_dir, request, mock_response, max_turns):
    mode = get_setting("mode")
    if mode == "semi":
        return _run_turns(project_dir, request, mock_response, max_turns, mode, SemiDriver(project_dir, mock_response))
    if mode != "auto":
        raise ConfigError("mode must be 'semi' or 'auto'")

    print("mode: auto", flush=True)
    try:
        auto = AutoDriver()
    except CDPConnectionError as error:
        driver = _fallback(project_dir, mock_response, error)
        return _run_turns(project_dir, request, mock_response, max_turns, mode, driver)

    with auto:
        driver = auto
        if mock_response is not None:
            print("CDP is reachable. Using the mock response without submitting a prompt.")
            driver = SemiDriver(project_dir, mock_response)
        return _run_turns(project_dir, request, mock_response, max_turns, mode, driver)


def _run_turns(project_dir, request, mock_response, max_turns, mode, driver):
    graft_dir = project_dir / ".graft"
    rules = (graft_dir / "GRAFT.md").read_text(encoding="utf-8")
    logs = graft_dir / "logs"
    logs.mkdir(exist_ok=True)
    run_id = time.time_ns()
    previous = "No previous turn."

    for turn in range(1, max_turns + 1):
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

        reports, done = _apply_actions(project_dir, response)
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
        if done:
            return 0 if all(report["ok"] for report in reports) else 1

    print(f"Reached the limit of {max_turns} turn(s) before DONE.")
    return 1
