"""Build a bounded Python symbol index without importing project code."""

import ast
from pathlib import Path

from core.inspector import project_entries


_MAX_LINES = 80


def _symbols(body, owner=""):
    for node in body:
        if isinstance(node, ast.ClassDef):
            kind = "class"
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            kind = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
        else:
            continue
        name = owner + node.name
        yield f"{kind} {name} L{node.lineno}-L{node.end_lineno}"
        if isinstance(node, ast.ClassDef):
            yield from _symbols(node.body, name + ".")


def _file_rows(path, relative):
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        yield f"{relative} (unreadable)"
        return
    count = source.count("\n") + int(bool(source) and not source.endswith("\n"))
    yield f"{relative} ({count} lines)"
    try:
        module = ast.parse(source.removeprefix("\ufeff"), filename=relative)
    except (SyntaxError, ValueError, RecursionError):
        yield "  (AST unavailable)"
        return
    doc = ast.get_docstring(module) or ""
    for line in doc.strip().splitlines()[:2]:
        if line.strip():
            yield "  " + line.strip()[:160]
    row = ""
    for symbol in _symbols(module.body):
        if row and len(row) + len(symbol) > 150:
            yield "  " + row
            row = ""
        row = f"{row}, {symbol}" if row else symbol
    if row:
        yield "  " + row


def build_repo_map(project_root):
    root = Path(project_root).resolve()
    files = []
    for path, _, is_dir in project_entries(root, skip_envs=True):
        if not is_dir and path.suffix.casefold() == ".py":
            try:
                files.append((-path.stat().st_mtime_ns, path.relative_to(root).as_posix(), path))
            except OSError:
                continue
    rows = ["## [REPO_MAP]"]
    for _, relative, path in sorted(files):
        for row in _file_rows(path, relative):
            if len(rows) == _MAX_LINES:
                rows[-1] += " …"
                return "\n".join(rows)
            rows.append(row)
    if not files:
        rows.append("(No Python files)")
    return "\n".join(rows)
