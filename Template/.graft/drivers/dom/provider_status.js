function providerStatus(retry = false, diagnostics = false) {
    if (contextWindowFull()) return {issue: 'context_full', buttons: []};
    const visible = el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible';
    const label = el => (el.innerText?.trim() || el.getAttribute('aria-label') ||
                         el.getAttribute('data-testid') || '').trim().slice(0, 80);
    const user = Array.from(document.querySelectorAll(provider.lastUser)).pop();
    const current = el => !el.closest(provider.ignoreCurrent) &&
        (!user || (!user.contains(el) && (user.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)));
    const alertSelector = provider.alerts;
    const notices = Array.from(document.querySelectorAll(alertSelector)).filter(el => visible(el) &&
        !el.closest(provider.ignoreNotice) &&
        (current(el) || !el.closest(provider.messageContainer)));
    const last = Array.from(document.querySelectorAll(provider.responses)).pop();
    const body = last && current(last) ? (last.innerText || '').trim() : '';
    const shortMessage = body.length < 400 && !/@@@|<<</.test(body) ? body : '';
    const notice = notices.map(el => (el.innerText || '').slice(0, 500)).join('\n') + '\n' + shortMessage;
    const limited = /(?:hit|reached|exceeded).{0,50}(?:limit|quota)|(?:message|usage|rate|free plan) limit (?:reached|exceeded)|too many (?:requests|messages)|out of (?:free )?messages|(?:đạt|chạm|vượt quá).{0,40}(?:giới hạn|hạn mức)|hết lượt (?:miễn phí|nhắn tin)/i.test(notice);
    const network = !navigator.onLine || /network error|connection (?:lost|failed)|something went wrong|error generating|failed to (?:fetch|generate)|temporarily unavailable|lỗi mạng|mất kết nối|đã xảy ra lỗi/i.test(notice);
    const recovery = /^(retry|try again|regenerate(?: response)?|thử lại|tạo lại(?: câu trả lời)?)$/i;
    const buttons = Array.from(document.querySelectorAll(provider.buttons));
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
