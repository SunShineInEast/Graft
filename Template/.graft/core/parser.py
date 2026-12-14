"""Parse bounded GRAFT action responses without transforming file payloads."""

import re
import shlex


_KINDS = "TREE|READ|SLICE|TAIL|FIND|WRITE|PATCH|RUN|STATE|UPDATE_GRAFT|SAY|ASK|DONE"
_START = re.compile(rf"@@@({_KINDS}|SEARCH|REPLACE|END)\b")
_LEGACY_ACTION = re.compile(rf"<<<(?:{_KINDS}|SEARCH|REPLACE|END)\b")
_ARGUMENT_ACTIONS = {"TREE", "READ", "SLICE", "TAIL", "FIND", "WRITE", "PATCH"}
_FENCE = re.compile(r"(\x60{3,4})(?:[ \t]*[\w+.-]+)?[ \t]*")
MAX_RESPONSE_LINES = 600


class ParseError(ValueError):
    """The response violates the GRAFT protocol."""


def fence_code_response(response):
    """Restore Markdown framing removed by a browser code widget."""
    response = response.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    first = next((line.strip() for line in response.splitlines() if line.strip()), "")
    if opening := _FENCE.fullmatch(first):
        if len(opening[1]) == 4 and response.rstrip().split("\n")[-1].strip() == "```":
            return response.rstrip() + "`"
        return response
    return "````text\n" + response + ("" if response.endswith("\n") else "\n") + "````"


def _response_lines(response):
    normalized = response.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if normalized.endswith("\n"):
        lines.pop()
    if len(lines) > MAX_RESPONSE_LINES:
        raise ParseError(f"Response has {len(lines)} lines and exceeds the safety limit of {MAX_RESPONSE_LINES} lines.")
    while lines and not lines[-1].strip():
        lines.pop()
    first = next((index for index, line in enumerate(lines) if line.strip()), 0)
    if lines and (fence := _FENCE.fullmatch(lines[first].strip())):
        closing = lines[-1].strip()
        if first == len(lines) - 1 or (closing != fence[1] and not (len(fence[1]) == 4 and closing == "```")):
            raise ParseError("The outer Markdown code fence is not closed")
        return lines[first + 1:-1]
    return lines[first:]


def _body(lines, index, *ends):
    start = index
    while index < len(lines):
        tag = lines[index].strip()
        if tag in ends:
            return lines[start:index], tag, index + 1
        if _START.match(tag):
            raise ParseError(f"Line {index + 1}: expected {' or '.join(ends)}, got {tag}")
        index += 1
    raise ParseError(f"Missing {' or '.join(ends)} after line {start}")


def _unquote(text):
    if len(text) >= 2 and text[0] in "\"'" and text[-1] == text[0]:
        return text[1:-1]
    return text


def _words(text):
    try:
        return [_unquote(word) for word in shlex.split(text, posix=False)]
    except ValueError as error:
        raise ParseError(str(error)) from error


def _arguments(kind, argument):
    if kind == "READ":
        words = _words(argument)
        if len(words) != 1 or not words[0].strip():
            raise ParseError('READ requires one path. Quote paths containing spaces.')
        return {"path": words[0]}
    if kind in {"WRITE", "PATCH"} and argument:
        return {"path": _unquote(argument)}
    if kind == "SLICE":
        match = re.fullmatch(r"(.+):([0-9]+)-([0-9]+)", _unquote(argument))
        if match:
            return {"path": _unquote(match[1]), "start": int(match[2]), "end": int(match[3])}
    if kind == "TAIL" and argument:
        words = _words(argument)
        if not 1 <= len(words) <= 2 or not words[0].strip():
            raise ParseError("TAIL requires one path and an optional count")
        if len(words) == 2 and not re.fullmatch(r"[+-]?[0-9]+", words[1]):
            raise ParseError("TAIL count must be an integer")
        count = int(words[1]) if len(words) == 2 else 50
        if not 1 <= count <= 200:
            raise ParseError("TAIL count must be between 1 and 200")
        return {"path": words[0], "count": count}
    if kind == "TREE":
        words = _words(argument)
        if not words:
            return {"path": ".", "depth": 2}
        if len(words) <= 2 and re.fullmatch(r"[+-]?[0-9]+", words[-1]):
            depth = int(words[-1])
            if depth <= 0:
                raise ParseError("TREE depth must be positive")
            return {"path": words[0] if len(words) == 2 else ".", "depth": depth}
        if len(words) == 1 and words[0]:
            return {"path": words[0], "depth": 2}
    if kind == "FIND":
        words = _words(argument)
        if 1 <= len(words) <= 2 and words[0]:
            return {"pattern": words[0], "path": words[1] if len(words) == 2 else "."}
    raise ParseError(f"Invalid arguments for {kind}")


