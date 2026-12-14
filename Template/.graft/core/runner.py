"""Execute a shell command in the project directory."""

import os
import subprocess
import time
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

from core.windows_job import WindowsJob


_TIMEOUT = 30


def _command_env():
    """Exclude the project directory from implicit cmd.exe command lookup."""
    if os.name == "nt":
        return {**os.environ, "NoDefaultCurrentDirectoryInExePath": "1"}
    return None


def _run_monitored(command, project_dir, stdout, stderr, control, drain=None):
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
                if drain is not None:
                    drain()
                if control is not None:
                    control.check_cancelled()
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(command, _TIMEOUT)
                if control is None:
                    time.sleep(0.1)
                else:
                    control.cancelled.wait(0.1)
            if control is not None:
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


def _stream_command(project_dir, command, control, emit):
    with TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        stdout, stderr = (Path(directory) / name for name in ("stdout", "stderr"))
        with stdout.open("w", encoding="utf-8") as out, stderr.open("w", encoding="utf-8") as err, \
             stdout.open(encoding="utf-8", errors="replace") as out_read, \
             stderr.open(encoding="utf-8", errors="replace") as err_read:
            def drain(limit=16_384):
                for name, source in (("stdout", out_read), ("stderr", err_read)):
                    text = source.read(limit)
                    if text:
                        emit(name, text)

            timed_out = False
            try:
                exit_code = _run_monitored(command, project_dir, out, err, control, drain)
            except subprocess.TimeoutExpired:
                exit_code, timed_out = 124, True
            finally:
                drain(-1)
        result = {"exit_code": exit_code, "stdout": stdout.read_text(encoding="utf-8", errors="replace"),
                  "stderr": stderr.read_text(encoding="utf-8", errors="replace")}
        if timed_out:
            if result["stderr"] and not result["stderr"].endswith("\n"):
                result["stderr"] += "\n"
            result["stderr"] += f"Command timed out after {_TIMEOUT} seconds.\n"
            emit("stderr", f"Command timed out after {_TIMEOUT} seconds.\n")
        return result


def run_command(project_dir, command, *, control=None, emit=None):
    try:
        if emit is not None:
            return _stream_command(project_dir, command, control, emit)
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
