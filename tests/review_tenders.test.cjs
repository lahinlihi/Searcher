const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');

function screen(rows = [], search = '') {
    const requests = [], ids = {}, listeners = {};
    const button = dataset => {
        const classes = new Set(['hidden']);
        return {dataset, classList: {
            contains: c => classes.has(c),
            add: c => classes.add(c),
            remove: c => classes.delete(c),
            toggle: (c, value) => value ? classes.add(c) : classes.delete(c),
        }, setAttribute(key, value) { this[key] = String(value); }};
    };
    const filters = ['all', 'unread'].map(filter => button({filter}));
    const sorts = ['memo_date', 'deadline', 'memo_count'].map(sort => button({sort}));
    const byId = id => ids[id] ??= button({});
    const doc = {
        addEventListener: (event, f) => { listeners[event] = f; },
        getElementById: byId,
        querySelectorAll(s) {
            if (s === '.filter-btn') return filters;
            if (s === '.sort-btn') return sorts;
            if (s.includes('#memo-badge')) return s.split(',').map(sel => byId(sel.trim().slice(1)));
            return [];
        },
    };
    const ctx = vm.createContext({document:doc, URLSearchParams, HS_USER_ID:42,
        window:{location:{search}, addEventListener() {}}, location:{search},
        fetch: async url => {
            requests.push(url);
            return {ok:true, json:async () => rows};
        },
    });
    function load(name) {
        vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/js', name+'.js'), 'utf8'), ctx);
    }
    load('common');
    load('tender-row');
    load('review_tenders');
    return {ctx, byId, load, filters, sorts, requests,
        async start() { listeners.DOMContentLoaded(); await new Promise(setImmediate); },
        html: () => byId('review-list').innerHTML};
}

const tender = (id, days_left, deadline_date = null) => ({
    id, days_left, deadline_date, title:'공고 '+id, agency:'교육원', memo_count:1, is_unread:true,
});
const order = html => Array.from(html.matchAll(/href="\/tender\/(\d+)"/g), m => Number(m[1]));

test('마감일순은 실제 시각으로 정렬하며, 미정은 끝에 두고 지난 공고는 접는다', async () => {
    // delta.days가 같은 두 날짜와 같은 날짜 안의 다른 시각 모두 구분한다.
    const ui = screen([tender(1, -225), tender(2, 6, '2099-01-07T09:00:00'),
        tender(3, null), tender(4, 6, '2099-01-06T20:00:00'), tender(5, -1),
        tender(6, 4, '2099-01-04T17:00:00'), tender(7, 4, '2099-01-04T10:00:00')]);
    await ui.start();
    ui.ctx.setSort('deadline');
    assert.deepEqual(order(ui.html()), [7,6,4,2,3,5,1]);
    assert.match(ui.html(), /<details(?![^>]*\bopen\b)[^>]*>\s*<summary[^>]*>마감 지난 공고 2건/);
    assert.deepEqual(order(ui.html().split('<details')[1]), [5,1]);
    ui.ctx.setSort('deadline');
    assert.deepEqual(order(ui.html()), [2,4,6,7,3,5,1]);
    ui.ctx.setSort('memo_count');
    ui.ctx.setSort('deadline');
    assert.deepEqual(order(ui.html()), [7,6,4,2,3,5,1]);
});

test('마감이 없는 공고도 원문에서 접수 종료가 확인되면 지난 공고에 포함한다', async () => {
    const ui = screen([{...tender(1, null), application_closed:true}, tender(2, null), tender(3, 0)]);
    await ui.start();
    ui.ctx.setSort('deadline');
    assert.deepEqual(order(ui.html()), [3,2,1]);
    assert.match(ui.html(), /마감 지난 공고 1건/);
});

test('메뉴에서 미열람 탭으로 들어와도 일괄 읽음 처리하지 않고 메뉴와 열기 버튼의 배지를 갱신한다', async () => {
    const rows = [tender(1, 2), {...tender(2, 3), is_unread:false}];
    const ui = screen(rows, '?filter=unread');
    await ui.start();
    assert.deepEqual(ui.requests, ['/api/memos/tenders']);
    assert.deepEqual(order(ui.html()), [1]);
    for (const id of ['memo-badge','memo-badge-mobile','memo-badge-toggle']) {
        assert.equal(ui.byId(id).textContent, '1');
        assert.equal(ui.byId(id).classList.contains('hidden'), false);
    }
    rows[0].is_unread = false;
    await ui.ctx.loadReviewTenders();
    assert.match(ui.html(), /미열람 공고가 없습니다/);
    for (const id of ['memo-badge','memo-badge-mobile','memo-badge-toggle']) {
        assert.equal(ui.byId(id).classList.contains('hidden'), true);
    }
});

