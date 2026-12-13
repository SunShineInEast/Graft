"""Synchronous DOM steps for the Gemini and ChatGPT chat composers."""


CHATGPT_EDITORS = (
    'form[data-type="unified-composer"] div[contenteditable="true"], '
    '#composer-background div[contenteditable="true"], '
    '[data-testid="composer"] div[contenteditable="true"], '
    'form div.ProseMirror[contenteditable="true"]'
)

_EDITOR = """
    const visible = element => element && element.getClientRects().length > 0 &&
        getComputedStyle(element).visibility === 'visible';
    const primary = provider.primary ? document.querySelector(provider.primary) : null;
    const candidates = [primary, ...document.querySelectorAll(provider.editor)].filter(Boolean);
    const editor = candidates.find(visible);
    const busy = Boolean(document.querySelector(provider.stop));
    const content = element => element.value ?? element.textContent ?? '';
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


FILL_COMPOSER = _EDITOR + _SET_TEXT + """
    if (!editor || busy) return {graftError: 'The composer became unavailable before inserting the prompt'};
    editor.focus();
    clearDraft();
    let inserted = false;
    try {
        inserted = document.execCommand('insertText', false, prompt);
    } catch (error) {
        // Use a native setter or plain DOM nodes, then notify the app.
    }
    if (!inserted || !content(editor).trim()) {
        setText(prompt);
        notify('insertText', prompt);
    }
    if (!content(editor).trim()) return {graftError: 'Could not fill the chat editor'};
    return true;
"""


_CLICK_SEND = """
    if (busy) return {graftError: 'A reply started before GRAFT could submit the prompt'};
    if (!editor || !content(editor).trim()) return {ready: false, reason: 'the composer is empty or unavailable'};
    const scope = editor.closest('form, input-area-v2, input-area');
    const local = scope?.querySelectorAll(provider.send);
    const sendCandidates = local?.length ? local : document.querySelectorAll(provider.send);
    const buttons = Array.from(sendCandidates).filter(visible);
    const button = buttons.find(item => !item.disabled && item.getAttribute('aria-disabled') !== 'true');
    if (button) {
        button.click();
        return {ready: true};
    }
    if (buttons.length) return {ready: false, reason: 'the send button is disabled'};
    return {ready: false, reason: 'the send button is not visible', enter: document.activeElement === editor};
"""

CLICK_SEND = _EDITOR + _CLICK_SEND
CHATGPT_CLICK_SEND = _EDITOR + """
    // Enter may have succeeded between the last status check and this fallback.
    if (busy || (editor && !content(editor).trim())) return {ready: true};
""" + _CLICK_SEND


FOCUS_COMPOSER = _EDITOR + """
    if (busy || !editor || !content(editor).trim()) return false;
    editor.focus();
    return document.activeElement === editor;
"""


def locate_chatgpt(read_response):
    return _EDITOR + _REQUIRE_READY + f"""
        editor.scrollIntoView({{block: 'center', inline: 'nearest'}});
        const bounds = editor.getBoundingClientRect();
        const left = Math.max(bounds.left, 0), right = Math.min(bounds.right, innerWidth);
        const top = Math.max(bounds.top, 0), bottom = Math.min(bounds.bottom, innerHeight);
        if (right <= left || bottom <= top) return {{ready: false, reason: 'the composer is outside the visible viewport'}};
        return {{ready: true, x: (left + right) / 2, y: (top + bottom) / 2,
                draft: Boolean(content(editor)), baseline: (() => {{{read_response}}})()}};
    """


CHATGPT_FOCUSED = _EDITOR + """
    return Boolean(editor && (document.activeElement === editor || editor.contains(document.activeElement)));
"""

CHATGPT_ENTER_STATUS = _EDITOR + """
    if (busy || (editor && !content(editor).trim())) return {ready: true};
    return {ready: false, reason: 'ChatGPT has not submitted the composer text'};
"""

UPLOAD_READY_TO_SEND = _EDITOR + """
    const button = document.querySelector(provider.send);
    return {ready: Boolean(!busy && visible(button) && !button.disabled &&
                          button.getAttribute('aria-disabled') !== 'true'), reason: 'image upload still pending'};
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
