const scope = composerScope(editor);
const buttons = Array.from(scope?.querySelectorAll(provider.button) ?? []);
const disabled = button => button.disabled || button.getAttribute('aria-disabled') === 'true';
const exclude = provider.excludeSend;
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
