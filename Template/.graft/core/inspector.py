"""Inspect project files without traversing paths outside the project."""

import re
from collections import deque
from itertools import islice
from pathlib import Path

from core.project_files import resolve_project_path


INSPECTIONS = {"TREE", "READ", "SLICE", "TAIL", "FIND"}
_LINE_LIMIT = 200
_FIND_LIMIT = 50
_IGNORED = {".graft", ".git", "__pycache__"}


def project_entries(directory, depth=None):
    """Yield (path, relative depth, is_directory) in display order."""
    if depth == 0:
        return
    for entry in sorted(directory.iterdir(), key=lambda path: (path.name.casefold(), path.name)):
        if entry.name.casefold() in _IGNORED or entry.is_symlink() or entry.resolve() != entry:
            continue
        if entry.is_dir():
            yield entry, 1, True
            for child, level, is_dir in project_entries(entry, None if depth is None else depth - 1):
                yield child, level + 1, is_dir
        elif entry.is_file():
            yield entry, 1, False


def _text_lines(path):
    with path.open(encoding="utf-8") as source:
        for number, line in enumerate(source, 1):
            if "\x00" in line:
                raise ValueError("Expected a UTF-8 text file")
            yield number, line.removesuffix("\n")


def _numbered(lines):
    return "\n".join(f"{number:>4} | {line}" for number, line in lines)


def _read(action, target):
    if not target.is_file():
        raise ValueError("Expected an existing regular file")
    lines = _text_lines(target)
    try:
        if action["type"] == "READ":
            rows = list(islice(lines, _LINE_LIMIT + 1))
            if len(rows) > _LINE_LIMIT:
                raise ValueError("File exceeds 200 lines. Use SLICE or TAIL.")
        elif action["type"] == "SLICE":
            start, end = action["start"], action["end"]
            if not 1 <= start <= end or end - start + 1 > _LINE_LIMIT:
                raise ValueError("SLICE requires a 1-based inclusive range of at most 200 lines")
            rows = list(islice(lines, start - 1, end))
            if not rows:
                raise ValueError("SLICE starts after the end of the file")
        else:
            count = action["count"]
            if not 1 <= count <= _LINE_LIMIT:
                raise ValueError("TAIL requires a count between 1 and 200")
            rows = list(deque(lines, maxlen=count))
    finally:
        lines.close()
    return {"content": _numbered(rows), "line_count": len(rows)}


def _find_in_file(path, pattern):
    previous = deque(maxlen=2)
    nearby = deque(maxlen=3)
    for line in _text_lines(path):
        nearby.append(line)
        if len(nearby) == 3:
            number, text = nearby[0]
            if pattern.search(text):
                yield number, _numbered([*previous, *nearby])
            previous.append(nearby.popleft())
    while nearby:
        number, text = nearby[0]
        if pattern.search(text):
            yield number, _numbered([*previous, *nearby])
        previous.append(nearby.popleft())


def _find(root, target, expression):
    pattern = re.compile(expression)
    if target.is_dir():
        paths = (path for path, _, is_dir in project_entries(target) if not is_dir)
    elif target.is_file():
        paths = (target,)
    else:
        raise ValueError("Expected an existing file or directory")
    matches = []
    for path in paths:
        try:
            for number, context in _find_in_file(path, pattern):
                if len(matches) == _FIND_LIMIT:
                    return {"matches": matches, "truncated": True}
                matches.append({"path": path.relative_to(root).as_posix(), "line": number, "context": context})
        except (UnicodeError, OSError, ValueError):
            if target.is_file():
                raise
    return {"matches": matches, "truncated": False}


def inspect_project(project_root, action):
    kind = action["type"]
    report = action.copy()
    try:
        root = Path(project_root).resolve()
        target = resolve_project_path(root, action["path"], allow_root=kind in {"FIND", "TREE"})
        if kind == "FIND":
            result = _find(root, target, action["pattern"])
        elif kind == "TREE":
            if not target.is_dir() or action["depth"] < 0:
                raise ValueError("TREE requires a directory and a non-negative depth")
            visible = not any(part.casefold() in _IGNORED for part in target.relative_to(root).parts)
            entries = [
                f"{'  ' * (level - 1)}{path.name}{'/' if is_dir else ''}"
                for path, level, is_dir in project_entries(target, action["depth"] if visible else 0)
            ]
            result = {"content": "\n".join(entries), "entry_count": len(entries)}
        else:
            result = _read(action, target)
    except (OSError, ValueError, RuntimeError, re.error) as error:
        return {**report, "ok": False, "error": str(error)}
    return {**report, **result, "ok": True}
