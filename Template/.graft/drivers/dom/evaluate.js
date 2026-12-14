((provider, prompt, action) => {
    if (location.protocol !== 'https:' || !provider.hosts.includes(location.hostname))
        return {graftError: 'The CDP tab navigated away from the configured provider'};
    return action(provider, prompt);
})
