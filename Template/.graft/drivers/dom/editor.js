const visible = element => element && element.getClientRects().length > 0 &&
    getComputedStyle(element).visibility === 'visible';
const primary = provider.primary ? Array.from(document.querySelectorAll(provider.primary)).find(visible) : null;
const active = provider.primary && document.activeElement?.closest(provider.editable);
const candidates = [primary, active, ...document.querySelectorAll(provider.editor)].filter(Boolean);
const editor = candidates.find(visible);
const busy = Boolean(document.querySelector(provider.stop));
const content = element => element instanceof HTMLTextAreaElement ? element.value :
    (element.innerText?.trim() ? element.innerText : element.textContent || element.value || '');
