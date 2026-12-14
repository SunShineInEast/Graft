const draft = editor ? content(editor) : '';
const normalizeDraft = text => text.replace(/\s+/g, ' ').trim();
