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
