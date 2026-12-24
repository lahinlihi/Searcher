const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function dashboard(store) {
    const elements = {}, calls = [];
    const get = id => elements[id] ??= {};
    const ctx = vm.createContext({
        console, HS_USER_ID: 7, window: {addEventListener() {}, HS_SAVED_BUDGET: {min: 1e8}},
        document: {addEventListener() {}, getElementById: get, querySelectorAll: () => []},
        localStorage: {getItem: k => store[k], setItem: (k, v) => store[k] = v, removeItem: k => delete store[k]},
        async fetch(path) {
            const url = new URL(path, 'http://test');
            calls.push(url);
            const off = url.searchParams.get('ignore_budget') === '1';
            const next = url.searchParams.has('offset');
            return {ok: true, json: async () => ({
                include_keywords: ['교육'], budget_range: {min: 1e8},
                urgent_tenders: [{id: next ? 3 : off ? 2 : 1, title: '교육', headline_price: off ? 3e7 : null}],
                totals: {urgent_tenders: off ? 2 : 1}, has_more: {urgent_tenders: off && !next},
            })};
        },
    });
    for (const name of ['common', 'tender-row', 'dashboard']) {
        vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/js', name + '.js'), 'utf8'), ctx);
    }
    return {ctx, get, calls};
}

test('저장한 금액 필터는 미정도 포함하고 이번 방문에서만 해제한다', async () => {
    const store = {};
    const {ctx, get, calls} = dashboard(store);
    await ctx.loadDashboardData();
    const chip = get('budget-chip');
    assert.match(chip.textContent, /1억 이상/);
    assert.equal(chip.hidden, false);
    assert.match(get('hs-list').innerHTML, /금액 미정/);
    await ctx.toggleSavedBudget();
    assert.match(get('hs-list').innerHTML, /3,000만원/);
    assert.match(chip.textContent, /다시 적용/);
    await ctx.showMoreRecommendations();
    assert.equal(calls.at(-1).searchParams.get('ignore_budget'), '1');
    assert.ok(calls.some(url => url.pathname.endsWith('similar') && url.searchParams.has('ignore_budget')));
    const reload = dashboard(store);
    await reload.ctx.loadDashboardData();
    assert.equal(reload.calls[0].searchParams.has('ignore_budget'), false);
    assert.doesNotMatch(reload.get('hs-list').innerHTML, /3,000만원/);
    await ctx.toggleSavedBudget();
    assert.doesNotMatch(get('hs-list').innerHTML, /3,000만원/);
    ctx.setTab('key');
    assert.equal(chip.hidden, true);
});

test('빠른 필터도 표시한 배정예산으로 거른다', () => {
    const {ctx, get} = dashboard({});
    get('f-big').checked = true;
    const large = {id: 1, estimated_price: 9e7, headline_price: 1e8};
    const small = {id: 2, estimated_price: 1e8, headline_price: 3e7};
    assert.deepEqual(Array.from(ctx._visible([large, small])), [large]);
});

test('저장 범위와 겹치는 1억 조건은 실제 화면에서도 숨기고, 해제하면 다시 보인다', async t => {
    let chromium;
    try { ({chromium} = require('playwright')); }
    catch { return t.skip('Playwright 미설치'); }
    const browser = await chromium.launch({executablePath: process.env.CHROME_PATH});
    t.after(() => browser.close());
    const page = await browser.newPage({offline: true, viewport: {width: 390, height: 720}});
    const html = fs.readFileSync(path.join(__dirname, '../templates/dashboard.html'), 'utf8');
    await page.setContent(html.split('{% block content %}')[1].split('{% endblock %}')[0]);
    await page.addStyleTag({path: path.join(__dirname, '../static/css/hs-theme.css')});
    await page.evaluate(() => { window.HS_USER_ID = 7; });
    for (const name of ['common', 'tender-row', 'dashboard']) {
        await page.addScriptTag({path: path.join(__dirname, '../static/js/' + name + '.js')});
    }
    await page.evaluate(() => {
        const response = {budget_range: {min: 1e8}, include_keywords: ['교육']};
        window.fetch = async () => ({ok: true, json: async () => response});
        applyDashboardData(response);
    });
    assert.equal(await page.locator('#budget-chip').isVisible(), true);
    assert.equal(await page.locator('#quick-budget').isVisible(), false);
    await page.locator('#budget-chip').click();
    assert.equal(await page.locator('#quick-budget').isVisible(), true);
    assert.match(await page.locator('#budget-chip').textContent(), /다시 적용/);
});
