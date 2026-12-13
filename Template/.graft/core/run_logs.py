"""Keep the latest command output and inspection activity available to the AI."""

import json

from core.project_files import resolve_project_path, write_text_atomic


def record_command(project_root, kind, command, result):
    latest = resolve_project_path(project_root, ".graft/logs/last_run.log")
    previous = resolve_project_path(project_root, ".graft/logs/prev_run.log")
    if latest.exists():
        with latest.open(encoding="utf-8", newline="") as source:
            write_text_atomic(previous, source.read())

    stdout, stderr = result["stdout"], result["stderr"]
    stdout_separator = "" if stdout.endswith("\n") else "\n"
    stderr_separator = "" if stderr.endswith("\n") else "\n"
    header = f"{kind} {command}\nexit_code: {result['exit_code']}\n"
    write_text_atomic(latest, f"{header}\n--- stdout ---\n{stdout}{stdout_separator}--- stderr ---\n{stderr}{stderr_separator}")


def record_inspection(project_root, action, report):
    latest = resolve_project_path(project_root, ".graft/logs/last_run.log")
    latest.parent.mkdir(parents=True, exist_ok=True)
    summary = {**action, "ok": report["ok"]}
    if not report["ok"]:
        summary["error"] = report["error"]
    with latest.open("a", encoding="utf-8", newline="") as output:
        output.write("INSPECT " + json.dumps(summary, ensure_ascii=False) + "\n")
