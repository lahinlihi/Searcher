const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const read = name => fs.readFileSync(path.resolve(__dirname, '..', name), 'utf8');
const html = read('templates/search.html');
const source = ['common', 'tender-row', 'search'].map(name => read('static/js/' + name + '.js')).join('\n');

async function openSearch(search = '', responseFor = () => ({})) {
    const elements = {}, ready = [], requests = [];
    const field = () => ({
        value:'', checked:false, textContent:'', classList:{add(){}, remove(){}},
        scrollIntoView(options){ this.scrolledTo = options.block; }, addEventListener(name, fn) { (this[name] ??= []).push(fn); }
    });
    for (const [, id] of html.matchAll(/\bid="([^"]+)"/g)) elements[id] = field();
    const counts = {'교육운영':12, '컨설팅':0, '유형 미분류':3};
    const types = Object.keys(counts).map(value => ({...field(), value}));
    const counters = types.map(t => ({...field(), dataset:{businessCount:t.value}}));
    const document = {
        getElementById: id => elements[id],
        querySelectorAll: selector => selector === '[name="business_types"]' ? types :
            selector === '[data-business-count]' ? counters : [],
        addEventListener(name, fn) { if (name === 'DOMContentLoaded') ready.push(fn); }
    };
    const window = {innerWidth:1100, location:{search}, addEventListener(){},
        history:{replaceState(_, title, url) { window.location.search = url; }}};
    async function fetch(url) {
        if (url === '/api/bookmarks/ids') return {json:async () => []};
        requests.push(new URL(url, 'http://test').searchParams);
        return {json:async () => ({pages:1, total:0, tenders:[], business_type_counts:counts,
            hidden_goods:requests.at(-1).get('include_goods') === '1' ? 0 : 12, ...await responseFor(requests.at(-1))})};
    }
    const button = html.match(/onclick="([^"]+)"[^>]*>1억 이상<\/button>/);
    const api = new Function('document', 'window', 'fetch', 'event', source +
        ';return {searchTenders, removeFilter, resetFilters, exportExcel, filterWithinResults, setSearchSort,' +
        'seed(rows){currentResults=rows;searchTotal=rows.length}, useAmount(){' +
        (button ? button[1] : 'throw Error("1억 이상 버튼 없음")') + '}}')(document, window, fetch, {currentTarget:field()});
    ready.forEach(fn => fn());
    await new Promise(setImmediate);
    function type(id, value) {
        const input = elements[id];
        input.value = value;
        for (const listen of input.input || []) listen({target:input});
    }
    return {...api, requests, elements, types, counters, type, last:() => requests.at(-1), location:window.location};
}

test('입력 중과 복원 후에 실제 AND·OR와 연속 구절을 보여준다', async () => {
    const ui = await openSearch();
    ui.type('include-keywords', 'AI    교육');
    assert.equal(ui.elements['keyword-interpretation']?.textContent, 'AI 그리고 교육');
    ui.type('mobile-search-input', '"AI,교육+기초" + 운영, 역량강화   교육');
    const preview = '"AI,교육+기초" 그리고 운영 또는 역량강화 그리고 교육';
    assert.equal(ui.elements['keyword-interpretation'].textContent, preview);
    assert.equal(ui.elements['mobile-keyword-interpretation'].textContent, preview);
    await ui.searchTenders();
    const restored = await openSearch(ui.location.search);
    assert.equal(restored.elements['keyword-interpretation'].textContent, preview);
    assert.equal(restored.elements['keyword-info'].textContent, preview);
    restored.resetFilters();
    assert.equal(restored.elements['keyword-interpretation'].textContent, '');
});

