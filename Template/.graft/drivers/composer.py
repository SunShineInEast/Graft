"""Compose synchronous DOM operations for the Gemini and ChatGPT editors."""

from drivers.dom_scripts import load_script
from drivers.selectors import CHATGPT_EDITORS, PROVIDER_EDITORS


_EDITOR = load_script("editor")
_DRAFT = load_script("draft")
_REQUIRE_READY = load_script("require_ready")
_GEMINI_BUTTONS = load_script("gemini_buttons")
_CHATGPT_SUBMISSION = load_script("chatgpt_submission")
CHATGPT_COMPOSER_SCOPE = load_script("chatgpt_scope")
_CHATGPT_BUTTONS = CHATGPT_COMPOSER_SCOPE + load_script("chatgpt_buttons")

CLICK_SEND = _EDITOR + _GEMINI_BUTTONS + load_script("gemini_send")
FOCUS_COMPOSER = _EDITOR + load_script("focus_composer")
PASTE_STATUS = _EDITOR + _DRAFT + load_script("paste_status")
CHATGPT_FOCUSED = _EDITOR + "return Boolean(editor?.contains(document.activeElement));"
CHATGPT_END = _EDITOR + load_script("chatgpt_end")
CHATGPT_POST_SEND = _EDITOR + _CHATGPT_SUBMISSION + "return {ready: Boolean(submitted), started};"
CHATGPT_SEND = _EDITOR + _DRAFT + _CHATGPT_SUBMISSION + _CHATGPT_BUTTONS + load_script("chatgpt_send")
CHATGPT_BUTTON_DIAGNOSTICS = _EDITOR + _CHATGPT_BUTTONS + load_script("chatgpt_diagnostics")
UPLOAD_READY_TO_SEND = (_EDITOR + _CHATGPT_BUTTONS +
                        "return {ready: Boolean(!busy && namedButton), reason: 'image upload still pending'};")
OPEN_UPLOAD = load_script("open_upload")


def _with_baseline(read_response):
    # Isolate the response reader's local variables from the editor's DOM bindings.
    return f"function readResponse() {{\n{read_response}\n}}\n"


def prepare_composer(read_response):
    return _EDITOR + _REQUIRE_READY + _with_baseline(read_response) + load_script("gemini_prepare")


def locate_chatgpt(read_response):
    return _EDITOR + _with_baseline(read_response) + load_script("chatgpt_locate")


def insertion_status(provider):
    """Inspect without clicking. A lost CDP acknowledgement may follow a successful edit."""
    if provider == "chatgpt":
        return _EDITOR + _DRAFT + _CHATGPT_BUTTONS + load_script("chatgpt_insertion")
    return _EDITOR + _DRAFT + _REQUIRE_READY + _GEMINI_BUTTONS + "return {ready: Boolean(button), draft};"


def prompt_chunks(text):
    """Preserve every character, preferring complete lines within the CDP budget."""
    start = 0
    while start < len(text):
        end = min(start + 3000, len(text))
        if end < len(text):
            newline = text.rfind("\n", start, end)
            if newline >= start:
                end = newline + 1
            elif text[end - 1:end + 1] == "\r\n":
                end -= 1
        yield text[start:end]
        start = end
