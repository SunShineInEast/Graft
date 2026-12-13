"""Apply project-local file actions and report their results."""

import re
import time
from pathlib import Path, PureWindowsPath


_INVALID_COMPONENT = re.compile(r'[<>:"|?*\x00-\x1f]')
_DEVICE = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]", re.IGNORECASE)


def _target_path(project_dir, relative_path):
    path = PureWindowsPath(relative_path)
    if path.anchor or not path.parts or ".." in path.parts:
        raise ValueError("Expected a relative project path without '..'")
    for part in path.parts:
        device_name = part.split(".", 1)[0].rstrip(" ")
        if part.endswith((".", " ")) or _INVALID_COMPONENT.search(part) or _DEVICE.fullmatch(device_name):
            raise ValueError(f"Invalid Windows path component: {part!r}")

    root = Path(project_dir).resolve()
    target = root.joinpath(*path.parts).resolve()
    if target == root or not target.is_relative_to(root):
        raise ValueError("Path is outside the project directory")
    if path.parts[0].casefold() == ".graft" or target.is_relative_to((root / ".graft").resolve()):
        raise ValueError("Writes to .graft/ are not allowed")
    return target


def _patch(target, search, replacement):
    if not search:
        raise ValueError("SEARCH must not be empty")
    with target.open(encoding="utf-8", newline="") as source:
        contents = source.read()
    pattern = r"\r?\n".join(re.escape(line) for line in search.split("\n"))
    matches = re.finditer(f"(?=({pattern}))", contents)
    match = next(matches, None)
    if match is None:
        raise ValueError("SEARCH block was not found")
    if next(matches, None) is not None:
        raise ValueError("SEARCH block matches more than once")

    start, end = match.span(1)
    line_break = re.search(r"\r?\n", match[1]) or re.search(r"\r?\n", contents)
    if line_break and line_break[0] == "\r\n":
        replacement = replacement.replace("\n", "\r\n")
    return contents[:start] + replacement + contents[end:]


def _write(target, contents):
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".graft-write-{time.time_ns()}.tmp")
    output = temporary.open("x", encoding="utf-8", newline="")
    try:
        with output:
            output.write(contents)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def apply_file_action(project_dir, action):
    kind = action["type"]
    relative_path = action["path"]
    report = {"type": kind, "path": relative_path}
    try:
        target = _target_path(project_dir, relative_path)
        if kind == "WRITE":
            contents = action["content"]
        elif kind == "PATCH":
            contents = _patch(target, action["search"], action["replacement"])
        else:
            raise ValueError(f"Unsupported file action: {kind}")
        _write(target, contents)
    except (OSError, ValueError, RuntimeError) as error:
        return {**report, "ok": False, "error": str(error)}
    return {**report, "ok": True}
