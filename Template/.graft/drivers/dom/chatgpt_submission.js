const users = document.querySelectorAll(provider.users);
const assistants = document.querySelectorAll(provider.responses);
function hasNewMessage(messages, count, id) {
    const lastId = messages[messages.length - 1]?.getAttribute('data-message-id');
    return messages.length > count || Boolean(lastId && lastId !== id);
}
const started = busy || hasNewMessage(assistants, prompt.count, prompt.assistantId);
const submitted = started || (prompt.allowEmpty !== false && editor && !content(editor).trim()) ||
    hasNewMessage(users, prompt.userCount, prompt.userId);
