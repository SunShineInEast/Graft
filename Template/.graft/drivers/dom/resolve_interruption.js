const current = interruption();
if (!current?.button || current.kind !== prompt || current.button.disabled ||
    current.button.getAttribute('aria-disabled') === 'true') return false;
current.button.click();
return true;
