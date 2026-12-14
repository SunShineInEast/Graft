"""Persist the six live project sections underneath the fixed workflow."""

import json
import re
from html import escape
from pathlib import Path

from core.config import load_settings
from core.inspector import project_entries, text_line_count
from core.project_files import resolve_project_path, write_text_atomic
from core.rules_spec import RULES


_TITLES = {
    "SPEC": "Project Goal & Constraints",
    "CONTRACTS": "Module Interfaces & Data Schemas",
    "PITFALLS": "Permanent Lessons & Constraints",
    "PLAN": "Execution Roadmap",
    "TRACE": "Execution Log",
    "ANCHOR": "Current Turn Directive",
}
_PITFALLS = (
    "- Dùng `python.exe` trên Windows.",
    "- Dùng lệnh tương thích Windows. Tránh `rm -rf`, `&&` và `./` kiểu POSIX.",
    "- Lưu tệp văn bản bằng UTF-8 no-BOM.",
)
_DEFAULTS = {
    "SPEC": "- Goal: Chưa ghi nhận mục tiêu dự án.\n- Tech Stack: Chưa ghi nhận công nghệ.",
    "CONTRACTS": "Chưa ghi nhận giao diện hoặc sơ đồ dữ liệu.",
    "PITFALLS": "\n".join(_PITFALLS),
    "PLAN": "Chưa có bước thực hiện.",
    "TRACE": "Chưa ghi nhận thay đổi hoặc kết quả kiểm chứng.",
    "ANCHOR": "- Active Target: Chưa có tác vụ.\n- Next Action: Xác định yêu cầu và đọc các tệp liên quan.",
}
_HEADING = re.compile(r"^ {0,3}##[ \t]+\[([A-Z]+)\](?:[ \t]+.*)?$")
_TOP_HEADING = re.compile(r"^ {0,3}#{1,2}(?:[ \t]|$)")
_FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
_INVENTORY_START = "<!-- GRAFT:FILES -->"
_INVENTORY_END = "<!-- /GRAFT:FILES -->"
_INVENTORY = re.compile(rf"\n*{_INVENTORY_START}.*?{_INVENTORY_END}", re.DOTALL)
_CLARIFICATION = "- User Clarification: "
_CLARIFICATION_SECTIONS = ("SPEC", "TRACE")


class StateError(ValueError):
    """GRAFT.md or an update has an invalid state structure."""


def _headings(text):
    fence = ""
    offset = 0
    result = []
    for line in text.splitlines(keepends=True):
        line_text = line.rstrip("\r\n")
        marker = _FENCE.match(line_text)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif not fence and (heading := _HEADING.fullmatch(line_text)):
            result.append((heading[1], offset, offset + len(line)))
        offset += len(line)
    return result


def _parse_sections(text, headings):
    sections = {}
    for index, (key, _, body_start) in enumerate(headings):
        if key == "RULES":
            continue
        if key not in _TITLES or key in sections:
            raise StateError(f"Unknown or repeated project heading [{key}]")
        end = headings[index + 1][1] if index + 1 < len(headings) else len(text)
        sections[key] = text[body_start:end].strip().replace("\r\n", "\n")
    return sections


def _legacy_sections(text):
    sections = _DEFAULTS.copy()
    layout = re.search(r"(?m)^# Phần 2\. Giao thức phản hồi\s*$|^## Giao thức phản hồi\s*$", text)
    if not layout:
        raise StateError("GRAFT.md is missing ## [RULES] Workflow Protocol")
    notes = text[:layout.start()]
    previous = list(re.finditer(r"(?m)^## (?:([1-4])\. |Trạng thái hiện tại)[^\r\n]*", notes))
    mapping = {"1": "SPEC", "3": "CONTRACTS", "4": "TRACE", None: "TRACE"}
    for index, match in enumerate(previous):
        key = mapping.get(match[1])
        if key:
            end = previous[index + 1].start() if index + 1 < len(previous) else len(notes)
            body = notes[match.end():end].strip().replace("\r\n", "\n")
            if body:
                sections[key] = body
    return sections


