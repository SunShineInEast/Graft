"""Cooperative background jobs and requests handled by the main prompt."""

from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import PureWindowsPath
from threading import Condition, Event, Lock, Thread
from time import monotonic

from core.approval import APPROVAL_COMMANDS, APPROVAL_HINT
from core.repo_map import build_repo_map
from core.state import next_plan_item
from core.terminal import Terminal


def _brief(text, limit=240):
    return " ".join(str(text).split())[:limit]


@dataclass
class ChatHistory:
    """Keep only the metadata needed for the next prompt and the next chat."""

    fresh: bool = True
    changed: dict = field(default_factory=dict)
    last_run: str = ""
    last_error: str = ""
    reads: set = field(default_factory=set)
    consecutive_read_turns: int = 0
    repeated: bool = False

    def record(self, reports):
        kinds = {r["type"] for r in reports} - {"SAY"}
        if kinds and kinds <= {"TREE", "READ", "SLICE"}:
            self.consecutive_read_turns += 1
        else:
            self.consecutive_read_turns = 0
        self.repeated = False
        for report in reports:
            kind = report["type"]
            path = report.get("path", "")
            if kind == "RUN":
                outcome = report.get("exit_code", "skipped")
                self.last_run = f"exit {outcome}: {_brief(report['command'], 120)}"
                output = report.get("stderr") or report.get("stdout")
                if output:
                    self.last_run += " | " + _brief(output[-240:])
            if not report["ok"]:
                if kind != "DONE":
                    detail = (report.get("error") or report.get("stderr") or report.get("stdout")
                              or f"exit {report.get('exit_code', 'unknown')}")
                    self.last_error = _brief(f"{kind} {path}: {detail}")
                continue
            if kind in {"WRITE", "PATCH"}:
                self.changed.pop(path, None)
                self.changed[path] = kind
            if kind in {"READ", "SLICE"}:
                key = (PureWindowsPath(path), report.get("start"), report.get("end"))
                self.repeated |= key in self.reads
                self.reads.add(key)

    def reminder(self):
        if self.consecutive_read_turns >= 3 or self.repeated:
            return "[READ_WATCHDOG] Avoid repeated reads. Proceed to PATCH/WRITE or RUN a focused test."
        return ""

    def handoff(self, project_root):
        rows = ["## [SHIFT_HANDOFF]"]
        # Reserve six lines for overflow, RUN, error, PLAN, SLICE and the read reminder.
        for index, path in enumerate(reversed(self.changed)):
            entry = f"{self.changed[path]} OK: {_brief(path)}"
            if len(rows) > 1 and len(rows[-1]) + len(entry) < 180:
                rows[-1] += ", " + entry
            elif len(rows) < 19:
                rows.append("- " + entry)
            else:
                rows.append(f"- {len(self.changed) - index} earlier changes omitted.")
                break
        if self.last_run:
            rows.append("- Last RUN: " + self.last_run)
        if self.last_error:
            rows.append("- Last error: " + self.last_error)
        rows.append("- Next [PLAN]: " + _brief(next_plan_item(project_root)))
        rows.append("Do not reread the project. Only use SLICE on [REPO_MAP] ranges needed for an edit.")
        if self.reminder():
            rows.append(self.reminder())
        return "\n".join(rows)

    def prompt_context(self, project_root, turn, handoff):
        parts = [handoff, self.reminder()]
        if turn == 1 or self.fresh:
            parts.append(build_repo_map(project_root))
        return "\n\n".join(part for part in parts if part)


@dataclass
class TurnCounters:
    """One foreground task and independent provider conversations per shell."""

    task_turn: int = 0
    chat_turns: dict = field(default_factory=dict)
    histories: dict = field(default_factory=lambda: defaultdict(ChatHistory))
    rotated_this_turn: bool = False

    def begin_turn(self, turn):
        self.task_turn = turn
        self.rotated_this_turn = False

    def count(self, provider):
        return self.chat_turns.get(provider, 0)

    def history(self, provider):
        return self.histories[provider]

    def sent(self, provider):
        self.chat_turns[provider] = self.count(provider) + 1

    def reset_chat(self, provider):
        self.chat_turns[provider] = 0
        self.histories[provider] = ChatHistory()


class TaskCancelled(Exception):
    """A user cancelled a background operation."""


