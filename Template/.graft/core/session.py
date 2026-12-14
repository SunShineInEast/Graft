"""Run a GRAFT task and journal each completed turn."""

import json
import sys
import time
from contextlib import ExitStack

from core.approval import approve_run
from core.attachments import resolve_references
from core.bug_logger import BugLog
from core.config import ConfigError, load_settings
from core.inspector import INSPECTIONS, inspect_project
from core.parser import MAX_RESPONSE_LINES, ParseError, check_repair, contains_action_tag, parse_response
from core.patcher import apply_file_action
from core.run_logs import record_command, record_inspection
from core.runner import run_command
from core.shell import DriverSettingsChanged, ShellCommands, UserQuit, driver_settings
from core.state import (StateError, has_open_plan, parse_state_update, record_clarification, start_task,
                        sync_project_tree, turn_prompt, update_project_state)
from core.supervisor import Supervisor
from core.work import PendingAsk, held
from drivers.auto import AutoDriver, CDPConnectionError, ContextWindowFull
from drivers.browser import BrowserError
from drivers.cdp import AutoTurnError, PromptSubmissionError
from drivers.semi import SemiDriver


_PROTOCOL_NUDGE = (
    "Please answer the previous request in a single ````text block closed with ````. "
    "Use GRAFT actions such as @@@TREE@@@ or @@@READ: path@@@. "
    "For a spoken answer use @@@SAY@@@, then @@@END@@@ and @@@DONE@@@ on separate lines."
)


def _chatgpt_prose(driver, response):
    return (isinstance(driver, AutoDriver) and driver.provider == "chatgpt" and bool(response.strip())
            and "@@@" not in response and "<<<" not in response and not contains_action_tag(response))


def _log_result(log, result, target=None):
    if result["ok"]:
        status = "OK"
    elif "exit_code" in result:
        status = f"Failed (exit {result['exit_code']})"
    else:
        status = result.get("error") or "Failed"
    log(f"[{result['type']}] {status}" + (f" ({target!r})" if target else ""))


def _validated_actions(response):
    actions = parse_response(response, enforce_workflow=True)
    for action in actions:
        if action["type"] == "UPDATE_GRAFT":
            parse_state_update(action["content"])
    return actions


def _repair_actions(response, error):
    if not contains_action_tag(response) or len(response.splitlines()) > MAX_RESPONSE_LINES:
        return None
    repaired = Supervisor(load_settings()).repair(response, error)
    if not repaired:
        return None
    try:
        actions = _validated_actions(repaired)
        check_repair(response, repaired, actions)
        for action in actions:
            if action["type"] == "UPDATE_GRAFT" and "@@@UPDATE_GRAFT@@@" not in response:
                if set(parse_state_update(action["content"])) != {"TRACE"}:
                    return None
                action["append_trace"] = True
    except (ParseError, StateError):
        return None
    return actions


