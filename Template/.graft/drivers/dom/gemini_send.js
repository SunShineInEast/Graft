if (busy) return {graftError: 'A reply started before GRAFT could submit the prompt'};
if (!editor || !content(editor).trim()) return {ready: false, reason: 'the composer is empty or unavailable'};
if (button) {
    button.click();
    return {ready: true};
}
if (buttons.length) return {ready: false, reason: 'the send button is disabled'};
return {ready: false, reason: 'the send button is not visible'};
