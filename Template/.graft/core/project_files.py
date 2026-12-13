"""Resolve project paths and handle UTF-8 text files."""

import re
import time
from pathlib import Path, PureWindowsPath


_INVALID_COMPONENT = re.compile(r'[<>:"|?*\x00-\x1f]')
_DEVICE = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]", re.IGNORECASE)
_READ_LINES = 300
_READ_CHARS = 48_000


def resolve_project_path(project_root, relative_path):
    path = PureWindowsPath(relative_path)
    if path.anchor or not path.parts or ".." in path.parts:
        raise ValueError("Expected a relative project path without '..'")
    for part in path.parts:
        device_name = part.split(".", 1)[0].rstrip(" ")
        if part.endswith((".", " ")) or _INVALID_COMPONENT.search(part) or _DEVICE.fullmatch(device_name):
            raise ValueError(f"Invalid Windows path component: {part!r}")

    root = Path(project_root).resolve()
    target = root.joinpath(*path.parts).resolve()
    if target == root or not target.is_relative_to(root):
        raise ValueError("Path is outside the project directory")
    return target


def write_text_atomic(target, contents):
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".graft-write-{time.time_ns()}.tmp")
    output = temporary.open("x", encoding="utf-8", newline="")
    try:
        with output:
            output.write(contents)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def read_project_file(project_root, relative_path):
    report = {"type": "READ", "path": relative_path}
    try:
        target = resolve_project_path(project_root, relative_path)
        if not target.is_file():
            raise ValueError("Expected an existing regular file")
        rows = []
        budget = _READ_CHARS
        truncated = False
        with target.open(encoding="utf-8") as source:
            for number in range(1, _READ_LINES + 1):
                line = source.readline(budget + 1)
                if not line:
                    break
                if "\x00" in line:
                    raise ValueError("READ expects a UTF-8 text file")
                text = line[:budget].removesuffix("\n")
                rows.append(f"{number:>4} | {text}")
                if len(line) > budget:
                    truncated = True
                    break
                budget -= len(line)
                if budget == 0:
                    truncated = bool(source.read(1))
                    break
            else:
                truncated = bool(source.read(1))
    except (OSError, ValueError, RuntimeError) as error:
        return {**report, "ok": False, "error": str(error)}
    return {**report, "ok": True, "content": "\n".join(rows), "line_count": len(rows), "truncated": truncated}
