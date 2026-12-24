const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../static/js/goods_settings.js'), 'utf8');
const tick = () => new Promise(setImmediate);

function field() {
    return {value: '', children: [], replaceChildren() { this.children = []; },
        append(item) { this.children.push(item); }, setAttribute(key, value) { this[key] = value; }};
}

function panel(key) {
    const fields = {};
    return {dataset: {goodsList:key}, querySelector: selector => fields[selector] ??= field()};
}

test('미리보기가 저장보다 먼저 나오고 늦은 응답은 현재 변경을 덮지 않는다', async () => {
    const words = panel('words'), exceptions = panel('exceptions'), status = field();
    const document = {getElementById: () => status, querySelectorAll: () => [words, exceptions],
        createElement: field};
    const calls = [];
    let reply;
    const response = data => ({ok:true, json:async () => data});
    async function fetch(url, options) {
        const data = options.body && JSON.parse(options.body);
        calls.push({url, data});
        if (data?.word === '늦음') return new Promise(resolve => { reply = resolve; });
        if (url.endsWith('/preview')) return response({
            hidden: 1, restored: 0, count: 1, examples: ['<img onerror=alert(1)>']});
        return response({words: data ? ['구매', data.word] : ['구매'], exceptions:['교육']});
    }
    new Function('document', 'fetch', 'setTimeout', source)(document, fetch, fn => fn());
    await tick();
    const input = words.querySelector('input');
    input.value = '늦음';
    input.oninput();
    input.value = '청소';
    input.oninput();
    await tick();
    reply(response({hidden:99, count:99, examples:[]}));
    await tick();
    assert.equal(words.querySelector('[data-result]').textContent, '이 낱말로 지금 1건이 빠집니다.');
    assert.equal(words.querySelector('[data-examples]').children[0].textContent, '<img onerror=alert(1)>');
    assert.equal(calls.at(-1).url, '/api/settings/goods/preview');
    words.querySelector('form').onsubmit({preventDefault(){}});
    await tick();
    assert.deepEqual(calls.at(-1).data, {list:'words', action:'add', word:'청소'});
    assert.equal(calls.at(-1).url, '/api/settings/goods');
    words.querySelector('[data-words]').children[1].onclick();
    await tick();
    assert.equal(calls.at(-1).data.action, 'remove');
    assert.equal(words.querySelector('[data-save]').hidden, false);
    exceptions.querySelector('[data-reset]').onclick();
    await tick();
    assert.equal(calls.at(-1).data.list, 'exceptions');
    assert.equal(calls.at(-1).data.action, 'reset');
    assert.equal(words.querySelector('[data-preview]').hidden, true);
});
