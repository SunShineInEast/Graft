"""Cooperative background jobs and requests handled by the main prompt."""

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Condition, Event, Lock, Thread
from time import monotonic

from core.approval import APPROVAL_COMMANDS, APPROVAL_HINT
from core.terminal import Terminal


@dataclass
class TurnCounters:
    """One foreground task and independent provider conversations per shell."""

    task_turn: int = 0
    chat_turns: dict = field(default_factory=dict)
    rotated_this_turn: bool = False

    def begin_turn(self, turn):
        self.task_turn = turn
        self.rotated_this_turn = False

    def count(self, provider):
        return self.chat_turns.get(provider, 0)

    def sent(self, provider):
        self.chat_turns[provider] = self.count(provider) + 1

    def reset_chat(self, provider):
        self.chat_turns[provider] = 0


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
