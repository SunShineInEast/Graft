"""Approve AI-generated commands once, always, or not at all."""

from core.config import change_allowlist, load_settings


def approve_run(command, assume_yes, log, *, broker=None, control=None):
    command = command.strip()
    if assume_yes or command in load_settings()["allowed_commands"]:
        log(f"[AUTO-APPROVED] {command!r}")
        return True

    message = f"AI requested RUN: {command!r}\nDeny (n/d), accept once (y), or always allow this exact command (a)?"
    if broker is not None:
        reply = broker.ask("approval", message, control)
    else:
        print(message)
        while True:
            try:
                reply = input("[n/y/a] ").strip().lower()
            except EOFError:
                reply = "n"
            if reply in {"", "n", "d", "deny", "y", "accept", "a", "always"}:
                break
            print("Reply n/d to deny, y to accept once, or a to always allow.")
    if reply in {"a", "always"}:
        def add(commands):
            if command not in commands:
                commands.append(command)

        change_allowlist(add)
        log(f"[ALWAYS-APPROVED] {command!r}")
        return True
    accepted = reply in {"y", "accept"}
    log(f"[{'APPROVED-ONCE' if accepted else 'DENIED'}] {command!r}")
    return accepted
