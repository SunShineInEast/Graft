"""Provider pages recognized by both Edge startup and the auto driver."""

from urllib.parse import urlsplit


PROVIDER_PAGES = {
    "gemini": ("https://gemini.google.com", ("gemini.google.com",)),
    "chatgpt": ("https://chatgpt.com", ("chatgpt.com", "chat.openai.com")),
}


def matches_provider(url, provider):
    if not isinstance(url, str):
        return False
    try:
        page = urlsplit(url)
        return page.scheme == "https" and page.hostname in PROVIDER_PAGES[provider][1]
    except ValueError:
        return False


def duplicate_provider_tabs(tabs, *, keep=None, excluded=()):
    """Keep one page per provider URL, preserving different conversations."""
    seen = {}
    for tab in sorted(tabs, key=lambda item: item.get("id") != keep):
        target, url = tab.get("id"), tab.get("url")
        if not isinstance(target, str) or not target or target in excluded:
            continue
        if not any(matches_provider(url, provider) for provider in PROVIDER_PAGES):
            continue
        page = urlsplit(url)
        key = (page.netloc.casefold(), page.path or "/", page.query, page.fragment)
        if key in seen and target != seen[key]:
            yield tab
        else:
            seen[key] = target
