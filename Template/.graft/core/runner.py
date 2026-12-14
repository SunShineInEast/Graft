"""Execute a shell command in the project directory."""

import os
import subprocess
import time
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryFile

from core.windows_job import WindowsJob


_TIMEOUT = 30


def _command_env():
    """Exclude the project directory from implicit cmd.exe command lookup."""
    if os.name == "nt":
        return {**os.environ, "NoDefaultCurrentDirectoryInExePath": "1"}
    return None


def _run_monitored(command, project_dir, stdout, stderr, control):
    deadline = time.monotonic() + _TIMEOUT
    job_context = WindowsJob() if os.name == "nt" else nullcontext()
    with job_context as job, subprocess.Popen(
        command, cwd=Path(project_dir), shell=True, env=_command_env(),
        stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
        creationflags=job.creation_flags if job is not None else 0,
    ) as child:
        completed = False
        try:
            if job is not None:
                job.start(child)
            while child.poll() is None:
                control.check_cancelled()
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(command, _TIMEOUT)
                control.cancelled.wait(0.1)
            control.check_cancelled()
            completed = True
            return child.returncode
        finally:
            stopped = not completed and job is not None and job.terminate()
            if not stopped and child.poll() is None:
                try:
                    if os.name == "nt":
                        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
                        subprocess.run([str(taskkill), "/PID", str(child.pid), "/T", "/F"], timeout=2,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                finally:
                    if child.poll() is None:
                        child.kill()


def run_command(project_dir, command, *, control=None):
    try:
        # File handles let run() return at the deadline even if descendants keep writing.
        with (
            TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as stdout_file,
            TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as stderr_file,
        ):
            timeout_message = ""
            try:
                if control is None:
                    result = subprocess.run(
                        command, cwd=Path(project_dir), shell=True, env=_command_env(), stdin=subprocess.DEVNULL,
                        stdout=stdout_file, stderr=stderr_file, timeout=_TIMEOUT,
                        encoding="utf-8", errors="replace",
                    )
                    exit_code = result.returncode
                else:
                    exit_code = _run_monitored(command, project_dir, stdout_file, stderr_file, control)
            except subprocess.TimeoutExpired:
                exit_code = 124
                timeout_message = f"Command timed out after {_TIMEOUT} seconds.\n"

            stdout_file.seek(0)
            stderr_file.seek(0)
            stdout = stdout_file.read()
            stderr = stderr_file.read()
    except (OSError, ValueError) as error:
        return {"exit_code": 1, "stdout": "", "stderr": str(error)}
    if timeout_message:
        if stderr and not stderr.endswith("\n"):
            stderr += "\n"
        stderr += timeout_message
    return {"exit_code": exit_code, "stdout": stdout, "stderr": stderr}
