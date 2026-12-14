const isTextarea = editor instanceof HTMLTextAreaElement;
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
    if (content(editor)) {
        if (isTextarea) {
            Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(editor, '');
        } else {
            editor.replaceChildren();
        }
    }
    editor.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'deleteContentBackward', data: null}));
}

const baseline = readResponse();
editor.focus();
clearDraft();
return {ready: true, baseline};
