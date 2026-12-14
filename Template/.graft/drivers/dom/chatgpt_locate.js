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
editor.scrollIntoView({block: 'center', inline: 'nearest'});
const bounds = editor.getBoundingClientRect();
const left = Math.max(bounds.left, 0), right = Math.min(bounds.right, innerWidth);
const top = Math.max(bounds.top, 0), bottom = Math.min(bounds.bottom, innerHeight);
if (right <= left || bottom <= top) return {ready: false, reason: 'the composer is outside the visible viewport'};
delete globalThis[key];
return {ready: true, x: (left + right) / 2, y: (top + bottom) / 2,
        draft: Boolean(content(editor)), baseline: readResponse()};
