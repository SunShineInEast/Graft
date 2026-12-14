"""Synchronous DOM steps for the Gemini and ChatGPT chat composers."""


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

_EDITOR = """
    const visible = element => element && element.getClientRects().length > 0 &&
        getComputedStyle(element).visibility === 'visible';
    const primary = provider.primary ? Array.from(document.querySelectorAll(provider.primary)).find(visible) : null;
    const active = provider.primary && document.activeElement?.closest('[contenteditable="true"]');
    const candidates = [primary, active, ...document.querySelectorAll(provider.editor)].filter(Boolean);
    const editor = candidates.find(visible);
    const busy = Boolean(document.querySelector(provider.stop));
    const content = element => element instanceof HTMLTextAreaElement ? element.value :
        (element.innerText?.trim() ? element.innerText : element.textContent || element.value || '');
"""

_SET_TEXT = """
    const isTextarea = editor instanceof HTMLTextAreaElement;
    function setText(text) {
        if (isTextarea) {
            Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(editor, text);
        } else if (!text) {
            editor.replaceChildren();
        } else {
            const lines = text.split(/\\r\\n|\\r|\\n/).map(line => {
                const paragraph = document.createElement('p');
                if (line) paragraph.textContent = line;
                else paragraph.append(document.createElement('br'));
                return paragraph;
            });
            editor.replaceChildren(...lines);
        }
    }
    const notify = (inputType, data = null) =>
        editor.dispatchEvent(new InputEvent('input', {bubbles: true, inputType, data}));
    function clearDraft() {
        if (!content(editor)) return;
        // Prefer native deletion so rich editors update their internal document too.
        try {
            if (isTextarea) editor.select();
            else {
                const range = document.createRange();
                range.selectNodeContents(editor);
                const selection = getSelection();
                selection.removeAllRanges();
                selection.addRange(range);
            }
            document.execCommand('delete');
        } catch (error) {
            // DOM assignment below also supports composers without execCommand.
        }
        if (content(editor)) setText('');
        notify('deleteContentBackward');
    }
"""

_REQUIRE_READY = """
    if (busy) return {ready: false, reason: 'a reply is still generating'};
    if (!editor) return {ready: false, reason: candidates.length ?
        'the composer input is hidden' : 'no composer input was found'};
"""


def prepare_composer(read_response):
    return _EDITOR + _REQUIRE_READY + _SET_TEXT + f"""
        const baseline = (() => {{{read_response}}})();
        editor.focus();
        clearDraft();
        return {{ready: true, baseline}};
    """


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


_GEMINI_BUTTONS = """
    const scope = editor?.closest('form, input-area-v2, input-area');
    const local = scope?.querySelectorAll(provider.send);
    const sendCandidates = local?.length ? local : document.querySelectorAll(provider.send);
    const buttons = Array.from(sendCandidates).filter(visible);
    const button = buttons.find(item => !item.disabled && item.getAttribute('aria-disabled') !== 'true');
"""

_CLICK_SEND = _GEMINI_BUTTONS + """
    if (busy) return {graftError: 'A reply started before GRAFT could submit the prompt'};
    if (!editor || !content(editor).trim()) return {ready: false, reason: 'the composer is empty or unavailable'};
    if (button) {
        button.click();
        return {ready: true};
    }
    if (buttons.length) return {ready: false, reason: 'the send button is disabled'};
    return {ready: false, reason: 'the send button is not visible', enter: document.activeElement === editor};
"""

CLICK_SEND = _EDITOR + _CLICK_SEND


FOCUS_COMPOSER = _EDITOR + """
    if (busy || !editor || !content(editor).trim()) return false;
    editor.focus();
    return document.activeElement === editor;
"""


_CHATGPT_SETTLEMENT = """
    const key = Symbol.for('graft.chatgpt.composer');
    if (document.readyState !== 'complete' || busy || !editor) {
        delete globalThis[key];
        const reason = document.readyState !== 'complete' ? 'the page is still loading' :
            busy ? 'a reply is still generating' : 'no visible composer';
        return {ready: false, reason};
    }
    if (prompt !== true || globalThis[key] !== editor) {
        globalThis[key] = editor;
        return {ready: false, reason: 'the React composer has not settled'};
    }
"""


