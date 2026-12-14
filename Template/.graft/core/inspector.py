"""Inspect project files without traversing paths outside the project."""

import re
from collections import deque
from itertools import islice

from core.project_files import SCAN_EXCLUDED_DIRS
from core.security import FileScope


INSPECTIONS = {"TREE", "READ", "SLICE", "TAIL", "FIND"}
_LINE_LIMIT = 200
_FIND_LIMIT = 50
_SOURCE_SUFFIXES = frozenset(
    ".py .pyw .pyi .js .jsx .ts .tsx .mjs .cjs .html .css .scss .vue .svelte .sql .sh .ps1 .bat "
    ".c .h .cc .cpp .hpp .cs .java .kt .go .rs .rb .php .swift .lua .dart .scala .r".split()
)


def project_entries(directory, depth=None, *, scope=None, skip_envs=False):
    """Yield (path, relative depth, is_directory) in display order."""
    if depth == 0:
        return
    if scope is None:
        scope = FileScope(directory)
    for entry in sorted(directory.iterdir(), key=lambda path: (path.name.casefold(), path.name)):
        if not scope.visible(entry):
            continue
        if entry.is_dir():
            name = entry.name.casefold()
            if name in SCAN_EXCLUDED_DIRS or (skip_envs and name in {"venv", ".venv"}):
                continue
            yield entry, 1, True
            for child, level, is_dir in project_entries(entry, None if depth is None else depth - 1,
                                                       scope=scope, skip_envs=skip_envs):
                yield child, level + 1, is_dir
        elif entry.is_file():
            yield entry, 1, False


def text_line_count(path):
    with path.open(encoding="utf-8") as source:
        count = 0
        last = ""
        while chunk := source.read(65_536):
            if "\x00" in chunk:
                raise ValueError("Binary file")
            count += chunk.count("\n")
            last = chunk[-1]
        return count + int(bool(last) and last != "\n")


def _tree_label(path, is_dir):
    if is_dir:
        return path.name + "/"
    if path.suffix.casefold() in _SOURCE_SUFFIXES:
        try:
            count = text_line_count(path)
        except (OSError, ValueError):
            return path.name
        hint = " - use SLICE" if count > _LINE_LIMIT else ""
        return f"{path.name} ({count} lines{hint})"
    return path.name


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
                count = len(rows) + sum(1 for _ in lines)
                raise ValueError(f"File exceeds {_LINE_LIMIT} lines ({count} lines). "
                                 f"Use SLICE: {action['path']}:1-{_LINE_LIMIT}")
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


def _find(scope, target, expression):
    pattern = re.compile(expression)
    if target.is_dir():
        paths = (path for path, _, is_dir in project_entries(target, scope=scope) if not is_dir)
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
                matches.append({"path": path.relative_to(scope.root).as_posix(), "line": number, "context": context})
        except (UnicodeError, OSError, ValueError):
            if target.is_file():
                raise
    return {"matches": matches, "truncated": False}


def inspect_project(project_root, action):
    kind = action["type"]
    report = action.copy()
    try:
        scope = FileScope(project_root)
        target = scope.resolve(action["path"], kind)
        if kind == "FIND":
            result = _find(scope, target, action["pattern"])
        elif kind == "TREE":
            if not target.is_dir() or action["depth"] <= 0:
                raise ValueError("TREE requires a directory and a positive depth")
            entries = [
                f"{'  ' * (level - 1)}{_tree_label(path, is_dir)}"
                for path, level, is_dir in project_entries(target, action["depth"], scope=scope, skip_envs=True)
            ]
            result = {"content": "\n".join(entries), "entry_count": len(entries)}
        else:
            result = _read(action, target)
    except (OSError, ValueError, RuntimeError, re.error) as error:
        return {**report, "ok": False, "error": str(error)}
    return {**report, **result, "ok": True}