def _apply_actions(project_dir, response, assume_yes, *, commands=None, control=None, request=""):
    log = commands.log.write if commands is not None else lambda message: None
    notify = commands.notify if commands is not None else print
    try:
        actions = _validated_actions(response)
    except (ParseError, StateError) as error:
        actions = _repair_actions(response, error)
        if not actions:
            BugLog(project_dir).failure("PARSE", error)
            result = {"type": "PARSE", "ok": False, "error": str(error)}
            _log_result(log, result)
            return [result], False
        log("[SUPERVISOR] Repaired protocol")

    reports = []
    for action in actions:
        if control is not None:
            control.checkpoint()
        kind = action["type"]
        target = action.get("path")
        if kind == "DONE":
            return reports, True
        if kind == "RUN":
            command = action["command"]
            approved = approve_run(command, commands.assume_yes if commands is not None else assume_yes, log,
                                   broker=commands.broker if control is not None and commands is not None else None,
                                   control=control)
            if approved:
                if control is not None:
                    control.checkpoint()
                result = _run_logged(project_dir, kind, command, control=control)
                reports.append({**action, **result, "ok": result["exit_code"] == 0})
            else:
                reports.append({**action, "ok": False, "skipped": True, "error": "RUN was declined"})
        elif kind in INSPECTIONS:
            report = inspect_project(project_dir, action)
            record_inspection(project_dir, action, report)
            reports.append(report)
        elif kind == "UPDATE_GRAFT":
            try:
                update_project_state(project_dir, action["content"], append_trace=action.get("append_trace", False))
                reports.append({"type": kind, "ok": True})
            except (StateError, OSError, UnicodeError) as error:
                reports.append({"type": kind, "ok": False, "error": str(error)})
        elif kind == "SAY":
            notify(action["content"])
            reports.append({**action, "ok": True})
        elif kind == "ASK":
            question = action["content"]
            shell = commands or ShellCommands(project_dir, assume_yes)
            pending = PendingAsk(question, request, shell.turns.task_turn)
            settings = shell.settings()
            answer = Supervisor(settings).answer(project_dir, pending) if settings["afk_auto_ask"] else ""
            automated = bool(answer)
            if not automated:
                answer = shell.wait_for_answer(pending, control)
            if control is not None:
                control.check_cancelled()
            record_clarification(project_dir, question, answer, automated=automated)
            if automated:
                log("[SUPERVISOR] Auto-answered ASK")
            reports.append({**action, "answer": answer, "automated": automated, "ok": True})
        else:
            reports.append(apply_file_action(project_dir, action))
        result = reports[-1]
        if kind == "PATCH" and not result["ok"]:
            BugLog(project_dir).failure("PATCH", f"{target!r}: {result['error']}")
        _log_result(log, result, target)
    return reports, False


def _run_logged(project_dir, kind, command, *, control=None):
    result = run_command(project_dir, command, control=control)
    BugLog(project_dir).command(kind, command, result)
    record_command(project_dir, kind, command, result)
    return result


def _verify_changes(project_dir, reports, *, control=None):
    if not any(report["ok"] and report["type"] in {"WRITE", "PATCH"} for report in reports):
        return None
    settings = load_settings()
    command = settings["verify_command"]
    if settings["auto_verify"] is not True or not isinstance(command, str) or not command.strip():
        return None
    if control is not None:
        control.checkpoint()
    result = _run_logged(project_dir, "VERIFY", command, control=control)
    return {"type": "VERIFY", "command": command, **result, "ok": result["exit_code"] == 0}


def _fallback(project_dir, mock_response, commands, error, control=None):
    commands.bugs.failure("CDP", error)
    warning = f"Warning: {error}. Falling back to semi for this session."
    commands.log.write(warning)
    if control is None:
        print(warning, file=sys.stderr)
    else:
        commands.notify(warning)
    return SemiDriver(project_dir, mock_response, commands=commands, control=control)


def _select_driver(project_dir, mock_response, commands, connections, control=None):
    mode, provider, _ = driver_settings()
    if mode == "semi":
        return SemiDriver(project_dir, mock_response, commands=commands, control=control)
    if mode != "auto":
        raise ConfigError("mode must be 'semi' or 'auto'")

    commands.notify("mode: auto")
    try:
        commands.browser.ensure_browser_running()
        auto = connections.enter_context(AutoDriver(excluded_targets=commands.browser.side_targets,
                                                    checkpoint=control.checkpoint if control else None,
                                                    progress=commands.log.write,
                                                    clock=control.clock if control else None,
                                                    project_dir=project_dir))
    except (BrowserError, CDPConnectionError) as error:
        return _fallback(project_dir, mock_response, commands, error, control)

    if mock_response is not None:
        commands.notify("CDP is reachable. Using the mock response without submitting a prompt.")
        return SemiDriver(project_dir, mock_response, commands=commands, control=control)
    commands.notify(f"[AUTO | {provider.upper()}]")
    return auto


