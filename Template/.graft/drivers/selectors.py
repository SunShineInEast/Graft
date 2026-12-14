"""CSS selectors shared by tab selection, CDP uploads and the in-page scripts."""

from drivers.targets import PROVIDER_PAGES


FILE_INPUTS = ('input[type="file"][accept*="image"]', 'input[type="file"]')
CHATGPT_EDITORS = (
    'form[data-type="unified-composer"] div[contenteditable="true"], '
    '#composer-background div[contenteditable="true"], '
    '[data-testid="composer"] div[contenteditable="true"], '
    'form div.ProseMirror[contenteditable="true"]'
)
PROVIDER_EDITORS = {
    "gemini": "rich-textarea [contenteditable=true], .ql-editor[contenteditable=true]",
    "chatgpt": CHATGPT_EDITORS,
}

_PRIMARY = "#prompt-textarea"
_USERS = '[data-message-author-role="user"], [data-user-message-bubble]'
_RESPONSES = '[data-message-author-role="assistant"], [data-chatgpt-assistant-response]'
_GEMINI_RESPONSE = "model-response"
_SEND = 'button[aria-label*="Send" i]'
_SEND_LABELS = _SEND + ', button[aria-label*="Gửi" i]'
_SEND_BUTTON = 'button[data-testid="send-button"]'
_STOP_BUTTON = 'button[data-testid="stop-button"]'
_PLUS = '[data-testid="composer-plus-btn"]'
_BUTTONS = 'button, [role="button"]'
_HIDDEN = '[hidden], [aria-hidden="true"]'
_MAIN = 'main, [role="main"]'
_ASIDE = 'aside, [role="complementary"]'
_MIRROR = ".cm-content"
_CODE = "pre, code"

_COMMON = {
    "buttons": _BUTTONS,
    "button": "button",
    "breakLine": "br",
    "pre": "pre",
    "code": "code",
    "blocks": "p, div, li",
    "lastUser": f'{_USERS}, user-query, [data-turn="user"]',
    "ignoreCurrent": f'{_CODE}, [data-ad], [data-testid="ad"], [role="complementary"]',
    "ignoreNotice": f"{_CODE}, user-query, {_USERS}",
    "messageContainer": f"article, {_GEMINI_RESPONSE}",
    "alerts": ('[role="alert"], [role="status"], [role="dialog"], [data-testid*="error"], '
               '[data-testid*="limit"], [data-testid*="banner"], .error-message, .mat-mdc-snack-bar-label, '
               'error-message, [class*="limit-banner"], [class*="usage-limit"]'),
}

PROVIDERS = {
    "gemini": {
        **_COMMON,
        "hosts": PROVIDER_PAGES["gemini"][1],
        "editor": PROVIDER_EDITORS["gemini"],
        "send": (f'button.send-button, {_SEND_LABELS}, '
                 'button:has(mat-icon[fonticon="send"], mat-icon[data-mat-icon-name="send"])'),
        "stop": "button.stop-button, button[aria-label='Stop response'], button[aria-label='Stop generating']",
        "responses": _GEMINI_RESPONSE,
        "upload": ('button[aria-label*="Upload" i]', 'button[aria-label*="Tải lên" i]', 'button.upload-card-button'),
        "scope": "form, input-area-v2, input-area",
        "body": ".response-content, .markdown",
        "skip": "button, svg",
    },
    "chatgpt": {
        **_COMMON,
        "hosts": PROVIDER_PAGES["chatgpt"][1],
        "primary": _PRIMARY,
        "editor": PROVIDER_EDITORS["chatgpt"],
        "editable": '[contenteditable="true"]',
        "send": ("button#composer-submit-button", _SEND_BUTTON, _SEND_LABELS),
        "stop": f'{_STOP_BUTTON}, button[aria-label*="Stop" i]',
        "stopButton": _STOP_BUTTON,
        "responses": _RESPONSES,
        "users": _USERS,
        "upload": (_PLUS, 'button[aria-label*="Attach" i]'),
        "form": "form",
        "scope": '[data-testid="composer"], [data-type="unified-composer"]',
        "scopeBoundary": f"{_MAIN}, body",
        "excludeSend": (f'[data-testid="composer-speech-button"], {_PLUS}, '
                        '[aria-label*="Voice" i], [aria-label*="Dictate" i], [aria-label*="Add" i], '
                        '[aria-label*="Attach" i], [aria-haspopup="menu"]'),
        "idle": f'{_SEND_BUTTON}, {_SEND}, button[aria-label*="Voice" i], button[data-testid="composer-speech-button"]',
        "ignoreContext": (f'{_USERS}, {_RESPONSES}, [data-turn], user-query, {_CODE}, textarea, '
                          f'[contenteditable], {_PRIMARY}, script, style, noscript, {_HIDDEN}, [data-ad], nav'),
        "contextBanner": 'dialog, [role="dialog"], [role="alert"], [role="heading"], h1, h2, h3',
        "turn": 'article[data-testid^="conversation-turn-"]',
        "userTurn": f'{_USERS}, [data-turn="user"], [data-testid="user-message"]',
        "codeBlock": f"pre, {_MIRROR}, [data-code-block-source]",
        "main": _MAIN,
        "article": "article",
        "controls": (f'{_BUTTONS}, svg, [role="toolbar"], [aria-hidden="true"], '
                     '[data-conversation-role], [data-markdown-copy="exclude"]'),
        "ads": ('[aria-label="Ad" i], [aria-label="Sponsored" i], [data-testid="ad"], '
                '[data-testid^="ad-"], [data-testid*="advertisement" i], [data-ad]'),
        "aside": _ASIDE,
        "labels": "div, span, p",
        "preOrCode": _CODE,
        "responseBody": "[data-response-body]",
        "acceptedPrompt": "[data-accepted-prompt-id]",
        "replyContainer": f"article, {_ASIDE}",
        "markdown": ".markdown",
        "preOrMarkdown": "pre, .markdown",
        "hidden": _HIDDEN,
        "mirrorLine": ".cm-line",
        "mirror": _MIRROR,
        "assistantMarkdown": '[data-markdown-text-style="assistant-message"], .markdown',
        "streaming": ".result-streaming",
        "testButtons": "button[data-testid]",
        "blockElements": "p, div, li, pre, blockquote",
    },
}
