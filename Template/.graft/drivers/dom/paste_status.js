if (!editor) return 'unavailable';
const current = normalizeDraft(draft);
if (current === normalizeDraft(prompt)) return 'verified';
return current ? 'changed' : 'empty';
