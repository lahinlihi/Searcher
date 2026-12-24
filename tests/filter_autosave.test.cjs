const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const template = name => fs.readFileSync(path.join(__dirname, '../templates', name + '.html'), 'utf8');
const html = template('filters');
const settle = () => new Promise(resolve => setImmediate(resolve));

async function screen(options = {}) {
    const elements = Object.fromEntries([...html.matchAll(/<[^>]+\bid="([^"]+)"[^>]*>/g)].map(([tag, id]) =>
        [id, {value: id.endsWith('-unit') ? '1' : '', hidden: tag.includes('hidden'),
            disabled: tag.includes('disabled'), classList: {add() {}, remove() {}}}]));
    const get = id => elements[id];
    const posts = [], timers = new Set();
    const window = Object.assign(new EventTarget(), {location: {href: '/filters'}});
    const ctx = vm.createContext({
        window, safeHtml: String, document: {getElementById: get, addEventListener() {}},
        setTimeout(fn) { timers.add(fn); return fn; },
        clearTimeout(fn) { timers.delete(fn); },
        async fetch(url, init) {
            assert.equal(url, '/api/interest-keywords');
            if (!init) return {ok: !options.loadError, json: async () => ({keywords: ['교육']})};
            assert.equal(init.method, 'POST');
            posts.push(JSON.parse(init.body));
            return options.post ? options.post() : {ok: true};
        },
    });
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/js/common.js'), 'utf8'), ctx);
    vm.runInContext(html.split('<script>')[1].split('</script>')[0], ctx);
    await ctx.loadInterestKeywords();
    async function tick() {
        for (const timer of [...timers]) { timers.delete(timer); timer(); }
        await settle();
    }
    return {get, posts, tick, ctx, status: () => get('filter-save-msg').textContent};
}

test('키워드 일괄 자동 저장은 작성 중인 금액과 가중치를 보내지 않는다', async () => {
    const {get, posts, tick, ctx, status} = await screen();
    get('budget-min').value = '5000';
    ctx.updateBudgetPreview();
    ctx.setTypeWeight('교육운영', 45);
    get('new-keyword-input').value = '문화';
    ctx.addKeyword();
    ctx.toggleCoreKeyword('교육');
    get('new-exclude-keyword-input').value = '채용';
    ctx.addExcludeKeyword();
    assert.equal(posts.length, 0);
    await tick();
    assert.deepEqual(posts, [{keywords: ['교육','문화'], core_keywords: ['교육'], exclude_keywords: ['채용']}]);
    assert.match(status(), /저장했습니다/);
    assert.equal(get('filter-dirty').hidden, false);
    ctx.removeKeyword(0);
    ctx.removeExcludeKeyword(0);
    await tick();
    assert.deepEqual(posts[1], {keywords: ['문화'], core_keywords: [], exclude_keywords: []});
    await ctx.saveKeywordFilters();
    await tick();
    assert.deepEqual(posts[2].budget_range, {min: 5000, max: null});
    assert.deepEqual(posts[2].type_weights, {교육운영: 45});
    assert.equal(get('filter-dirty').hidden, true);
    assert.equal(ctx.window.location.href, '/filters');
});

test('명시적 저장은 대기 중인 자동 저장을 흡수하고 화면을 유지한다', async () => {
    const {ctx, posts, tick} = await screen();
    ctx.toggleCoreKeyword('교육');
    await ctx.saveKeywordFilters();
    await tick();
    assert.equal(posts.length, 1);
    assert.equal(ctx.window.location.href, '/filters');
});

test('응답 전 별표를 되돌려도 마지막 상태가 순서대로 저장된다', async () => {
    let finish;
    const options = {post: () => new Promise(resolve => { finish = resolve; })};
    const {ctx, get, tick, posts} = await screen(options);
    ctx.toggleCoreKeyword('교육');
    await tick();
    ctx.toggleCoreKeyword('교육');
    await tick();
    assert.equal(posts.length, 1);
    assert.equal(get('filter-dirty').hidden, false);
    options.post = null;
    finish({ok: true});
    await settle();
    assert.deepEqual(posts.map(p => p.core_keywords), [['교육'], []]);
    assert.equal(get('filter-dirty').hidden, true);
});

test('수동 저장 대기 중 새로 바꾼 금액은 다음 키워드 저장에 섞이지 않는다', async () => {
    let finish;
    const options = {post: () => new Promise(resolve => { finish = resolve; })};
    const {ctx, get, tick, posts} = await screen(options);
    get('budget-min').value = '10000';
    ctx.updateBudgetPreview();
    const saving = ctx.saveKeywordFilters();
    get('budget-min').value = '30000';
    ctx.updateBudgetPreview();
    ctx.toggleCoreKeyword('교육');
    await tick();
    assert.equal(posts.length, 1);
    assert.equal(posts[0].budget_range.min, 10000);
    options.post = null;
    finish({ok: true});
    await saving;
    await settle();
    assert.deepEqual(posts[1], {core_keywords: ['교육']});
    assert.equal(get('filter-dirty').hidden, false);
    get('budget-min').value = '10000';
    ctx.updateBudgetPreview();
    assert.equal(get('filter-dirty').hidden, true);
});

