(selector => document.readyState !== 'loading' &&
    Array.from(document.querySelectorAll(selector)).some(element =>
        element.getClientRects().length && getComputedStyle(element).visibility === 'visible'))
