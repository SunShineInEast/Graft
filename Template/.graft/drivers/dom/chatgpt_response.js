const replies = Array.from(document.querySelectorAll(provider.responses));
const users = document.querySelectorAll(provider.users);
const turnSelector = provider.turn;
const userSelector = provider.userTurn;
const codeSelector = provider.codeBlock;
const main = document.querySelector(provider.main);
const articles = Array.from(document.querySelectorAll(provider.article))
    .filter(article => article.matches(turnSelector) || main?.contains(article));
const pres = Array.from((main ?? document).querySelectorAll(codeSelector));
const user = users[users.length - 1] ?? Array.from(document.querySelectorAll(userSelector)).pop();
const newConversation = prompt?.baselinePath === '/' && /^\/c\/[^/]+\/?$/.test(location.pathname);
const baselineCount = newConversation ? 0 : (prompt?.baselineCount ?? 0);
const normalize = text => text.replace(/\r\n?/g, '\n');
const actionControls = provider.controls;
const adSelector = provider.ads;
const adLabel = /^(Ad|This might also interest you\.)$/i;
function isAdOnly(reply) {
    if (reply.closest(adSelector)) return true;
    if (reply.matches(provider.aside) &&
        Array.from(reply.querySelectorAll(provider.labels)).some(label =>
            !label.childElementCount && !label.closest(provider.preOrCode) && adLabel.test(label.textContent.trim()))) return true;
    const firstLine = normalize(reply.innerText ?? reply.textContent).trimStart().split('\n', 1)[0];
    return adLabel.test(firstLine.trim());
}
const turnId = node => node?.getAttribute('data-message-id') ?? node?.getAttribute('data-content-search-unit-key') ??
    node?.querySelector(provider.responseBody)?.getAttribute('data-response-body') ??
    node?.closest(provider.acceptedPrompt)?.getAttribute('data-accepted-prompt-id') ??
    node?.closest(turnSelector)?.getAttribute('data-testid') ?? '';
const userTurn = user?.closest(provider.article) ?? user;
const newUser = Boolean(user && (newConversation || users.length > (prompt?.baselineUserCount ?? 0) ||
    (turnId(user) && turnId(user) !== prompt?.baselineUserId)));
const afterUser = reply => !userTurn || (!userTurn.contains(reply) &&
    Boolean(userTurn.compareDocumentPosition(reply) & Node.DOCUMENT_POSITION_FOLLOWING));
const visible = node => node.getClientRects().length && getComputedStyle(node).visibility === 'visible';
function isReply(node) {
    const article = node.closest(provider.replyContainer);
    if (!visible(node) || !afterUser(node) || node.closest(userSelector) || node.querySelector(userSelector) ||
        isAdOnly(node) || (article && article !== node && isAdOnly(article))) return false;
    // During hydration the prompt bubble may briefly have no role attribute.
    const text = (article?.textContent ?? node.textContent ?? '').replace(/\s+/g, ' ');
    return !prompt?.promptSample || !text.includes(prompt.promptSample);
}
const assistantIndex = replies.findLastIndex((reply, index) => {
    const changed = replies.length === baselineCount && index === replies.length - 1 && prompt?.baselineAssistantId &&
        turnId(reply) && turnId(reply) !== prompt.baselineAssistantId;
    return (index >= baselineCount || newUser || changed) && isReply(reply);
});
let articleIndex = assistantIndex < 0 ? articles.findLastIndex((article, index) =>
    (newUser || index >= (newConversation ? 0 : prompt?.baselineArticleCount ?? 0)) && isReply(article)) : -1;
const preIndex = assistantIndex < 0 ? pres.findLastIndex((pre, index) =>
    (newUser || index >= (newConversation ? 0 : prompt?.baselinePreCount ?? 0)) && isReply(pre)) : -1;
if (articleIndex >= 0 && preIndex >= 0 && !articles[articleIndex].matches(turnSelector) &&
    !articles[articleIndex].querySelector(codeSelector + ', ' + provider.markdown)) articleIndex = -1;
const candidate = replies[assistantIndex] ?? articles[articleIndex] ?? pres[preIndex];
const last = candidate ?? (prompt?.debug ? replies.findLast(reply => !isAdOnly(reply)) : null);
const adNodes = new Set(last?.querySelectorAll(adSelector) ?? []);
for (const label of last?.querySelectorAll(provider.labels) ?? []) {
    if (label.childElementCount || label.closest(provider.preOrCode) || !adLabel.test(label.textContent.trim())) continue;
    const aside = label.closest(provider.aside);
    const card = aside ?? label.parentElement;
    adNodes.add(card && card !== last && !card.matches(provider.markdown) && (aside || !card.querySelector(provider.preOrMarkdown))
        ? card : label);
}
const hiddenLayer = provider.hidden;
const uiLabel = /^(Plain text|text|Copy|Copy code|Wrap)$/i;
const blocks = new Map();

