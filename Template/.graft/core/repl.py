"""Main REPL dispatch and background task ownership."""

import shutil
import subprocess

from core.bug_logger import DEBUG_REQUEST
from core.config import get_setting
from core.inspector import inspect_project
from core.runner import run_command
from core.shell import UserQuit
from core.side_chat import answer_btw
from core.work import ConsoleBroker, Job


class Repl:
    def __init__(self, commands, run_task):
        self.commands = commands
        self.run_task = run_task
        self.main = self.side = self.direct = None

    def dispatch(self, line):
        commands = self.commands
        if commands.broker.answer(line):
            return
        if not line.strip():
            return
        if not line.startswith("/"):
            self._start_task(line)
            return
        verb, *args = line.split(maxsplit=1)
        verb = verb[1:].lower()
        text = args[0] if args else ""
        if verb in {"btw", "run", "steer"} and not text:
            print(f"Usage: /{verb} <{'command' if verb == 'run' else 'text'}>")
        elif verb == "btw":
            if self.side and self.side.running:
                print("GRAFT-BTW is already running.")
            else:
                self.side = Job("BTW", lambda control: answer_btw(commands, text, control), commands.log, notify=commands.notify)
        elif verb == "run":
            if self.direct and self.direct.running:
                print("A direct RUN command is already running.")
            else:
                self.direct = Job("RUN", lambda control: self._direct_run(text, control), commands.log, notify=commands.notify)
        elif verb in {"steer", "pause", "resume", "cancel"}:
            self._control(verb, text)
        elif verb == "tree" and not text:
            self._inspect({"type": "TREE", "path": ".", "depth": 2})
        elif verb == "read" and text:
            self._inspect({"type": "READ", "path": text.strip('"')})
        elif verb == "diff" and not text:
            self._diff()
        elif verb in {"debug", "fix-bug"} and not text:
            commands.bugs.ensure_file()
            self._start_task(DEBUG_REQUEST)
        elif verb in {"tree", "read", "diff", "debug", "fix-bug"}:
            print(f"Usage: /{verb}" + (" <file>" if verb == "read" else ""))
        else:
            commands.dispatch(line)

    def _start_task(self, request):
        if self.main and self.main.running:
            print("A task is already running. Use /steer to add instructions.")
            return
        commands = self.commands
        self.main = Job("Task", lambda control: self.run_task(request, control), commands.log, notify=commands.notify)

    def _control(self, verb, text):
        if not self.main or not self.main.running:
            print("No task is running.")
            return
        control = self.main.control
        if verb == "steer":
            control.steer(text)
            print("Instruction queued for the next turn.")
        elif verb == "cancel":
            control.cancel()
            print("Cancellation requested.")
        else:
            control.pause(verb == "pause")
            print("Pause requested." if verb == "pause" else "Task resumed.")

    def _direct_run(self, command, control):
        self.commands.log.write(f"[DIRECT RUN] {command!r}")
        result = run_command(self.commands.project_dir, command, control=control,
                             emit=lambda name, text: self.commands.log.dump(f"[DIRECT RUN {name}] {text}"))
        self.commands.log.write(f"[DIRECT RUN] exit {result['exit_code']}")
        self.commands.bugs.command("RUN", command, result)
        for key in ("stdout", "stderr"):
            if result[key]:
                self.commands.notify(result[key])
        return result["exit_code"]

    def _inspect(self, action):
        result = inspect_project(self.commands.project_dir, action)
        print(result.get("content", result.get("error", "")))

    def _diff(self):
        git = shutil.which("git")
        if not git:
            print("Git is unavailable.")
            return
        for args in (["status", "-s"], ["diff", "--stat"]):
            result = subprocess.run([git, *args], cwd=self.commands.project_dir, capture_output=True,
                                    encoding="utf-8", errors="replace", timeout=10)
            for text in (result.stdout, result.stderr):
                if text:
                    print(text, end="" if text.endswith("\n") else "\n")

    def close(self):
        jobs = [job for job in (self.main, self.side, self.direct) if job and job.running]
        for job in jobs:
            job.control.cancel()
        for job in jobs:
            job.thread.join()


def run_repl(commands, run_task, *, no_log_window=False):
    commands.broker = ConsoleBroker(commands.terminal)
    repl = Repl(commands, run_task)
    try:
        commands.banner()
        if not no_log_window and get_setting("open_log_window"):
            try:
                commands.log.open()
            except OSError as error:
                print(f"Could not open GRAFT Live Log: {error}")
        commands.prepare_browser()
        while True:
            try:
                repl.dispatch(commands.terminal.read_line())
            except (EOFError, UserQuit):
                return 0
            except KeyboardInterrupt:
                if repl.main and repl.main.running:
                    repl.main.control.cancel()
                print()
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                print(f"graft: error: {error}")
    finally:
        repl.close()
        try:
            commands.log.close()
        finally:
            commands.terminal.close()
