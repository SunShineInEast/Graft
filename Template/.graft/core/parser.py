"""Parse GRAFT action blocks without interpreting their payloads."""

import re


_FILE_ACTION = re.compile(r"<<<(WRITE|PATCH):\s*(.+?)\s*>>>")
_INLINE_RUN = re.compile(r"<<<RUN>>>[ \t]+(.+?)[ \t]+<<<END>>>")
_PROTOCOL_TAG = re.compile(r"<<<(?:WRITE|PATCH|RUN|DONE|SEARCH|REPLACE|END)\b")


class ParseError(ValueError):
    """The response contains an incomplete or invalid action."""


def _read_body(lines, index, end_tag):
    start = index
    while index < len(lines):
        tag = lines[index].strip()
        if tag == end_tag:
            return lines[start:index], index + 1
        if _PROTOCOL_TAG.match(tag):
            raise ParseError(f"Line {index + 1}: expected {end_tag}, got {tag}")
        index += 1
    raise ParseError(f"Missing {end_tag} after line {start}")


def parse_response(response):
    lines = response.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    actions = []
    index = 0
    while index < len(lines):
        tag = lines[index].strip()
        index += 1
        if not _PROTOCOL_TAG.match(tag):
            continue
        if actions and actions[-1]["type"] == "DONE":
            raise ParseError(f"Line {index}: DONE must be the final action")

        file_action = _FILE_ACTION.fullmatch(tag)
        inline_run = _INLINE_RUN.fullmatch(tag)
        if file_action:
            kind, path = file_action.groups()
            if not path.strip():
                raise ParseError(f"Line {index}: {kind} requires a relative path")
            action = {"type": kind, "path": path}
            if kind == "WRITE":
                body, index = _read_body(lines, index, "<<<END>>>")
                action["content"] = "".join(line + "\n" for line in body)
            else:
                if index >= len(lines) or lines[index].strip() != "<<<SEARCH>>>":
                    raise ParseError(f"Line {index + 1}: expected <<<SEARCH>>>")
                search, index = _read_body(lines, index + 1, "<<<REPLACE>>>")
                replacement, index = _read_body(lines, index, "<<<END>>>")
                action.update(search="\n".join(search), replacement="\n".join(replacement))
                if not action["search"]:
                    raise ParseError("PATCH requires a non-empty SEARCH block")
        elif tag == "<<<RUN>>>" or inline_run:
            if inline_run:
                command = inline_run[1].strip()
            else:
                body, index = _read_body(lines, index, "<<<END>>>")
                command = "\n".join(body).strip()
            if not command:
                raise ParseError("RUN requires a non-empty command")
            action = {"type": "RUN", "command": command}
        elif tag == "<<<DONE>>>":
            action = {"type": "DONE"}
        else:
            raise ParseError(f"Line {index}: invalid protocol tag {tag}")
        actions.append(action)

    if not actions:
        raise ParseError("The response contains no GRAFT actions")
    return actions
