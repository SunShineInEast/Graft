"""Read current provider notices without treating prompt or code text as UI."""

from drivers.cdp import AutoTurnError
from drivers.dom_scripts import load_script


class ContextWindowFull(AutoTurnError):
    """The current conversation no longer accepts messages."""


CHATGPT_CONTEXT = load_script("context_window")
CONTEXT_GUARD = CHATGPT_CONTEXT + "if (contextWindowFull()) return {issue: 'context_full'};\n"
UI_STATUS = CHATGPT_CONTEXT + load_script("provider_status")
READ_UI = UI_STATUS + "return providerStatus(false, true);"
RETRY_UI = UI_STATUS + "return providerStatus(true);"