test('열람완료여도 본문과 제목은 흐리지 않고 의견 보기 버튼은 좁은 화면에도 있다', async () => {
    const ui = screen([{...tender(3, 2), is_unread:false, memo_count:1234, headline_price:745934000}]);
    await ui.start();
    assert.match(ui.html(), /열람완료/);
    assert.doesNotMatch(ui.html(), /opacity-60|<h4[^>]*text-gray-500/);
    assert.match(ui.html(), /href="\/tender\/3#memos"[^>]*\bhs-btn\b/);
    assert.doesNotMatch(ui.html(), /hidden sm:flex[^]*?의견 보기/);
    assert.match(ui.html(), /7\.5억/);
    assert.match(ui.html(), /1,234개/);
    assert.equal(ui.sorts[1]['aria-pressed'], 'false');
    assert.equal(ui.sorts[1].classList.contains('text-gray-400'), false);
});

test('검토 목록과 새 메모 배지는 네 자리 수와 0을 구분한다', async () => {
    const ui = screen(Array.from({length:1001}, (_, i) => tender(i, null)));
    await ui.start();
    assert.deepEqual(ui.filters.map(b => b.textContent), ['전체 (1,001)', '미열람 (1,001)']);
    assert.equal(ui.byId('memo-badge').textContent, '1,001');
});

test('추천 하위 탭은 더 볼 수 있을 때만 전부 표시를 생략하고 전체 건수에 쉼표를 넣는다', () => {
    const ui = screen();
    ui.load('dashboard');
    const data = {include_keywords:['교육'], pre_tenders:[tender(1, 2)], urgent_tenders:[tender(2, 4)],
        totals:{pre_tenders:1, urgent_tenders:1234}, has_more:{urgent_tenders:true}};
    ui.ctx.applyDashboardData(data);
    assert.equal(ui.byId('cnt-urgent').textContent, '1,234');
    assert.equal(ui.byId('cnt-all').textContent, '1,235');
    ui.ctx.setTab('pre');
    assert.match(ui.byId('list-caption').textContent, /1건 \(전부\).*사전규격/);
    ui.ctx.setTab('urgent');
    assert.doesNotMatch(ui.byId('list-caption').textContent, /전부/);
    data.has_more.urgent_tenders = false;
    data.totals.urgent_tenders = 1;
    ui.ctx.setTab('urgent');
    assert.equal(ui.byId('list-caption').textContent, '1건 (전부)');
});

test('기존 알림 응답은 닫은 팝업과 별개로 배지를 갱신하고 0이면 숨긴다', async () => {
    const ui = screen();
    const base = fs.readFileSync(path.join(__dirname, '../templates/base.html'), 'utf8');
    const source = base.match(/<script>\s*(const memoToastKey[^]*?)<\/script>/)[1];
    ui.ctx.localStorage = {getItem: () => '닫음'};
    const counts = [1204,0];
    ui.ctx.fetch = async url => {
        assert.equal(url, '/api/memos/unread-count');
        return {ok:true, json:async () => ({count:counts.shift(), tenders:[{created_at:'2026-01-01T00:00:00Z', memo_id:8}]})};
    };
    for (const expected of ['1,204', '']) {
        vm.runInContext('{'+source+'}', ui.ctx);
        await new Promise(setImmediate);
        for (const id of ['memo-badge','memo-badge-mobile','memo-badge-toggle']) {
            assert.equal(ui.byId(id).textContent, expected);
            assert.equal(ui.byId(id).classList.contains('hidden'), !expected);
        }
    }
});

test('미래 일자가 남은 취소·결과 공고가 접수 중인 공고보다 먼저 나오지 않는다', async () => {
    const ui = screen([{...tender(1, 1), status:'취소공고'}, tender(2, 4), tender(3, null),
        {...tender(4, 2), notice_kind:'결과'}, tender(5, -1), tender(6, 6)]);
    await ui.start();
    ui.ctx.setSort('deadline');
    assert.deepEqual(order(ui.html()), [2,6,3,1,4,5]);
    ui.ctx.setSort('deadline');
    assert.deepEqual(order(ui.html()), [6,2,3,1,4,5]);
    assert.match(ui.html(), /마감 지난 공고 1건/);
});