def _exchange(driver, build_prompt, project_dir, mock_response, commands, connections, *, control=None, images=(),
              nudge=False):
    recovery = None
    while True:
        try:
            if control is not None:
                control.checkpoint()
            if isinstance(driver, SemiDriver):
                with driver.clipboard_access():
                    history = commands.turns.history(driver.settings[1])
                    prompt = _PROTOCOL_NUDGE if nudge else build_prompt(history)
                    driver.attach_images(() if nudge else images)
                    driver.send_prompt(prompt)
                    history.fresh = False
                    return driver, driver.receive_response(), history
            with held(commands.auto_input, control):
                limit = commands.settings()["chat_turn_limit"]
                handoff = ""
                if recovery or (not nudge and limit and commands.turns.count(driver.provider) >= limit):
                    handoff = commands.turns.history(driver.provider).handoff(project_dir)
                    if not recovery:
                        commands.log.write(f"[CHAT] Turn limit ({limit}) reached -> rotating to new chat")
                    commands.turns.rotated_this_turn = True
                    try:
                        commands.new_chat(driver)
                    except CDPConnectionError as error:
                        raise AutoTurnError(f"Could not start a new {driver.provider} chat: {error}") from error
                    if recovery:
                        commands.log.write(f"[CHAT] {recovery} -> rotated to new chat")
                history = commands.turns.history(driver.provider)
                prompt = _PROTOCOL_NUDGE if nudge and not recovery else build_prompt(history, handoff)
                if nudge and recovery:
                    prompt += "\n\n" + _PROTOCOL_NUDGE
                driver.attach_images(images if not nudge or recovery else ())
                driver.send_prompt(prompt)
                history.fresh = False
                if not nudge or recovery:
                    commands.turns.sent(driver.provider)
            return driver, driver.receive_response(), history
        except DriverSettingsChanged:
            driver = _select_driver(project_dir, mock_response, commands, connections, control)
        except AutoTurnError as error:
            if driver.provider == "chatgpt" and not commands.turns.rotated_this_turn:
                if isinstance(error, ContextWindowFull):
                    recovery = "Context window full"
                    continue
                if isinstance(error, PromptSubmissionError) and commands.turns.count(driver.provider) >= 1:
                    recovery = "Send blocked"
                    continue
            commands.bugs.failure("CDP", error, details=error.diagnostics)
            raise
        except CDPConnectionError as error:
            driver.close()
            driver = _fallback(project_dir, mock_response, commands, error, control)


def run_session(project_dir, request, mock_response, max_turns=None, *, assume_yes=False, commands=None, control=None):
    with ExitStack() as connections:
        if commands is None:
            commands = ShellCommands(project_dir, assume_yes)
            connections.callback(commands.browser.close_managed_browser)
        commands.turns.begin_turn(0)
        prompt_request, images = resolve_references(project_dir, request)
        start_task(project_dir, request)
        commands.log.write("Task started")
        driver = _select_driver(project_dir, mock_response, commands, connections, control)
        return _run_turns(project_dir, prompt_request, mock_response, max_turns, driver, commands, connections,
                          control=control, images=images)


