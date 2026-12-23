const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const read = name => fs.readFileSync(path.join(__dirname, '..', name), 'utf8');
const html = read('templates/detail.html');
const script = read('static/js/detail.js');
const tick = () => new Promise(setImmediate);

function detail(hash = '', reasons = []) {
    const ready = [], scrolls = [], writes = [];
    const related = Promise.withResolvers();
    const box = {hidden: true, classList: {toggle(){}}, querySelectorAll: () => [],
        addEventListener(name, fn) { this[name] = fn; }};
    const button = {classList: {toggle(){}}, setAttribute(){}, getBoundingClientRect: () => ({top: 500})};
    const elements = {'memos-list': {}, 'review-btn': button, 'reason-chips': box};
    if (html.includes('id="memos"')) {
        elements.memos = {scrollIntoView(options) { scrolls.push(options.block); }};
    }
    const document = {
        getElementById: id => elements[id], querySelector: () => null,
        addEventListener(name, fn) { if (name === 'DOMContentLoaded') ready.push(fn); }
    };
    const options = [
        {code:'eligible', group:'eligible', label:'자격 가능'},
        {code:'pass_staff', group:'pass', label:'인력·일정이 안 맞음'},
        {code:'size', group:'ineligible', label:'규모 제한'}
    ];
    async function fetch(url, init) {
        if (url.endsWith('/related')) return {json: () => related.promise};
        if (url.endsWith('/memos')) return {json: async () => [{id:2, content:'회의 의견'}]};
        if (url.endsWith('/options')) return {ok:true, json:async () => ({options})};
        if (url.endsWith('/reasons')) {
            if (init?.method === 'PUT') {
                writes.push(JSON.parse(init.body).reasons);
                reasons = [...writes.at(-1), 'eligible'];
            }
            return {ok:true, json:async () => ({reasons})};
        }
        return {json:async () => []};
    }
    const location = {hash};
    const env = {DETAIL: {tenderId: 8}, document, location, window: {location},
        fetch, requestAnimationFrame: fn => fn()};
    vm.runInNewContext(script, env);
    ready.forEach(fn => fn());
    const click = dataset => box.click({stopPropagation(){}, target: {
        closest: selector => selector === '[data-' + Object.keys(dataset)[0] + ']' ? {dataset} : null
    }});
    return {env, related, scrolls, writes, elements, box, button, click};
}

test('의견 보기로 들어오면 메모와 위쪽 연관 공고를 그린 뒤 공유 메모로 한 번 이동한다', async () => {
    const ui = detail('#memos');
    await tick();
    assert.match(ui.elements['memos-list'].innerHTML, /회의 의견/);
    assert.deepEqual(ui.scrolls, []);
    ui.related.resolve([]);
    await tick();
    assert.deepEqual(ui.scrolls, ['start']);
    await ui.env.loadMemos();
    await tick();
    assert.deepEqual(ui.scrolls, ['start']);
});

test('일반 상세 진입과 다른 앵커, 로딩 중 바꾼 앵커에서는 메모로 이동하지 않는다', async () => {
    for (const hash of ['', '#history-card', '#memos']) {
        const ui = detail(hash);
        if (hash === '#memos') ui.env.location.hash = '#history-card';
        ui.related.resolve([]);
        await tick();
        assert.deepEqual(ui.scrolls, []);
    }
});

test('참여 안 함의 사유를 펼치면 기존 저장값만 선택돼 있고 사유를 고른 뒤 저장된다', async () => {
    const ui = detail('', ['size', 'like_form']);
    ui.related.resolve([]);
    await tick();
    ui.env.toggleReviewPop();
    ui.click({pick:'pass'});
    assert.deepEqual(ui.writes, []);
    assert.match(ui.box.innerHTML, /data-pick="pass"[^>]*aria-pressed="false"/);
    assert.match(ui.box.innerHTML, /data-pick="no"[^>]*aria-pressed="true"/);
    assert.match(ui.box.innerHTML, /이유를 골라야 저장됩니다/);
    assert.match(ui.button.textContent, /자격 불가 · 규모 제한/);
    ui.env.closeReviewPop();
    ui.env.toggleReviewPop();
    assert.doesNotMatch(ui.box.innerHTML, /이유를 골라야 저장됩니다/);
    ui.click({pick:'pass'});
    ui.click({reason:'pass_staff'});
    await tick();
    assert.deepEqual(ui.writes, [['like_form', 'pass_staff']]);
    assert.match(ui.button.textContent, /참여 안 함 · 인력·일정이 안 맞음/);
    ui.env.toggleReviewPop();
    assert.match(ui.box.innerHTML, /data-pick="pass"[^>]*aria-pressed="true"/);
    assert.doesNotMatch(ui.box.innerHTML, /이유를 골라야 저장됩니다/);
});
