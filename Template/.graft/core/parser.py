"""Parse GRAFT action blocks without interpreting their payloads."""

import re


_PROTOCOL_TAG = re.compile(r"(?:@@@|<<<)(?:READ|WRITE|PATCH|RUN|STATE|DONE|SEARCH|REPLACE|END)\b")
_OUTER_FENCE = re.compile(r"(`{3,4})(?:[ \t]*[\w+.-]+)?[ \t]*")


class ParseError(ValueError):
    """The response contains an incomplete or invalid action."""


def _unwrap_fence(lines):
    nonempty = [index for index, line in enumerate(lines) if line.strip()]
    if nonempty:
        first, last = nonempty[0], nonempty[-1]
        fence = _OUTER_FENCE.fullmatch(lines[first].strip())
        if fence:
            if first == last or lines[last].strip() != fence[1]:
                raise ParseError("The outer Markdown code fence is not closed")
            return lines[first + 1:last]
    return lines


def _read_body(lines, index, end_tag, prefix):
    start = index
    while index < len(lines):
        tag = lines[index].strip()
        if tag == end_tag:
            return lines[start:index], index + 1
        if tag.startswith(prefix) and _PROTOCOL_TAG.match(tag):
            raise ParseError(f"Line {index + 1}: expected {end_tag}, got {tag}")
        index += 1
    raise ParseError(f"Missing {end_tag} after line {start}")


def parse_response(response):
    lines = _unwrap_fence(response.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n"))
    actions = []
    index = 0
    while index < len(lines):
        tag = lines[index].strip()
        index += 1
        if not _PROTOCOL_TAG.match(tag):
            continue
        if actions and actions[-1]["type"] == "DONE":
            raise ParseError(f"Line {index}: DONE must be the final action")

        prefix, suffix = ("@@@", "@@@") if tag.startswith("@@@") else ("<<<", ">>>")
        end = f"{prefix}END{suffix}"
        run = f"{prefix}RUN{suffix}"
        file_action = re.fullmatch(rf"{prefix}(READ|WRITE|PATCH):[ \t]*(.+?)[ \t]*{suffix}", tag)
        inline_run = re.fullmatch(rf"{run}[ \t]+(.+?)[ \t]+{end}", tag)
        if file_action:
            kind, path = file_action.groups()
            if not path.strip():
                raise ParseError(f"Line {index}: {kind} requires a relative path")
            action = {"type": kind, "path": path.strip()}
            if kind == "WRITE":
                body, index = _read_body(lines, index, end, prefix)
                action["content"] = "".join(line + "\n" for line in body)
            elif kind == "PATCH":
                search_tag = f"{prefix}SEARCH{suffix}"
                if index >= len(lines) or lines[index].strip() != search_tag:
                    raise ParseError(f"Line {index + 1}: expected {search_tag}")
                search, index = _read_body(lines, index + 1, f"{prefix}REPLACE{suffix}", prefix)
                replacement, index = _read_body(lines, index, end, prefix)
                action.update(search="\n".join(search), replacement="\n".join(replacement))
                if not action["search"]:
                    raise ParseError("PATCH requires a non-empty SEARCH block")
        elif tag == run or inline_run:
            if inline_run:
                command = inline_run[1].strip()
            else:
                body, index = _read_body(lines, index, end, prefix)
                command = "\n".join(body).strip()
            if not command:
                raise ParseError("RUN requires a non-empty command")
            action = {"type": "RUN", "command": command}
        elif tag == f"{prefix}STATE{suffix}":
            body, index = _read_body(lines, index, end, prefix)
            if not any(line.strip() for line in body):
                raise ParseError("STATE requires a non-empty body")
            action = {"type": "STATE", "content": "\n".join(body)}
        elif tag == f"{prefix}DONE{suffix}":
            action = {"type": "DONE"}
        else:
            raise ParseError(f"Line {index}: invalid protocol tag {tag}")
        actions.append(action)

    if not actions:
        raise ParseError("The response contains no GRAFT actions")
    return actions
