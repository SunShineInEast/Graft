"""Choose the most useful existing page before closing provider duplicates."""

import json
from urllib.parse import urlsplit

from drivers.cdp import CDPConnection, CDPConnectionError, debugger_path
from drivers.composer import PROVIDER_EDITORS
from drivers.targets import matches_provider


def ordered_provider_tabs(port, tabs, provider, *, excluded=(), checkpoint=None):
    candidates = []
    for tab in tabs:
        key = tab.get("id")
        if not isinstance(key, str) or not key or key in excluded or not matches_provider(tab.get("url"), provider):
            continue
        try:
            path = debugger_path(tab["webSocketDebuggerUrl"], port, "page")
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        candidates.append((tab, path))
    if len(candidates) < 2:
        return candidates

    # Prefer an existing conversation, then check that its composer is actually loaded.
    prefix = "/app/" if provider == "gemini" else "/c/"
    candidates.sort(key=lambda candidate: not urlsplit(candidate[0]["url"]).path.startswith(prefix))
    selector = ("#prompt-textarea, " if provider == "chatgpt" else "") + PROVIDER_EDITORS[provider]
    script = f"""document.readyState !== 'loading' &&
        Array.from(document.querySelectorAll({json.dumps(selector)})).some(element =>
            element.getClientRects().length && getComputedStyle(element).visibility === 'visible')"""
    for index, (_, path) in enumerate(candidates):
        if checkpoint is not None:
            checkpoint()
        try:
            with CDPConnection(port, path, timeout=0.75) as connection:
                value = connection.call("Runtime.evaluate", expression=script, awaitPromise=False,
                                        returnByValue=True, response_timeout=0.75)
            if value.get("result", {}).get("value") is True:
                candidates.insert(0, candidates.pop(index))
                break
        except CDPConnectionError:
            continue  # Restored pages may not have a responsive renderer yet.
    return candidates