@contextmanager
def held(lock, control):
    while not lock.acquire(timeout=0.1):
        if control is not None:
            control.check_cancelled()
    try:
        if control is not None:
            control.check_cancelled()
        yield
    finally:
        lock.release()


class TaskControl:
    def __init__(self):
        self.cancelled = Event()
        self.condition = Condition()
        self.paused = False
        self._pause_started = None
        self._paused_time = 0.0
        self.steering = []

    def check_cancelled(self):
        if self.cancelled.is_set():
            raise TaskCancelled

    def checkpoint(self):
        with self.condition:
            self.condition.wait_for(lambda: not self.paused or self.cancelled.is_set())
            self.check_cancelled()

    def pause(self, enabled=True):
        with self.condition:
            if enabled and not self.paused:
                self._pause_started = monotonic()
            elif not enabled and self.paused:
                self._paused_time += monotonic() - self._pause_started
                self._pause_started = None
            self.paused = enabled
            self.condition.notify_all()

    def clock(self):
        with self.condition:
            now = monotonic() if self._pause_started is None else self._pause_started
            return now - self._paused_time

    def cancel(self):
        with self.condition:
            self.cancelled.set()
            self.condition.notify_all()

    def steer(self, message):
        with self.condition:
            self.steering.append(message)

    def next_guidance(self):
        with self.condition:
            result = "\n".join(self.steering)
            self.steering.clear()
            return result


@dataclass(frozen=True)
class PendingAsk:
    question: str
    request: str
    turn: int


@dataclass(eq=False)
class ConsoleRequest:
    kind: str
    control: TaskControl
    context: PendingAsk = None
    done: Event = field(default_factory=Event)
    answer: str = ""


class ConsoleBroker:
    def __init__(self, terminal=None):
        self.terminal = terminal if terminal is not None else Terminal()
        self._lock = Lock()
        self._pending = deque()
        self.clipboard = Lock()

    @property
    def pending_ask(self):
        with self._lock:
            return next((item.context for item in self._pending
                         if item.kind == "ask" and not item.control.cancelled.is_set()), None)

    def ask(self, kind, message, control, *, context=None):
        control.check_cancelled()
        item = ConsoleRequest(kind, control, context)
        try:
            with self._lock:
                self._pending.append(item)
            self.terminal.notify(message)
            while not item.done.wait(0.1):
                control.check_cancelled()
            control.check_cancelled()
            return item.answer
        finally:
            with self._lock:
                if item in self._pending:
                    self._pending.remove(item)

    def answer(self, line):
        choice = line.strip().lower()
        with self._lock:
            pending = [entry for entry in self._pending if not entry.control.cancelled.is_set()]
            approval = next((entry for entry in pending if entry.kind == "approval"), None)
            if line.startswith("/"):
                if approval is not None and choice in APPROVAL_COMMANDS:
                    item = approval
                elif choice.split(maxsplit=1)[0] == "/reply":
                    item = next((entry for entry in pending if entry.kind == "ask"), None)
                    if item is not None:
                        line = line[len("/reply"):].strip()
                    elif choice == "/reply":
                        item = next((entry for entry in pending if entry.kind == "clipboard"), None)
                    else:
                        return False
                else:
                    return False
            elif approval is not None:
                self.terminal.notify(APPROVAL_HINT)
                return True
            else:
                item = next((entry for entry in pending if entry.kind == "ask"), None)
                if item is None and not choice:
                    item = next((entry for entry in pending if entry.kind == "clipboard"), None)
            if item is None:
                return False
            if item.kind == "ask" and not line.strip():
                self.terminal.notify("Enter a response to the question, or /cancel.")
                return True
            self._pending.remove(item)
            item.answer = line if item.kind == "ask" else choice
            item.done.set()
            return True


class Job:
    def __init__(self, label, operation, log, *, notify=print):
        self.control = TaskControl()

        def work():
            try:
                result = operation(self.control)
                message = f"{label} finished" + (f" (exit {result})" if isinstance(result, int) else "")
            except (TaskCancelled, KeyboardInterrupt):
                message = f"{label} cancelled"
            except Exception as error:
                message = f"{label} failed: {error}"
            log.write(message)
            notify(message)

        self.thread = Thread(target=work, name=f"graft-{label.lower()}")
        self.thread.start()

    @property
    def running(self):
        return self.thread.is_alive()