test('유형별 건수, 복수 선택, 링크·쪽 이동, 해제와 초기화', async () => {
    const ui = await openSearch('?business_types=교육운영,유형 미분류');
    assert.deepEqual(ui.types.map(t => t.checked), [true, false, true]);
    assert.deepEqual(ui.counters.map(t => t.textContent), ['12건', '0건', '3건']);
    await ui.searchTenders(2, true);
    assert.equal(ui.last().get('business_types'), '교육운영,유형 미분류');
    const restored = await openSearch(ui.location.search);
    assert.deepEqual([...restored.last()], [...ui.last()]);
    assert.match(restored.elements['active-filters'].innerHTML, /교육운영 또는 유형 없음/);
    restored.removeFilter('business-types');
    assert.equal(restored.last().has('business_types'), false);
    restored.types[1].checked = true;
    restored.resetFilters();
    assert.ok(restored.types.every(t => !t.checked));
});

test('1억 이상 버튼은 상한 없이 검색·저장·다운로드에 1억원을 보낸다', async () => {
    const ui = await openSearch();
    ui.elements['max-price'].value = '20000';
    ui.useAmount();
    ui.types[0].checked = true;
    await ui.searchTenders();
    assert.equal(ui.elements['search-results'].scrolledTo, 'start');
    assert.equal(ui.last().get('min_price'), '100000000');
    assert.equal(ui.last().has('max_price'), false);
    const restored = await openSearch(ui.location.search);
    assert.equal(restored.elements['min-price'].value, '10000');
    assert.equal(restored.elements['search-results'].scrolledTo, undefined);
    restored.exportExcel();
    const query = new URL(restored.location.href, 'http://test').searchParams;
    assert.equal(query.get('min_price'), '100000000');
    assert.equal(query.get('business_types'), '교육운영');
});

test('프리셋을 저장할 때 쉼표의 또는 조건과 큰따옴표 안의 문장부호를 보존한다', async () => {
    const template = read('templates/filters.html');
    const code = template.slice(template.indexOf('let editingFilterId'), template.indexOf('async function deleteFilter('));
    const values = {'modal-filter-name':'연속 구절', 'modal-include-keywords':'"AI,교육+기초", 운영',
                    'modal-exclude-keywords':'"검토, 종료", 심사 결과'};
    const document = {getElementById: key => ({value:values[key], checked:false})};
    let saved;
    async function fetch(url, request) {
        if (request) saved = JSON.parse(request.body);
        return {ok:true, json:async () => []};
    }
    const save = new Function('document', 'fetch', 'closeFilterModal', code + ';return saveFilter;')(document, fetch, () => {});
    await save();
    assert.deepEqual(saved.include_keywords, ['"AI,교육+기초", 운영']);
    assert.deepEqual(saved.exclude_keywords, ['"검토, 종료", 심사 결과']);
});

test('현재 페이지 안에서도 단어·기관명·인용구와 표시 건수가 정렬 후 일치한다', async () => {
    const ui = await openSearch();
    ui.seed([{id:1, title:'교육 심화 ai', days_left:2}, {id:2, title:'AI 교육', days_left:1},
             {id:3, title:'기초교육', agency:'AI 연구소', days_left:3}, {id:4, title:'교육', days_left:3}]);
    const ids = () => [...ui.elements['results-container'].innerHTML.matchAll(/data-id="(\d+)"/g)]
        .map(m => Number(m[1])).sort();
    ui.filterWithinResults('Ai    교육');
    assert.deepEqual(ids(), [1, 2, 3]);
    assert.match(ui.elements['result-count'].textContent, /4건 중 3/);
    ui.setSearchSort('days');
    assert.deepEqual(ids(), [1, 2, 3]);
    ui.filterWithinResults('"AI 교육"');
    assert.deepEqual(ids(), [2]);
    assert.match(ui.elements['result-count'].textContent, /4건 중 1/);
    ui.filterWithinResults('교육+AI');
    assert.deepEqual(ids(), [1, 2, 3]);
});

test('기존 포함 항목 여러 개를 다시 열면 모두 포함으로 표시한다', async () => {
    const template = read('templates/filters.html');
    const code = template.slice(template.indexOf('let editingFilterId'), template.indexOf('async function deleteFilter('));
    const fields = {};
    const document = {getElementById: key => fields[key] ||= {classList: {remove(){}}}};
    const fetch = async () => ({json:async () => [{id:3, include_keywords:['AI 교육','운영'], exclude_keywords:['채용','모집']}]});
    const open = new Function('document', 'fetch', code + ';return editFilter;')(document, fetch);
    await open(3);
    assert.equal(fields['modal-include-keywords'].value, 'AI 교육 + 운영');
    assert.equal(fields['modal-exclude-keywords'].value, '채용, 모집');
});