def _load(project_root):
    try:
        path = resolve_project_path(project_root, ".graft/GRAFT.md")
    except (ValueError, RuntimeError) as error:
        raise StateError(str(error)) from error
    try:
        with path.open(encoding="utf-8", newline="") as source:
            original = source.read()
    except FileNotFoundError:
        original = ""

    headings = _headings(original)
    eol = "\r\n" if "\r\n" in original else "\n"
    fixed = ("# GRAFT\n\n" + RULES.rstrip() + "\n\n").replace("\n", eol)
    if headings:
        sections = {**_DEFAULTS, **_parse_sections(original, headings)}
    else:
        sections = _legacy_sections(original) if original else _DEFAULTS.copy()
    return path, original, fixed, sections, eol


def _save(document):
    path, original, fixed, sections, eol = document
    live = "\n\n".join(f"## [{key}] {title}\n\n{sections[key]}" for key, title in _TITLES.items())
    updated = fixed + (live + "\n").replace("\n", eol)
    if updated != original:
        write_text_atomic(path, updated)
    return updated


def _line_count(path):
    try:
        return f"{text_line_count(path)} dòng"
    except UnicodeDecodeError:
        return "không phải văn bản UTF-8"
    except ValueError:
        return "nhị phân"
    except OSError:
        return "không đọc được"


def _inventory(root):
    rows = []
    for path, depth, is_dir in project_entries(root, skip_envs=True):
        name = path.name.replace("\r", "\\r").replace("\n", "\\n")
        suffix = "/" if is_dir else f" ({_line_count(path)})"
        rows.append("  " * depth + name + suffix)
    return "\n".join([_INVENTORY_START, "### Current Project Files", "", "```text",
                      *(rows or ["(Chưa có tệp dự án)"]), "```", _INVENTORY_END])


def _spec(body, verify_command):
    fields = {"Goal": "Chưa ghi nhận mục tiêu dự án.", "Tech Stack": "Chưa ghi nhận công nghệ."}
    managed = re.compile(r"(?m)^- (?:Host OS|Response Limit|Response Target|Verify Command):[^\n]*(?:\n|$)")
    body = managed.sub("", body).strip()
    missing = [f"- {key}: {value}" for key, value in fields.items() if not re.search(rf"(?m)^- {key}:", body)]
    return "\n".join([
        *missing, body,
        f"- Verify Command: {json.dumps(verify_command, ensure_ascii=False) if verify_command else 'Chưa cấu hình.'}",
        "- Host OS: Windows",
        "- Response Target: <= 200 lines/turn (recommended)",
    ]).strip()


def sync_project_tree(project_root):
    """Refresh the project inventory and return the prompt context."""
    document = _load(project_root)
    sections = document[3]
    sections["SPEC"] = _spec(sections["SPEC"], load_settings()["verify_command"])
    notes = _INVENTORY.sub("", sections["CONTRACTS"]).rstrip()
    sections["CONTRACTS"] = notes + "\n\n" + _inventory(Path(project_root).resolve())
    return _save(document)


def turn_prompt(project_root, request, previous, turn):
    rules = sync_project_tree(project_root)
    prompt = f"{rules}\n\n## User request\n\n{request}\n\n## Previous turn results\n\n{previous}"
    if turn > 1:
        prompt += ("\n\nContinue the current task from [ANCHOR], [TRACE] and the results above. "
                   "Do not restart or reread files already covered unless needed for the next action.")
    return prompt


def start_task(project_root, request):
    document = _load(project_root)
    target = json.dumps(request, ensure_ascii=False)
    document[3]["ANCHOR"] = f"- Active Target: {target}\n- Next Action: Đối chiếu kế hoạch và đọc tệp liên quan."
    _save(document)


def supervisor_context(project_root):
    sections = _load(project_root)[3]
    return {key: sections[key] for key in ("SPEC", "CONTRACTS", "PLAN", "ANCHOR")}


