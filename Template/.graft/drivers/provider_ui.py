"""Read current provider notices without treating prompt or code text as UI."""

CHATGPT_CONTEXT = r"""
    function contextWindowFull() {
        if (!provider.primary || !document.body) return false;
        // The banner can be an ordinary div, not a dialog. Skip entire message and draft
        // subtrees so a task discussing the banner cannot trigger a new conversation.
        const ignore = provider.users + ', ' + provider.responses +
            ', [data-turn], user-query, pre, code, textarea, [contenteditable], #prompt-textarea,' +
            ' script, style, noscript, [hidden], [aria-hidden="true"], [data-ad], nav';
        const text = /context\s+window\s+full|start\s+a\s+new\s+chat\s+with\s+an\s+automatic\s+summary/i;
        const nodes = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
            acceptNode(node) {
                if (node.nodeType === Node.ELEMENT_NODE) {
                    if (node.matches(ignore)) return NodeFilter.FILTER_REJECT;
                    // A title or summary can wrap individual words in inline elements.
                    if (node.matches('dialog, [role="dialog"], [role="alert"], [role="heading"], h1, h2, h3') &&
                        !node.querySelector(ignore) && text.test(node.innerText)) return NodeFilter.FILTER_ACCEPT;
                    return NodeFilter.FILTER_SKIP;
                }
                return text.test(node.nodeValue) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
            }
        });
        while (nodes.nextNode()) {
            const node = nodes.currentNode;
            const element = node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
            if (element.getClientRects().length && getComputedStyle(element).visibility === 'visible') return true;
        }
        return false;
    }
"""

CONTEXT_GUARD = CHATGPT_CONTEXT + "if (contextWindowFull()) return {issue: 'context_full'};\n"

UI_STATUS = CHATGPT_CONTEXT + r"""
    function providerStatus(retry = false, diagnostics = false) {
        if (contextWindowFull()) return {issue: 'context_full', buttons: []};
        const visible = el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible';
        const label = el => (el.innerText?.trim() || el.getAttribute('aria-label') ||
                             el.getAttribute('data-testid') || '').trim().slice(0, 80);
        const user = Array.from(document.querySelectorAll(
            '[data-message-author-role="user"], [data-user-message-bubble], user-query, [data-turn="user"]')).pop();
        const current = el => !el.closest('pre, code, [data-ad], [data-testid="ad"], [role="complementary"]') &&
            (!user || (!user.contains(el) && (user.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)));
        const alertSelector = '[role="alert"], [role="status"], [role="dialog"], [data-testid*="error"], ' +
            '[data-testid*="limit"], [data-testid*="banner"], .error-message, .mat-mdc-snack-bar-label, ' +
            'error-message, [class*="limit-banner"], [class*="usage-limit"]';
        const notices = Array.from(document.querySelectorAll(alertSelector)).filter(el => visible(el) &&
            !el.closest('pre, code, user-query, [data-message-author-role="user"], [data-user-message-bubble]') &&
            (current(el) || !el.closest('article, model-response')));
        const last = Array.from(document.querySelectorAll(provider.responses)).pop();
        const body = last && current(last) ? (last.innerText || '').trim() : '';
        const shortMessage = body.length < 400 && !/@@@|<<</.test(body) ? body : '';
        const notice = notices.map(el => (el.innerText || '').slice(0, 500)).join('\n') + '\n' + shortMessage;
        const limited = /(?:hit|reached|exceeded).{0,50}(?:limit|quota)|(?:message|usage|rate|free plan) limit (?:reached|exceeded)|too many (?:requests|messages)|out of (?:free )?messages|(?:đạt|chạm|vượt quá).{0,40}(?:giới hạn|hạn mức)|hết lượt (?:miễn phí|nhắn tin)/i.test(notice);
        const network = !navigator.onLine || /network error|connection (?:lost|failed)|something went wrong|error generating|failed to (?:fetch|generate)|temporarily unavailable|lỗi mạng|mất kết nối|đã xảy ra lỗi/i.test(notice);
        const recovery = /^(retry|try again|regenerate(?: response)?|thử lại|tạo lại(?: câu trả lời)?)$/i;
        const buttons = Array.from(document.querySelectorAll('button, [role="button"]'));
        const button = buttons.find(el => (current(el) || notices.some(n => n.contains(el))) &&
            recovery.test(label(el)) && visible(el) &&
            (network || notices.some(n => n.contains(el)) || (!body && user) || recovery.test(body)));
        const busy = Array.from(document.querySelectorAll(provider.stop)).some(visible);
        const issue = limited ? 'rate_limited' : busy ? '' :
            network ? 'network_error' : button ? 'regenerate_needed' : '';
        if (retry && !limited && !busy && button && !button.disabled && button.getAttribute('aria-disabled') !== 'true')
            button.click();
        return {issue, buttons: diagnostics ? buttons.filter(visible).map(label).filter(Boolean).slice(-30) : []};
    }
"""

READ_UI = UI_STATUS + "return providerStatus(false, true);"
RETRY_UI = UI_STATUS + "return providerStatus(true);"
