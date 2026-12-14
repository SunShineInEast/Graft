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