function displayText(node, extractPre = false) {
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue;
    if (node.nodeType !== Node.ELEMENT_NODE || adNodes.has(node) ||
        node.matches(actionControls + ', ' + hiddenLayer)) return '';
    if (node.childElementCount === 0 && uiLabel.test(node.textContent.trim())) return '';
    if (node.matches(provider.breakLine)) return '\n';
    if (extractPre && blocks.has(node)) return blocks.get(node).text;
    const descendants = actionControls + ', ' + hiddenLayer + (extractPre ? ', ' + codeSelector : '');
    if (!node.querySelector(descendants) && !Array.from(adNodes).some(ad => node.contains(ad)))
        return node.innerText ?? node.textContent ?? '';
    return Array.from(node.childNodes, child => {
        const text = displayText(child, extractPre);
        return text && child.nodeType === Node.ELEMENT_NODE && child.matches(provider.blockElements)
            ? text + '\n' : text;
    }).join('');
}
function mirrorText(mirror) {
    if (!mirror) return '';
    const lines = Array.from(mirror.querySelectorAll(provider.mirrorLine))
        .filter(line => !line.closest(hiddenLayer)).map(line => line.textContent);
    return normalize(lines.length ? lines.join('\n') : (mirror.innerText ?? mirror.textContent));
}
function cleanBlock(text) {
    const lines = text.replace(/^(?:[ \t]*(?:Plain text|text|Copy code|Copy|Wrap))+[ \t]*(?=@@@|<<<)/i, '').split('\n');
    const first = lines.findIndex(line => line.trim());
    let start = first;
    while (start >= 0 && start < lines.length && uiLabel.test(lines[start].trim())) start++;
    const last = lines.findLastIndex(line => line.trim());
    let end = last;
    while (end >= start && end >= 0 && uiLabel.test(lines[end].trim())) end--;
    if (end >= 0 && end < last && /(?:@@@|>>>|\x60{3,4})$/.test(lines[end].trim())) {
        lines.splice(end + 1, last - end);
    }
    return lines.slice(start > first ? start : 0).join('\n');
}
const raw = {pre_code: [], cm_content: [], pre: []};
const codeBlocks = last?.matches(codeSelector) ? [last] : last?.querySelectorAll(codeSelector) ?? [];
for (const block of codeBlocks) {
    if (!block.getClientRects().length || block.closest(hiddenLayer) ||
        Array.from(adNodes).some(ad => ad.contains(block))) continue;
    // A single widget may nest pre, a source div and a CodeMirror view.
    if (block !== last && block.parentElement?.closest(codeSelector)) continue;
    const mirror = block.matches(provider.mirror) ? block : Array.from(block.querySelectorAll(provider.mirror))
        .find(node => !node.closest(hiddenLayer));
    const cm = mirrorText(mirror);
    const code = normalize(block.querySelector(provider.code)?.textContent ?? '');
    const plain = !mirror && !code.trim() ? normalize(displayText(block)) : '';
    if (prompt?.debug) {
        if (code) raw.pre_code.push(code);
        if (cm) raw.cm_content.push(cm);
        if (block.matches(provider.pre)) raw.pre.push(normalize(block.innerText ?? block.textContent));
    }
    // An empty CodeMirror widget may still have a hidden copy of an older value.
    blocks.set(block, {text: cleanBlock(mirror ? cm : (code.trim() ? code : plain))});
}
const markdown = Array.from(last?.querySelectorAll(provider.assistantMarkdown) ?? [])
    .find(node => !Array.from(adNodes).some(ad => ad.contains(node))) ?? last;
const assistantTurn = last?.closest(turnSelector) ?? last;
const extracted = Array.from(blocks.values());
const editor = document.querySelector(provider.primary) ?? document.querySelector(provider.editor);
const idleSelector = provider.idle;
const idleButton = Array.from(document.querySelectorAll(idleSelector)).find(visible);
const scope = composerScope(editor) ?? document.querySelector(provider.scope) ??
    idleButton?.closest(provider.form) ?? idleButton?.parentElement;
const composerIdle = Array.from(scope?.querySelectorAll(idleSelector) ?? []).some(visible);
const stopVisible = Array.from(document.querySelectorAll(provider.stop)).some(button => visible(button) &&
    (!composerIdle || !scope || scope.contains(button) || button.matches(provider.stopButton)));
const result = {url: location.href, path: location.pathname, count: replies.length, userCount: users.length,
        articleCount: articles.length, preCount: pres.length, assistantIndex, assistantId: turnId(last), userId: turnId(user),
        candidateSource: assistantIndex >= 0 ? 'assistant' : articleIndex >= 0 ? 'article' : preIndex >= 0 ? 'pre' : '',
        candidateIndex: assistantIndex >= 0 ? assistantIndex : articleIndex >= 0 ? articleIndex : preIndex,
        composerIdle,
        text: markdown ? normalize(displayText(markdown, true)) : '', code: extracted.map(block => block.text).join('\n'),
        interruption: interruption()?.kind ?? '',
        busy: stopVisible,
        streaming: Boolean(last?.closest(provider.streaming) || assistantTurn?.querySelector(provider.streaming))};
if (prompt?.debug) {
    const allPres = document.querySelectorAll(provider.pre);
    const lastPre = allPres[allPres.length - 1];
    const allArticles = document.querySelectorAll(provider.article);
    const lastArticle = allArticles[allArticles.length - 1] ?? lastPre?.parentElement;
    result.document_title = document.title;
    result.article_count = allArticles.length;
    result.pre_count = allPres.length;
    result.visible_buttons = Array.from(document.querySelectorAll(provider.button)).filter(visible).map(button =>
        ({tag: button.tagName.toLowerCase(), testid: button.getAttribute('data-testid'),
            ariaLabel: button.getAttribute('aria-label')}));
    result.last_pre = normalize(lastPre?.innerText ?? lastPre?.textContent ?? '');
    result.last_article_outer_html = Array.from(lastArticle?.outerHTML ?? '').slice(0, 4000).join('');
    result.composer_button_test_ids = Array.from(scope?.querySelectorAll(provider.testButtons) ?? [])
        .filter(visible).map(button => button.getAttribute('data-testid'));
    result.assistant_outer_html = Array.from(assistantTurn?.outerHTML ?? '').slice(0, 4000).join('');
    for (const [source, values] of Object.entries(raw)) result[source] = values.join('\n');
    result.assistant_raw = normalize(last?.textContent ?? '');
}
return result;