def _parse_hunks(lines, index):
    starts = ("@@@SEARCH@@@", "<<<SEARCH")
    separators = ("@@@REPLACE@@@", "===")
    end = "@@@END@@@"
    hunks = []
    while index < len(lines) and lines[index].strip() in starts:
        # Normalize only structural lines in a PATCH, leaving every payload line intact.
        opening = lines[index].strip()
        search, separator, index = _body(lines, index + 1, *separators, *starts, ">>>")
        if separator not in separators:
            raise ParseError("PATCH requires a replacement separator")
        if not search or not "\n".join(search):
            raise ParseError("PATCH requires a non-empty SEARCH block")
        replacement, terminator, index = _body(lines, index, ">>>", end, *starts, *separators)
        if terminator in separators:
            raise ParseError("PATCH contains a second replacement separator")
        if terminator != ">>>":
            if opening == "<<<SEARCH" and separator == "===":
                raise ParseError("PATCH is missing >>>")
            # Tagged hunks end implicitly at the next SEARCH or the outer END.
            index -= 1
        hunks.append({"search": "\n".join(search), "replacement": "\n".join(replacement)})
        if index < len(lines) and lines[index].strip() == end:
            return hunks, index + 1
    raise ParseError(f"Line {index + 1}: expected a PATCH search block or {end}")


def _header_arguments(tag, kind):
    return re.fullmatch(rf"@@@{kind}:[ \t]*(.*?)@@@", tag)


def _inline_run(tag):
    return re.fullmatch(r"@@@RUN@@@[ \t]+(.+?)[ \t]+@@@END@@@", tag)


def contains_action_tag(response):
    """Detect a complete action header without requiring the rest of its block."""
    for line in response.removeprefix("\ufeff").splitlines():
        tag = line.strip()
        start = _START.match(tag)
        if not start:
            continue
        kind = start[1]
        if kind in _ARGUMENT_ACTIONS:
            argument = _header_arguments(tag, kind)
            if argument or tag == "@@@TREE@@@":
                try:
                    _arguments(kind, argument[1].strip() if argument else "")
                except ValueError:
                    continue
                return True
        elif kind not in {"SEARCH", "REPLACE", "END"}:
            if tag == f"@@@{kind}@@@" or (kind == "RUN" and _inline_run(tag)):
                return True
    return False


def parse_response(response, *, enforce_workflow=False):
    lines = _response_lines(response)
    actions = []
    has_write = False
    index = 0
    while index < len(lines):
        tag = lines[index].strip()
        index += 1
        if _LEGACY_ACTION.match(tag):
            raise ParseError(f"Line {index}: action tags must start with @@@")
        start = _START.match(tag)
        if not start:
            continue
        if actions and actions[-1]["type"] in {"ASK", "DONE"}:
            if {actions[-1]["type"], start[1]} == {"ASK", "DONE"}:
                raise ParseError("ASK and DONE cannot be combined in one turn")
            raise ParseError(f"Line {index}: {actions[-1]['type']} must be the final action")
        kind = start[1]
        action = {"type": kind}
        argument = _header_arguments(tag, kind)
        inline_run = kind == "RUN" and _inline_run(tag)
        if kind in _ARGUMENT_ACTIONS:
            if not argument and tag != "@@@TREE@@@":
                raise ParseError(f"Line {index}: invalid {kind} tag")
            try:
                action.update(_arguments(kind, argument[1].strip() if argument else ""))
            except ValueError as error:
                raise ParseError(str(error)) from error
            if kind in {"WRITE", "PATCH"}:
                has_write = True
            if kind == "WRITE":
                body, _, index = _body(lines, index, "@@@END@@@")
                action["content"] = "".join(line + "\n" for line in body)
            elif kind == "PATCH":
                action["hunks"], index = _parse_hunks(lines, index)
        elif inline_run:
            action["command"] = inline_run[1].strip()
        elif tag != f"@@@{kind}@@@" or kind in {"END", "SEARCH", "REPLACE"}:
            raise ParseError(f"Line {index}: invalid protocol tag {tag}")
        elif kind != "DONE":
            body, _, index = _body(lines, index, "@@@END@@@")
            content = "\n".join(body)
            if not content.strip():
                raise ParseError(f"{kind} requires a non-empty body")
            if kind == "RUN":
                action["command"] = content
            else:
                action = {"type": "UPDATE_GRAFT" if kind == "STATE" else kind, "content": content}
        actions.append(action)

    if not actions:
        raise ParseError("The response contains no GRAFT actions")
    if enforce_workflow and has_write:
        work = [action for action in actions if action["type"] not in {"SAY", "ASK", "DONE"}]
        if work[-1]["type"] != "UPDATE_GRAFT" or sum(action["type"] == "UPDATE_GRAFT" for action in work) != 1:
            raise ParseError("A write turn must end with one UPDATE_GRAFT block before optional SAY, ASK or DONE")
    return actions


def check_repair(original, repaired, actions):
    """A format repair cannot introduce operations or change their payloads."""
    try:
        previous = parse_response(original)
    except ParseError:
        # Accept only PATCH delimiter edits if the original couldn't be parsed.
        kinds = {action["type"] for action in actions}
        if "PATCH" not in kinds or not kinds <= {"PATCH", "UPDATE_GRAFT", "ASK", "SAY", "DONE"}:
            raise

        def payload(text):
            return [line for line in _response_lines(text)
                    if not re.fullmatch(r"@{2,4}(?:SEARCH|REPLACE|END)@{2,4}|<<<SEARCH|===|>>>", line.strip())]

        if payload(original) != payload(repaired):
            raise ParseError("Repair changed PATCH content")
        return
    if (any(a["type"] in {"WRITE", "PATCH"} for a in previous)
            and not any(a["type"] == "UPDATE_GRAFT" for a in previous)):
        actions = [a for a in actions if a["type"] != "UPDATE_GRAFT"]
    if actions != previous:
        raise ParseError("Repair changed the requested actions")
