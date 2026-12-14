(url => {
    const target = new URL(url);
    return document.readyState === 'complete' && location.origin === target.origin &&
        location.pathname.replace(/\/$/, '') === target.pathname.replace(/\/$/, '');
})
