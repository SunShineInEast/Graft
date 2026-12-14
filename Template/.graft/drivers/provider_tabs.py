"""Choose the most useful existing page before closing provider duplicates."""

import json
from urllib.parse import urlsplit

from drivers.cdp import CDPConnection, CDPConnectionError, evaluate_value, page_debugger_path
from drivers.dom_scripts import load_script
from drivers.selectors import PROVIDERS
from drivers.targets import matches_provider


def ordered_provider_tabs(port, tabs, provider, *, excluded=(), checkpoint=None):
    candidates = []
    for tab in tabs:
        key = tab.get("id")
        if not isinstance(key, str) or not key or key in excluded or not matches_provider(tab.get("url"), provider):
            continue
        try:
            path = page_debugger_path(tab, port)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        candidates.append((tab, path))
    if len(candidates) < 2:
        return candidates

    # Prefer an existing conversation, then check that its composer is actually loaded.
    prefix = "/app/" if provider == "gemini" else "/c/"
    candidates.sort(key=lambda candidate: not urlsplit(candidate[0]["url"]).path.startswith(prefix))
    selectors = PROVIDERS[provider]
    selector = ", ".join(filter(None, (selectors.get("primary"), selectors["editor"])))
    script = f"{load_script('tab_ready')}({json.dumps(selector)})"
    for index, (_, path) in enumerate(candidates):
        if checkpoint is not None:
            checkpoint()
        try:
            with CDPConnection(port, path, timeout=0.75) as connection:
                ready = evaluate_value(connection, script, response_timeout=0.75)
            if ready is True:
                candidates.insert(0, candidates.pop(index))
                break
        except CDPConnectionError:
            continue  # Restored pages may not have a responsive renderer yet.
    return candidates
