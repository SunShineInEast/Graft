const scope = editor?.closest(provider.scope);
const local = scope?.querySelectorAll(provider.send);
const sendCandidates = local?.length ? local : document.querySelectorAll(provider.send);
const buttons = Array.from(sendCandidates).filter(visible);
const button = buttons.find(item => !item.disabled && item.getAttribute('aria-disabled') !== 'true');