def record_clarification(project_root, question, answer, *, automated=False):
    """Persist the user's answer before starting another turn."""
    document = _load(project_root)
    sections = document[3]
    question = escape(" ".join(question.splitlines()).strip(), quote=False)
    answer = escape(" ".join(answer.splitlines()).strip(), quote=False)
    source = "[Supervisor] " if automated else ""
    entry = f'{_CLARIFICATION}{source}Hỏi: {question} | Đáp: {answer or "(trống)"}'
    for key in _CLARIFICATION_SECTIONS:
        sections[key] = sections[key].rstrip() + "\n" + entry
    _save(document)


def next_plan_item(project_root):
    plan = _load(project_root)[3]["PLAN"]
    for status in ("->", " "):
        match = re.search(rf"(?m)^[ \t]*(?:[-*+]|\d+[.)])?[ \t]*\[{status}\][ \t]*(.+)$", plan)
        if match:
            return match[1].strip()
    if plan != _DEFAULTS["PLAN"] and not re.search(r"\[[xX]\]", plan):
        return next((line.strip() for line in plan.splitlines() if line.strip()), "Follow [ANCHOR].")
    return "Follow [ANCHOR] and the current user request."


def has_open_plan(project_root):
    plan = _load(project_root)[3]["PLAN"]
    return bool(re.search(r"(?m)^[ \t]*(?:(?:[-*+]|\d+[.)])[ \t]+)?\[(?: |->)\](?:\s|$)", plan))


def parse_state_update(state_block):
    text = state_block.replace("\r\n", "\n").replace("\r", "\n").strip()
    old_headings = {"1. Tổng quan dự án": "SPEC", "3. Kiến trúc & Ghi chú kỹ thuật": "CONTRACTS",
                    "4. Tiến độ & Bước tiếp theo": "TRACE"}
    for title, key in old_headings.items():
        text = re.sub(rf"(?m)^## {re.escape(title)}[ \t]*$", f"## [{key}]", text)
    headings = _headings(text)
    if not headings or headings[0][1] != 0:
        raise StateError("UPDATE_GRAFT must start with a live project heading, such as ## [SPEC]")
    updates = _parse_sections(text, headings)
    if not any(updates.values()):
        raise StateError("UPDATE_GRAFT requires at least one non-empty live section. [RULES] is read-only.")
    for key, body in updates.items():
        if not body or any(_TOP_HEADING.match(line) or _FENCE.match(line) for line in body.splitlines()):
            raise StateError(f"Use non-empty Markdown notes without top-level headings or fences in [{key}]")
        if "<!--" in body or re.search(r"(?m)^[ \t]*<", body):
            raise StateError(f"Raw HTML is reserved in [{key}]")
    return updates


def update_project_state(project_root, state_block, *, append_trace=False):
    updates = parse_state_update(state_block)
    document = _load(project_root)
    sections = document[3]
    if append_trace and "TRACE" in updates:
        updates["TRACE"] = sections["TRACE"].rstrip() + "\n" + updates["TRACE"]
    if "PITFALLS" in updates:
        missing = [line for line in _PITFALLS if line not in updates["PITFALLS"].splitlines()]
        if missing:
            updates["PITFALLS"] += "\n\n" + "\n".join(missing)
    if "CONTRACTS" in updates and (inventory := _INVENTORY.search(sections["CONTRACTS"])):
        updates["CONTRACTS"] += "\n\n" + inventory[0].lstrip("\n")
    for key in _CLARIFICATION_SECTIONS:
        if key in updates:
            # Preserve the locally recorded answers when the AI replaces these sections.
            notes = [line for line in updates[key].splitlines() if not line.startswith(_CLARIFICATION)]
            clarifications = [line for line in sections[key].splitlines() if line.startswith(_CLARIFICATION)]
            updates[key] = "\n".join(notes + clarifications).strip()
    sections.update(updates)
    _save(document)
