const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const read = name => fs.readFileSync(path.resolve(__dirname, '..', name), 'utf8');
const html = read('templates/search.html');
const source = ['common', 'tender-row', 'search'].map(name => read('static/js/' + name + '.js')).join('\n');

async function openSearch(search = '') {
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
            hidden_goods:requests.at(-1).get('include_goods') === '1' ? 0 : 12})};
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
    return {...api, elements, types, counters, type, last:() => requests.at(-1), location:window.location};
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
    assert.match(restored.elements['active-filters'].innerHTML, /교육운영 또는 유형 미분류/);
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
