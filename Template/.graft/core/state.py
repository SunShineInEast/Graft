"""Maintain the dynamic project sections of GRAFT.md."""

import re
from pathlib import Path

from core.project_files import resolve_project_path, write_text_atomic


_TITLE = "# GRAFT"
_STATE = "# Phần 1. Trạng thái dự án"
_PROTOCOL = "# Phần 2. Giao thức phản hồi"
_SECTIONS = (
    "## 1. Tổng quan dự án",
    "## 2. Cây thư mục hiện tại",
    "## 3. Kiến trúc & Ghi chú kỹ thuật",
    "## 4. Tiến độ & Bước tiếp theo",
)
_UPDATABLE = {_SECTIONS[0], _SECTIONS[2], _SECTIONS[3]}
_HEADINGS = re.compile(r"^ {0,3}#{1,2}[ \t]+[^\r\n]+", re.MULTILINE)
_PROTOCOL_START = re.compile(rf"^{re.escape(_PROTOCOL)}[ \t]*(?=\r?$)", re.MULTILINE)
_IGNORED = {".graft", ".git", "__pycache__"}


class StateError(ValueError):
    """GRAFT.md or an AI state update has an invalid structure."""


def _sections(text):
    headings = list(_HEADINGS.finditer(text))
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        yield heading.group().strip(), heading.end(), end


def _rewrite(project_root, updates):
    try:
        path = resolve_project_path(project_root, ".graft/GRAFT.md")
    except (ValueError, RuntimeError) as error:
        raise StateError(str(error)) from error
    with path.open(encoding="utf-8", newline="") as source:
        original = source.read()
    boundary = _PROTOCOL_START.search(original)
    if boundary is None:
        raise StateError(f"GRAFT.md is missing {_PROTOCOL}")
    state, protocol = original[:boundary.start()], original[boundary.start():]
    sections = list(_sections(state))
    if tuple(title for title, _, _ in sections) != (_TITLE, _STATE, *_SECTIONS):
        raise StateError("GRAFT.md has missing, repeated, or out-of-order project headings")

    eol = "\r\n" if "\r\n" in state else "\n"
    for title, start, end in reversed(sections):
        if title in updates:
            body = updates[title].replace("\n", eol)
            state = state[:start] + eol * 2 + body + eol * 2 + state[end:]
    updated = state + protocol
    if updated != original:
        write_text_atomic(path, updated)
    return updated


def _line_count(path):
    try:
        with path.open(encoding="utf-8") as source:
            count = 0
            last = ""
            while chunk := source.read(65_536):
                if "\x00" in chunk:
                    return "nhị phân"
                count += chunk.count("\n")
                last = chunk[-1]
        if last and last != "\n":
            count += 1
        return f"{count} dòng"
    except UnicodeDecodeError:
        return "không phải văn bản UTF-8"
    except OSError:
        return "không đọc được"


def _tree(directory, indent=""):
    for entry in sorted(directory.iterdir(), key=lambda item: (item.name.casefold(), item.name)):
        if entry.name.casefold() in _IGNORED:
            continue
        name = entry.name.replace("\r", "\\r").replace("\n", "\\n")
        try:
            if entry.is_symlink() or entry.resolve() != entry:
                continue
            if entry.is_dir():
                yield f"{indent}{name}/"
                yield from _tree(entry, indent + "  ")
            elif entry.is_file():
                yield f"{indent}{name} ({_line_count(entry)})"
        except (OSError, RuntimeError):
            yield f"{indent}{name} (không đọc được)"


def sync_project_tree(project_root):
    """Refresh the file inventory and return the complete GRAFT.md text."""
    root = Path(project_root).resolve()
    tree = "\n".join(_tree(root, "    ")) or "(Chưa có tệp dự án)"
    return _rewrite(root, {_SECTIONS[1]: f"```text\n{tree}\n```"})


def update_project_state(project_root, state_block):
    """Apply non-empty STATE sections while preserving the inventory and protocol."""
    text = state_block.replace("\r\n", "\n").replace("\r", "\n").strip()
    sections = list(_sections(text))
    if not sections or not _HEADINGS.match(text):
        raise StateError("STATE must start with one of the headings for sections 1, 3, or 4")

    updates = {}
    for title, start, end in sections:
        if title not in _UPDATABLE or title in updates:
            raise StateError(f"STATE cannot update the repeated or reserved heading {title!r}")
        body = text[start:end].strip("\n")
        if not body.strip():
            raise StateError(f"STATE section {title!r} is empty")
        if re.search(r"(?m)^[ \t]*(?:`{3,}|~{3,}|<)|<!--", body):
            raise StateError("STATE sections must use Markdown prose, lists, and inline code")
        updates[title] = body
    _rewrite(project_root, updates)