test('실패한 자동 저장은 오류와 이탈 경고를 남기며 수동으로 다시 저장할 수 있다', async () => {
    const options = {post: async () => { throw new Error('offline'); }};
    const {ctx, get, tick, status} = await screen(options);
    ctx.removeKeyword(0);
    await tick();
    assert.match(status(), /저장.*실패|저장하지 못/);
    const event = new Event('beforeunload', {cancelable: true});
    ctx.window.dispatchEvent(event);
    assert.equal(event.defaultPrevented, true);
    options.post = null;
    await ctx.saveKeywordFilters();
    assert.match(status(), /저장했습니다/);
    assert.equal(get('filter-dirty').hidden, true);
});

test('조회 실패 시 빈 설정을 덮어쓰지 않는다', async () => {
    const {ctx, posts, status} = await screen({loadError: true});
    await ctx.saveKeywordFilters();
    assert.equal(posts.length, 0);
    assert.match(status(), /불러오지 못/);
});

test('필터·추천 키워드의 터치 영역과 저장 표시를 확인한다', async () => {
    const {get, ctx} = await screen();
    get('new-exclude-keyword-input').value = '공사';
    ctx.addExcludeKeyword();
    const tags = get('keywords-tags').innerHTML + get('exclude-keywords-tags').innerHTML;
    assert.equal((tags.match(/<button\b[^>]+aria-label=/g) || []).length, 3);
    assert.match(html, /내 화면에만/);
    assert.match(html, /position:\s*sticky/);
    for (const [source, selector] of [[html, /\.keyword-chip button/], [template('dashboard'), /\.hs-match-word/]]) {
        const css = source.split(selector)[1]?.split('}')[0] || '';
        assert.match(css, /min-width:\s*32px/);
        assert.match(css, /min-height:\s*32px/);
    }
});

test('모바일과 PC에서 저장 막대와 실제 키워드 버튼의 크기·간격을 확인한다', async t => {
    let chromium;
    try { ({chromium} = require('playwright')); }
    catch { return t.skip('Playwright 미설치'); }
    const browser = await chromium.launch({executablePath: process.env.CHROME_PATH});
    t.after(() => browser.close());
    const page = await browser.newPage({offline: true});
    const styles = source => source.match(/<style>[\s\S]*?<\/style>/)[0];
    const content = html.split('{% block content %}')[1].split('{% endblock %}')[0];
    const script = html.split('<script>')[1].split("document.addEventListener('DOMContentLoaded'")[0];
    await page.setContent('<style>*{box-sizing:border-box}.inline-flex{display:inline-flex}' +
        '.flex{display:flex}.flex-wrap{flex-wrap:wrap}#reason-rule-list{height:1500px}</style>' +
        styles(html) + styles(template('dashboard')) + content +
        '<div class="hs-dash"><div class="hs-row-body"></div></div><script>' + script + '</script>');
    const file = name => path.join(__dirname, '../static', name);
    for (const name of ['style', 'hs-theme']) await page.addStyleTag({path: file('css/' + name + '.css')});
    for (const name of ['common', 'tender-row']) await page.addScriptTag({path: file('js/' + name + '.js')});
    await page.evaluate(async () => {
        window.fetch = async () => ({ok: true, json: async () => ({keywords: ['교육'], exclude_keywords: ['공사']})});
        await loadInterestKeywords();
        document.querySelector('.hs-row-body').innerHTML = hsScoreMatches({score_matches: [{keyword:'A'}, {keyword:'교육'}]});
    });
    for (const width of [320, 375, 1280]) {
        await page.setViewportSize({width, height: 740});
        const result = await page.evaluate(() => {
            window.scrollTo(0, 240);
            const rects = [...document.querySelectorAll('.keyword-chip button, .hs-match-word')]
                .map(el => el.getBoundingClientRect());
            const bar = document.getElementById('filter-save-bar').getBoundingClientRect();
            return {buttons: rects.map(r => [r.width, r.height]), barBottom: bar.bottom,
                gaps: [rects[1].left - rects[0].right, rects[4].left - rects[3].right]};
        });
        t.diagnostic(width + 'px ' + JSON.stringify(result));
        assert.equal(result.buttons.length, 5);
        assert.ok(result.buttons.every(([w,h]) => w >= 32 && h >= 32));
        assert.ok(result.gaps.every(gap => gap >= 8));
        assert.equal(result.barBottom, 740);
    }
});

test('별표만 바꿔도 다른 탭에서 방금 추가한 제외어가 유지된다', async () => {
    const {ctx, posts, tick} = await screen();
    const saved = {keywords:['교육'], exclude_keywords:['채용']};
    ctx.toggleCoreKeyword('교육');
    await tick();
    Object.assign(saved, posts[0]);
    assert.deepEqual(saved, {keywords:['교육'], exclude_keywords:['채용'], core_keywords:['교육']});
    await ctx.saveKeywordFilters();
    assert.equal('exclude_keywords' in posts[1], false);
});


test('유지관리 기본 25점은 화면에만 보이고 사용자가 바꿀 때만 저장한다', async () => {
    const {get, ctx, posts} = await screen();
    assert.match(get('type-weights-grid').innerHTML, /유지관리<\/span>\s*<span[^>]*>25점/);
    await ctx.saveKeywordFilters();
    assert.equal(posts.at(-1).type_weights['유지관리'], undefined);
    ctx.setTypeWeight('유지관리', 15);
    await ctx.saveKeywordFilters();
    assert.equal(posts.at(-1).type_weights['유지관리'], 15);
});