test('물품·공사 숨김 수와 보기, 주소 복원, 내보내기, 초기화가 같은 조건을 쓴다', async () => {
    const ui = await openSearch('?page=2');
    assert.equal(ui.elements['include-goods'].checked, false);
    assert.equal(ui.elements['hidden-goods'].textContent, '물품·공사 12건 숨김 · 보기');
    await ui.elements['hidden-goods'].click[0]();
    assert.equal(ui.last().get('include_goods'), '1');
    assert.equal(ui.last().get('page'), '1');
    assert.equal(ui.elements['hidden-goods'].hidden, true);
    const back = await openSearch(ui.location.search);
    assert.equal(back.elements['include-goods'].checked, true);
    back.exportExcel();
    assert.match(back.location.href, /include_goods=1/);
    back.resetFilters();
    assert.equal(back.elements['include-goods'].checked, false);
});

test('0건일 때 단어와 OR 링크가 나머지 조건을 그대로 두고 첫 쪽으로 이동한다', async () => {
    const ui = await openSearch('?page=2&include_keywords=리더십+"역량+강화"&min_price=100000000&business_types=교육운영',
        () => ({term_counts:[{term:'리더십', count:5}, {term:'"역량 강화"', count:374}]}));
    const html = ui.elements['results-container'].innerHTML;
    const links = [...html.matchAll(/href="([^"]+)"[^>]*>([^<]+)<\/a>/g)];
    assert.deepEqual(links.map(m => m[2]), ['리더십 5건', '“역량 강화” 374건', '하나라도 포함(OR)으로 보기']);
    for (const [index, expr] of ['리더십','"역량 강화"','리더십, "역량 강화"'].entries()) {
        const follow = await openSearch(new URL(links[index][1].replaceAll('&amp;', '&'), 'http://test').search);
        assert.equal(follow.last().get('include_keywords'), expr);
        assert.equal(follow.last().get('page'), '1');
        assert.equal(follow.last().get('business_types'), '교육운영');
        assert.equal(follow.last().get('min_price'), '100000000');
        assert.doesNotMatch(follow.elements['results-container'].innerHTML, /하나라도 포함/);
    }
});

test('사업 유형과 금액의 빠른 변경은 300ms 뒤 한 번만 적용하고 1억 이상 칩을 표시한다', async () => {
    const ui = await openSearch('?page=3');
    ui.types[0].checked = true;
    for (const listener of ui.types[0].change || []) listener();
    ui.useAmount();
    assert.equal(ui.requests.length, 1);
    await new Promise(resolve => setTimeout(resolve, 360));
    assert.equal(ui.requests.length, 2);
    assert.equal(ui.last().get('page'), '1');
    assert.equal(ui.last().get('business_types'), '교육운영');
    assert.equal(ui.last().get('min_price'), '100000000');
    assert.match(ui.elements['active-filters'].innerHTML, />1억 이상</);
    assert.doesNotMatch(ui.elements['active-filters'].innerHTML, /∞|10,000만원/);
    ui.types[0].checked = false;
    ui.types[0].change[0]();
    await new Promise(resolve => setTimeout(resolve, 360));
    assert.equal(ui.requests.length, 3);
    assert.equal(ui.last().has('business_types'), false);
});

test('적용 금액은 하한·상한·양쪽 경계와 1만원 미만의 나머지까지 구분한다', () => {
    const format = new Function(read('static/js/common.js') + ';return formatAmountRange;')();
    assert.equal(format(100000000, null), '1억 이상');
    assert.equal(format('', 30000000), '3,000만원 이하');
    assert.equal(format(100000000, 150000000), '1억 ~ 1억 5,000만원');
    assert.equal(format(1235000, ''), '1,235,000원 이상');
});

