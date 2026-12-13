"""Apply project-local file actions and report their results."""

import re
from pathlib import Path, PureWindowsPath

from core.project_files import resolve_project_path, write_text_atomic


def _replace_hunk(contents, search, replacement):
    if not search:
        raise ValueError("SEARCH must not be empty")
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


def _patch(target, hunks):
    with target.open(encoding="utf-8", newline="") as source:
        contents = source.read()
    for number, hunk in enumerate(hunks, 1):
        try:
            contents = _replace_hunk(contents, hunk["search"], hunk["replacement"])
        except ValueError as error:
            raise ValueError(f"PATCH hunk {number}: {error}") from error
    return contents


def apply_file_action(project_dir, action):
    kind = action["type"]
    relative_path = action["path"]
    report = {"type": kind, "path": relative_path}
    try:
        target = resolve_project_path(project_dir, relative_path)
        graft_dir = (Path(project_dir) / ".graft").resolve()
        if PureWindowsPath(relative_path).parts[0].casefold() == ".graft" or target.is_relative_to(graft_dir):
            raise ValueError("Writes to .graft/ are not allowed")
        if kind == "WRITE":
            contents = action["content"]
        elif kind == "PATCH":
            contents = _patch(target, action.get("hunks", [action]))
        else:
            raise ValueError(f"Unsupported file action: {kind}")
        write_text_atomic(target, contents)
    except (OSError, ValueError, RuntimeError) as error:
        return {**report, "ok": False, "error": str(error)}
    return {**report, "ok": True}
