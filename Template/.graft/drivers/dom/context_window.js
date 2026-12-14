function contextWindowFull() {
    if (!provider.primary || !document.body) return false;
    // The banner can be an ordinary div, not a dialog. Skip entire message and draft
    // subtrees so a task discussing the banner cannot trigger a new conversation.
    const ignore = provider.ignoreContext;
    const text = /context\s+window\s+full|start\s+a\s+new\s+chat\s+with\s+an\s+automatic\s+summary/i;
    const nodes = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
        acceptNode(node) {
            if (node.nodeType === Node.ELEMENT_NODE) {
                if (node.matches(ignore)) return NodeFilter.FILTER_REJECT;
                // A title or summary can wrap individual words in inline elements.
                if (node.matches(provider.contextBanner) &&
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
