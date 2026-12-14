function composerScope(editor) {
    const container = editor?.closest(provider.form) ??
        editor?.closest(provider.scope);
    if (container) return container;
    const selector = provider.send.join(', ');
    let nearest;
    for (let parent = editor?.parentElement; parent && !parent.matches(provider.scopeBoundary);
         parent = parent.parentElement) {
        if (parent.querySelector(selector)) return parent;
        if (!nearest && parent.querySelector(provider.button)) nearest = parent;
    }
    return nearest ?? editor?.parentElement;
}
