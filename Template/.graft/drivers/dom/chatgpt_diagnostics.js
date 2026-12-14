return buttons.map(button => ({id: button.id, testId: button.getAttribute('data-testid'),
    label: button.getAttribute('aria-label'), title: button.getAttribute('title'),
    visible: Boolean(visible(button)), disabled: disabled(button)}));