def _run_turns(project_dir, request, mock_response, max_turns, driver, commands, connections, *, control=None, images=()):
    graft_dir = project_dir / ".graft"
    logs = graft_dir / "logs"
    logs.mkdir(exist_ok=True)
    run_id = time.time_ns()
    previous = "No previous turn."
    failed_verification = None
    nudged = False
    active_settings = driver_settings()

    turn = 0
    while True:
        if control is not None:
            control.checkpoint()
        limit = commands.settings()["max_turns"] if max_turns is None else max_turns
        if limit and turn >= limit:
            break
        turn += 1
        commands.turns.begin_turn(turn)
        if driver_settings() != active_settings:
            if isinstance(driver, AutoDriver):
                driver.close()
            driver = _select_driver(project_dir, mock_response, commands, connections, control)
            active_settings = driver_settings()
        guidance = control.next_guidance() if control is not None else ""

        def build_prompt(history, handoff=""):
            prompt = turn_prompt(project_dir, request, previous, turn)
            context = history.prompt_context(project_dir, turn, handoff)
            if context:
                prompt += "\n\n" + context
            if guidance:
                prompt += f"\n\n## Updated user instructions\n\n{guidance}"
            return prompt

        turn_images = images if turn == 1 else ()
        commands.log.write(f"Turn {turn} started")
        prior_bugs = commands.bugs.read()
        started = time.monotonic()
        initial_prose = None
        try:
            driver, response, history = _exchange(driver, build_prompt, project_dir, mock_response, commands,
                                                  connections, control=control, images=turn_images)
            if not nudged and _chatgpt_prose(driver, response):
                initial_prose = response
                nudged = True
                commands.log.write("[CHATGPT] Requesting GRAFT tags (once)")
                driver, response, history = _exchange(driver, build_prompt, project_dir, mock_response, commands,
                                                      connections, control=control, images=turn_images, nudge=True)
        except UserQuit:
            commands.log.write(f"Turn {turn} ended (cancelled)")
            commands.notify("GRAFT run stopped by user.")
            return 0
        except AutoTurnError as error:
            commands.log.write(f"Turn {turn} ended ({error})")
            raise

        commands.log.write(f"Turn {turn} response received in {time.monotonic() - started:.1f}s")
        try:
            if nudged and _chatgpt_prose(driver, response):
                commands.notify(response)
                reports = [{"type": "SAY", "content": response, "ok": True}]
                _log_result(commands.log.write, reports[0])
                done = False
            else:
                reports, done = _apply_actions(project_dir, response, commands.assume_yes, commands=commands,
                                               control=control, request=request)
        except UserQuit:
            commands.log.write(f"Turn {turn} ended (cancelled)")
            commands.notify("GRAFT run stopped by user.")
            return 0
        explicit_done = done
        only_say = bool(reports) and all(report["type"] == "SAY" and report["ok"] for report in reports)
        done = done or only_say
        verification = _verify_changes(project_dir, reports, control=control)
        if verification is not None:
            _log_result(commands.log.write, verification)
            reports.append(verification)
            failed_verification = None if verification["ok"] else verification
        waiting_for_read = any(report["type"] in INSPECTIONS for report in reports)
        denied_run = any(report["type"] == "RUN" and report.get("skipped") for report in reports)
        open_plan = explicit_done and has_open_plan(project_dir)
        action_failed = any(not report["ok"] and not report.get("skipped") and report["type"] != "VERIFY"
                            for report in reports)
        if done and action_failed:
            reports.append({"type": "DONE", "ok": False, "error": "Ignored because an action failed in this turn"})
        elif done and failed_verification is not None:
            reports.append({"type": "DONE", "ok": False, "error": "Fix the verification failure before DONE"})
        elif done and waiting_for_read:
            reports.append({"type": "DONE", "ok": False, "error": "Review inspection results in the next turn before DONE"})
        elif done and denied_run:
            reports.append({"type": "DONE", "ok": False, "error": "Review the declined RUN in the next turn before DONE"})
        elif open_plan:
            reports.append({"type": "DONE", "ok": False, "error": "Finish and check all steps in [PLAN] before DONE"})
        elif done:
            reports.append({"type": "DONE", "ok": True})
        if done:
            _log_result(commands.log.write, reports[-1])
            done = reports[-1]["ok"]
        if all(report["ok"] for report in reports):
            if verification is not None:
                commands.bugs.resolved("VERIFY", prior_bugs)
            elif explicit_done and any(report["type"] == "DONE" for report in reports):
                commands.bugs.resolved("DONE", prior_bugs)
        # /newchat can replace the active history while the old turn is still executing.
        history.record(reports)
        mode, provider, _ = driver_settings()
        if isinstance(driver, AutoDriver):
            provider = driver.provider
        record = {
            "turn": turn, "mode": mode, "provider": provider, "driver": driver.name,
            "request": request, "response": response, "results": reports,
        }
        if initial_prose is not None:
            record["response_before_nudge"] = initial_prose
        log_path = logs / f"run-{run_id}-turn-{turn:02}.json"
        with log_path.open("x", encoding="utf-8") as log:
            json.dump(record, log, ensure_ascii=False, indent=2)
            log.write("\n")
        previous = json.dumps(reports, ensure_ascii=False, indent=2)
        summary = f"Turn {turn} ({log_path.relative_to(project_dir)})\n{previous}"
        commands.log.write(f"Turn {turn} ended ({log_path.name})")
        if control is None and not only_say:
            commands.notify(summary)
        if failed_verification is not None and verification is None:
            previous += "\n\n## Unresolved verification failure\n\n"
            previous += json.dumps(failed_verification, ensure_ascii=False, indent=2)
        if done:
            sync_project_tree(project_dir)
            return 0 if all(report["ok"] for report in reports) else 1

    sync_project_tree(project_dir)
    reason = "with an unresolved verification failure" if failed_verification is not None else "before DONE"
    commands.notify(f"Reached the limit of {limit} turn(s) {reason}.")
    return 1
