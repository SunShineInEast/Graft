function interruption() {
    const buttons = Array.from(document.querySelectorAll(provider.buttons))
        .filter(button => button.getClientRects().length && getComputedStyle(button).visibility === 'visible');
    const label = button => [button.innerText, button.getAttribute('aria-label'),
        button.getAttribute('data-testid')].filter(Boolean).join(' ').trim();
    const continueButton = buttons.find(button =>
        /continue generating|continue-generating|tiếp tục tạo/i.test(label(button)));
    if (continueButton) return {kind: 'continue', button: continueButton};
    const choice = buttons.find(button => /prefer (this )?response|choose (this )?response|select (this )?response|response [ab12]|thích phản hồi này/i.test(label(button)));
    if (choice && /which response do you prefer|bạn thích phản hồi nào/i.test(document.body?.textContent ?? '')) {
        return {kind: 'comparison', button: choice};
    }
    return null;
}
