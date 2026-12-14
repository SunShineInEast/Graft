const replies = document.querySelectorAll(provider.responses);
const last = replies[replies.length - 1];
const body = last?.querySelector(provider.body) || last;
function render(node) {
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue;
    if (node.nodeType !== Node.ELEMENT_NODE || node.matches(provider.skip)) return '';
    if (node.matches(provider.breakLine)) return '\n';
    if (node.matches(provider.pre)) return '\n' + (node.querySelector(provider.code) || node).textContent + '\n';
    const text = Array.from(node.childNodes, render).join('');
    return node.matches(provider.blocks) ? text + '\n' : text;
}
return {count: replies.length, text: body ? render(body).trimEnd() : '',
        busy: Boolean(document.querySelector(provider.stop))};
