"""Approve AI-generated commands once, always, or not at all."""

from core.config import change_allowlist, load_settings


APPROVAL_COMMANDS = {
    "/accept": "accept", "/y": "accept",
    "/deny": "deny", "/d": "deny", "/n": "deny",
    "/always": "always", "/a": "always",
}
APPROVAL_HINT = "Pending RUN approval: type /accept (/y), /deny (/n), or /always (/a)."


def approve_run(command, assume_yes, log, *, broker=None, control=None):
    if assume_yes or command in load_settings()["allowed_commands"]:
        log("[RUN] AUTO-APPROVED")
        return True

    message = f"AI requested RUN: {command!r}\n{APPROVAL_HINT}"
    if broker is not None:
        reply = broker.ask("approval", message, control)
    else:
        print(message)
        while True:
            try:
                reply = input("RUN approval > ")
            except EOFError:
                reply = "/deny"
            if reply.startswith("/") and reply.strip().lower() in APPROVAL_COMMANDS:
                reply = reply.strip().lower()
                break
            print(APPROVAL_HINT)
    decision = APPROVAL_COMMANDS[reply]
    if decision == "always":
        def add(commands):
            if command not in commands:
                commands.append(command)

        change_allowlist(add)
        log("[RUN] ALWAYS-APPROVED")
        return True
    accepted = decision == "accept"
    log(f"[RUN] {'APPROVED-ONCE' if accepted else 'DENIED'}")
    return accepted
