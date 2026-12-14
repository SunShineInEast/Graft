for (const selector of provider.upload) {
    const button = document.querySelector(selector);
    if (button && !button.disabled) { button.click(); break; }
}
return true;
