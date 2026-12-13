"""Execute a shell command in the project directory."""

import subprocess
from pathlib import Path
from tempfile import TemporaryFile


_TIMEOUT = 30


def run_command(project_dir, command):
    try:
        # File handles let run() return at the deadline even if descendants keep writing.
        with (
            TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as stdout_file,
            TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as stderr_file,
        ):
            timeout_message = ""
            try:
                result = subprocess.run(
                    command,
                    cwd=Path(project_dir),
                    shell=True,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout_file,
                    stderr=stderr_file,
                    timeout=_TIMEOUT,
                    encoding="utf-8",
                    errors="replace",
                )
                exit_code = result.returncode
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
