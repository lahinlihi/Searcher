const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const script = ['common', 'cases'].map(name =>
    fs.readFileSync(path.join(__dirname, '..', 'static/js', name + '.js'), 'utf8')).join('\n');

function openCases(data = {}) {
    const elements = {}, requests = [];
    const document = {
        addEventListener() {},
        getElementById(id) { return elements[id] ??= {}; },
    };
    async function fetch(url, options) {
        requests.push([url, options.method || 'GET', options.body && JSON.parse(options.body)]);
        return {ok: true, json: async () => ({cases: 2, min_cases: 5, history: [], ...data})};
    }
    const api = new Function('document', 'fetch', script +
        '; return {renderVerdict, loadEval, runEval, addCase, lookupMissed}')(document, fetch);
    return {...api, elements, requests};
}

const notice = {
    tender: {id: 7, title: '교육 <운영>', source_site: '나라장터'},
    section: 'pre_tenders', as_of: '2026-12-23T13:00',
};
const ranked = {
    ...notice, rank: 13, pool: 601, score: 74.2, verdict: '표시 범위 안',
    breakdown: {base: 74.2, case: null},
};
const visible = html => html.replace(/<details\b[^>]*>[\s\S]*?<\/details>/g, '');

test('추천된 순서는 바로 보이고 후보 수와 점수는 자세히 안에만 있다', () => {
    const html = openCases().renderVerdict(ranked);
    assert.match(visible(html), /사전규격.*추천 목록에 나왔습니다 · 13번째/);
    assert.match(visible(html), /다시 계산/);
    assert.match(visible(html), /교육 &lt;운영&gt;/);
    assert.doesNotMatch(visible(html), /601|74\.2|표시 범위 안|정답 목록/);
    assert.match(html, /<details(?: class="[^"]*")?>\s*<summary[^>]*>자세히<\/summary>[\s\S]*601[\s\S]*74\.2[\s\S]*<\/details>/);
    assert.doesNotMatch(html, /벡터|사례가 부족|5건 미만/);
});

test('첫 화면 밖의 공고는 이유가 먼저 보이며 닮음 0점도 생략하지 않는다', () => {
    const html = openCases().renderVerdict({...ranked, verdict: '순위 낮음', rank: 16,
        breakdown: {base: 50, case: 0, agency: 'low'}});
    assert.match(visible(html), /순위가 낮아 첫 화면에 안 보였습니다/);
    assert.doesNotMatch(visible(html), /16번째|601|74\.2/);
    assert.match(html, /16번째/);
    assert.match(html, />0\.0점</);
    assert.match(html, /후순위 발주처/);
});

test('여러 제외 사유와 중복 공고를 쉬운 문장으로 보여 주고 제외어를 이스케이프한다', () => {
    const {renderVerdict} = openCases();
    const html = renderVerdict({...notice, verdict: '걸러짐',
        reasons: ['관심 키워드 없음', "제외 키워드 '<교육>'", '금액 범위 밖'], is_case: true});
    assert.match(visible(html), /관심 키워드와 겹치는 낱말이 없었습니다/);
    assert.match(visible(html), /&lt;교육&gt;/);
    assert.match(visible(html), /금액/);
    assert.doesNotMatch(html, /걸러짐|정답|<교육>|onclick="addCase/);
    const duplicate = renderVerdict({...notice, verdict: '묶임',
        reasons: ['같은 공고가 여러 곳에 게시되어 987번으로 묶임']});
    assert.doesNotMatch(visible(duplicate), /묶임|987/);
    assert.match(duplicate, /987/);
});

test('순위 비교와 사례 추가의 요청은 그대로이고 결과와 이전 기록에도 내부 판정명을 노출하지 않는다', async () => {
    const metric = {n: 2, median: 100, top100: 1, top500: 2};
    const block = {current: metric, case: metric};
    const latest = {run_at: '2026-12-23T13:00', metrics: {answers: 2, filtered: block, all: block}};
    const ui = openCases({latest, history: [latest, latest], report_counts: {'표시 범위 안': 3, '걸러짐': 1}});
    await ui.runEval();
    assert.equal(ui.elements['eval-run'].textContent, '순위 비교하기');
    assert.deepEqual(ui.requests.slice(0, 2).map(row => row.slice(0, 2)), [
        ['/api/cases/eval', 'POST'], ['/api/cases/eval', 'GET']]);
    const html = Object.values(ui.elements).map(el => el.innerHTML).join('');
    assert.doesNotMatch(html, /정답|채점|표시 범위 안|걸러짐/);
    assert.match(ui.elements['eval-metrics'].innerHTML, /100등/);
    assert.doesNotMatch(ui.elements['eval-latest'].textContent, /100등/);
    assert.match(ui.elements['eval-latest'].textContent, /자세히.*상위/);
    const button = {};
    await ui.addCase(7, button);
    assert.deepEqual(ui.requests[2], ['/api/cases', 'POST', {tender_id: 7, source: 'report'}]);
    assert.match(button.outerHTML, /추천에 참고할 사례로 저장/);
    assert.doesNotMatch(button.outerHTML, /정답/);
});

test('비교 이력이 없을 때 추천 점수 조건을 순위 비교에 적용하지 않는다', async () => {
    const ui = openCases({candidates: []});
    await ui.loadEval();
    assert.match(ui.elements['eval-latest'].textContent, /아직 순위를 비교하지 않았습니다/);
    assert.doesNotMatch(ui.elements['eval-latest'].textContent, /채점|5건/);
    assert.equal(ui.elements['eval-details'].hidden, false);
    assert.match(ui.elements['eval-metrics'].innerHTML, /2건/);
    ui.elements['missed-q'] = {value: '찾는 제목'};
    await ui.lookupMissed({preventDefault() {}});
    assert.doesNotMatch(ui.elements['missed-candidates'].innerHTML, /DB|수집 안 됨/);
    assert.match(ui.elements['missed-candidates'].innerHTML, /reportNotFound/);
});
