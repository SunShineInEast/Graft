if (busy || !editor || !content(editor).trim()) return false;
editor.focus();
return document.activeElement === editor;