def locate_chatgpt(read_response):
    return _EDITOR + _CHATGPT_SETTLEMENT + f"""
        editor.scrollIntoView({{block: 'center', inline: 'nearest'}});
        const bounds = editor.getBoundingClientRect();
        const left = Math.max(bounds.left, 0), right = Math.min(bounds.right, innerWidth);
        const top = Math.max(bounds.top, 0), bottom = Math.min(bounds.bottom, innerHeight);
        if (right <= left || bottom <= top) return {{ready: false, reason: 'the composer is outside the visible viewport'}};
        delete globalThis[key];
        return {{ready: true, x: (left + right) / 2, y: (top + bottom) / 2,
                draft: Boolean(content(editor)), baseline: (() => {{{read_response}}})()}};
    """


CHATGPT_FOCUSED = _EDITOR + """
    return Boolean(editor && (document.activeElement === editor || editor.contains(document.activeElement)));
"""

_CHATGPT_DRAFT = """
    const draft = editor ? content(editor) : '';
    const normalizeDraft = text => text.replace(/\\s+/g, ' ').trim();
"""

PASTE_STATUS = _EDITOR + _CHATGPT_DRAFT + """
    if (!editor) return 'unavailable';
    const current = normalizeDraft(draft);
    if (current === normalizeDraft(prompt)) return 'verified';
    return current ? 'changed' : 'empty';
"""

CHATGPT_COMPOSER_SCOPE = """
    function composerScope(editor) {
        const container = editor?.closest('form') ??
            editor?.closest('[data-testid="composer"], [data-type="unified-composer"]');
        if (container) return container;
        const selector = provider.send.join(', ');
        let nearest;
        for (let parent = editor?.parentElement; parent && !parent.matches('main, [role="main"], body');
             parent = parent.parentElement) {
            if (parent.querySelector(selector)) return parent;
            if (!nearest && parent.querySelector('button')) nearest = parent;
        }
        return nearest ?? editor?.parentElement;
    }
"""

_CHATGPT_BUTTONS = CHATGPT_COMPOSER_SCOPE + """
    const scope = composerScope(editor);
    const buttons = Array.from(scope?.querySelectorAll('button') ?? []);
    const disabled = button => button.disabled || button.getAttribute('aria-disabled') === 'true';
    const exclude = '[data-testid="composer-speech-button"], [data-testid="composer-plus-btn"], ' +
        '[aria-label*="Voice" i], [aria-label*="Dictate" i], [aria-label*="Add" i], ' +
        '[aria-label*="Attach" i], [aria-haspopup="menu"]';
    const usable = button => visible(button) && !disabled(button) && !button.matches(exclude);
    const named = provider.send.flatMap(selector => Array.from(scope?.querySelectorAll(selector) ?? []));
    const namedButton = named.find(usable);
    function findSendButton() {
        // A visible named button may still be loading; do not mistake another control for Send.
        if (namedButton || named.some(visible) || !scope) return namedButton;
        const bounds = scope.getBoundingClientRect();
        const center = (bounds.left + bounds.right) / 2;
        return buttons.filter(button => {
            if (!usable(button)) return false;
            const rect = button.getBoundingClientRect();
            return (rect.left + rect.right) / 2 >= center;
        }).pop();
    }
"""

CHATGPT_END = _EDITOR + """
    if (!editor || busy) return false;
    editor.focus();
    if (editor instanceof HTMLTextAreaElement) {
        editor.setSelectionRange(editor.value.length, editor.value.length);
    } else {
        const selection = window.getSelection();
        const range = document.createRange();
        range.selectNodeContents(editor);
        range.collapse(false);
        selection.removeAllRanges();
        selection.addRange(range);
    }
    return document.activeElement === editor || editor.contains(document.activeElement);
"""


