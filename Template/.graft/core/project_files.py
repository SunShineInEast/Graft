"""Resolve project paths and handle UTF-8 text files."""

import re
import time
from pathlib import Path, PureWindowsPath


SCAN_EXCLUDED_DIRS = frozenset({
    "node_modules", "dist", "build", ".next", "target", ".pytest_cache", ".mypy_cache",
})


_INVALID_COMPONENT = re.compile(r'[<>:"|?*\x00-\x1f]')
_DEVICE = re.compile(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]", re.IGNORECASE)


def resolve_project_path(project_root, relative_path, *, allow_root=False):
    path = PureWindowsPath(relative_path)
    if path.anchor or (not path.parts and not allow_root) or ".." in path.parts:
        raise ValueError("Expected a relative project path without '..'")
    for part in path.parts:
        device_name = part.split(".", 1)[0].rstrip(" ")
        if part.endswith((".", " ")) or _INVALID_COMPONENT.search(part) or _DEVICE.fullmatch(device_name):
            raise ValueError(f"Invalid Windows path component: {part!r}")

    root = Path(project_root).resolve()
    target = root.joinpath(*path.parts).resolve()
    if (target == root and not allow_root) or not target.is_relative_to(root):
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