test('다섯 개까지만 세도 OR 전환은 여섯째 낱말을 보존하고 HTML 입력은 글자로 보인다', async () => {
    const words = ['<img>', '교육', '컨설팅', '연구', '개발', '행사'];
    const search = new URLSearchParams({include_keywords:words.join(' ')});
    const ui = await openSearch('?' + search, () => ({
        term_counts:words.slice(0, 5).map(term => ({term, count:1}))
    }));
    const html = ui.elements['results-container'].innerHTML;
    assert.doesNotMatch(html, /<img>/);
    assert.match(html, /&lt;img&gt; 1건/);
    const lastLink = [...html.matchAll(/href="([^"]+)"/g)].at(-1)[1];
    const query = new URL(lastLink.replaceAll('&amp;', '&'), 'http://test').searchParams;
    assert.equal(query.get('include_keywords'), words.join(', '));
});

test('먼저 보낸 검색이 늦게 도착해도 새 조건의 결과와 칩을 유지한다', async () => {
    let release;
    const ui = await openSearch('', params => params.has('min_price')
        ? {total:1, tenders:[{id:1, title:'새 결과', days_left:2}]}
        : new Promise(resolve => { release = resolve; }));
    const pending = ui.searchTenders();
    await new Promise(setImmediate);
    ui.useAmount();
    await ui.searchTenders();
    release({total:0, tenders:[]});
    await pending;
    assert.match(ui.elements['active-filters'].innerHTML, />1억 이상</);
    assert.match(ui.elements['results-container'].innerHTML, /새 결과/);
});


test('빈 검색을 시작하면 응답 전에는 로딩만, 이후에는 전체 수와 숨김 낱말을 표시한다', async () => {
    let done;
    const ui = await openSearch('', () => new Promise(resolve => { done = resolve; }));
    const count = ui.elements['result-count'], results = ui.elements['results-container'];
    assert.equal(ui.requests.length, 1);
    assert.match(results.innerHTML, /불러오는 중/);
    assert.doesNotMatch(count.textContent, /0건/);
    done({total:9674, hidden_goods:2636});
    await new Promise(setImmediate);
    assert.match(count.textContent, /9,674건/);
    assert.match(ui.elements['hidden-goods'].textContent, /2,636건/);
    const shown = await openSearch('?include_goods=1', () => ({total:1,
        tenders:[{id:1, title:'물품', goods_word:'<구매>', days_left:2}]}));
    assert.match(shown.elements['results-container'].innerHTML, /걸린 낱말: &lt;구매&gt;/);
    assert.doesNotMatch(shown.elements['results-container'].innerHTML, /<구매>/);
});

test('실패한 조회를 빈 결과로 표시하지 않는다', async () => {
    const ui = await openSearch('?page=1', () => ({error:'offline'}));
    assert.match(ui.elements['results-container'].innerHTML, /다시 검색/);
});

test('다음 검색을 기다릴 때 정렬해도 직전 결과가 다시 나타나지 않는다', async () => {
    let release;
    const ui = await openSearch('', () => new Promise(resolve => { release = resolve; }));
    ui.seed([{id:3,title:'이전 결과',days_left:1}]);
    const pending = ui.searchTenders();
    await new Promise(setImmediate);
    ui.setSearchSort('budget');
    assert.match(ui.elements['results-container'].innerHTML, /불러오는 중/);
    assert.equal(ui.elements['result-count'].textContent, '');
    release({total:0,tenders:[]});
    await pending;
    assert.match(ui.elements['result-count'].textContent, /0건/);
});

test('목록을 받기 전에 초기화하면 로딩이 남지 않고 이전 응답을 무시한다', async () => {
    let release;
    const ui = await openSearch('', () => new Promise(resolve => { release = resolve; }));
    ui.resetFilters();
    release({total:1, tenders:[{id:1,title:'이전 결과',days_left:1}]});
    await new Promise(setImmediate);
    assert.doesNotMatch(ui.elements['results-container'].innerHTML, /불러오는 중|이전 결과/);
    assert.equal(ui.elements['goods-list-link'].hidden, true);
});