def insertion_status(provider):
    """Inspect without clicking. A lost CDP acknowledgement may follow a successful edit."""
    if provider == "chatgpt":
        return _EDITOR + _CHATGPT_DRAFT + _CHATGPT_BUTTONS + """
            const send = namedButton || named.find(visible);
            return {ready: Boolean(namedButton) && !busy, draft,
                    innerText: editor?.innerText || '', value: editor?.value || '',
                    sendDisabled: send ? disabled(send) : null};
        """
    buttons = _GEMINI_BUTTONS
    return _EDITOR + _CHATGPT_DRAFT + _REQUIRE_READY + buttons + """
        return {ready: Boolean(button), draft};
    """


_CHATGPT_SUBMISSION = """
    const users = document.querySelectorAll(provider.users);
    const assistants = document.querySelectorAll(provider.responses);
    function hasNewMessage(messages, count, id) {
        const lastId = messages[messages.length - 1]?.getAttribute('data-message-id');
        return messages.length > count || Boolean(lastId && lastId !== id);
    }
    const started = busy || hasNewMessage(assistants, prompt.count, prompt.assistantId);
    const submitted = started || (prompt.allowEmpty !== false && editor && !content(editor).trim()) ||
        hasNewMessage(users, prompt.userCount, prompt.userId);
"""

CHATGPT_POST_SEND = _EDITOR + _CHATGPT_SUBMISSION + """
    return {ready: Boolean(submitted), started};
"""

CHATGPT_SEND = _EDITOR + _CHATGPT_DRAFT + _CHATGPT_SUBMISSION + _CHATGPT_BUTTONS + """
    if (submitted) return {state: 'submitted', started};
    if (!editor || !draft.trim()) return {state: 'unavailable'};
    if (prompt.mode && normalizeDraft(draft) !== normalizeDraft(prompt.draft) &&
        normalizeDraft(draft) !== normalizeDraft(prompt.expected)) return {state: 'draft-changed'};
    const button = findSendButton();
    function focusInput() {
        editor.focus();
        const focused = document.activeElement === editor || editor.contains(document.activeElement);
        return {state: focused ? 'focused' : 'unavailable'};
    }
    if (prompt.mode && (prompt.mode === 'enter' || !button)) return focusInput();
    if (!button) return {state: 'unavailable'};
    if (prompt.mode === 'dom') {
        button.click();
        return {state: 'clicked'};
    }
    button.scrollIntoView({block: 'nearest', inline: 'nearest'});
    const bounds = button.getBoundingClientRect();
    const left = Math.max(bounds.left, 0), right = Math.min(bounds.right, innerWidth);
    const top = Math.max(bounds.top, 0), bottom = Math.min(bounds.bottom, innerHeight);
    if (right <= left || bottom <= top) return prompt.mode ? focusInput() : {state: 'unavailable'};
    return {state: 'ready', x: (left + right) / 2, y: (top + bottom) / 2};
"""

CHATGPT_BUTTON_DIAGNOSTICS = _EDITOR + _CHATGPT_BUTTONS + """
    return buttons.map(button => ({id: button.id, testId: button.getAttribute('data-testid'),
        label: button.getAttribute('aria-label'), title: button.getAttribute('title'),
        visible: Boolean(visible(button)), disabled: disabled(button)}));
"""

UPLOAD_READY_TO_SEND = _EDITOR + _CHATGPT_BUTTONS + """
    return {ready: Boolean(!busy && namedButton), reason: 'image upload still pending'};
"""

OPEN_UPLOAD = """
    const options = provider.hosts.includes('chatgpt.com')
        ? ['[data-testid="composer-plus-btn"]', 'button[aria-label*="Attach" i]']
        : ['button[aria-label*="Upload" i]', 'button[aria-label*="Tải lên" i]', 'button.upload-card-button'];
    for (const selector of options) {
        const button = document.querySelector(selector);
        if (button && !button.disabled) { button.click(); break; }
    }
    return true;
"""
