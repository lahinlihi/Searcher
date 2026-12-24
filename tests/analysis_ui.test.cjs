const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const detail = fs.readFileSync(path.join(__dirname, '../static/js/detail.js'), 'utf8');
const template = fs.readFileSync(path.join(__dirname, '../templates/detail.html'), 'utf8');
const saved = {
    cached: true,
    analysis_date: '2026-12-23',
    analysis_title: '공고서 AI 분석 (제안요청서 없음)',
    files_read: ['입찰공고서.pdf'],
    files_found: ['★ 입찰공고서.pdf', '제안요청서.hwp'],
    gemini_sections: {summary: '요약 내용', _model: 'test'},
};

function screen(stored, facts = {}) {
    const elements = new Map();
    function get(id) {
        if (id === 'saved-analysis' && !stored) return null;
        if (!elements.has(id)) {
            const classes = new Set(['hidden']);
            elements.set(id, {
                style: {}, textContent: id === 'saved-analysis' ? JSON.stringify(stored) : '',
                innerHTML: '', classList: {
                    add: name => classes.add(name), remove: name => classes.delete(name),
                    contains: name => classes.has(name),
                },
            });
        }
        return elements.get(id);
    }
    let poll;
    const calls = [];
    const env = {
        TENDER_ID: 13, DETAIL: facts,
        document: {getElementById: get, querySelector: get},
        safeHtml: value => value,
        fetch: async url => {
            calls.push(url);
            return {json: async () => calls.length === 1 ? {status: 'processing'} : {
                ...saved, cached: false, analysis_date: '2026-12-24',
                files_read: ['새 RFP.pdf'], analysis_title: '제안요청서(RFP) AI 분석',
            }};
        },
        clearTimeout: () => {}, setTimeout: fn => { poll = fn; },
    };
    vm.runInNewContext(detail.slice(detail.indexOf('const TABS =')), env);
    return {get, calls, start: () => env.runAnalysis(13), finish: () => poll()};
}

test('저장된 결과는 요청 없이 접어서 표시하고, 다시 분석 시 새 파일과 날짜로 교체한다', async () => {
    const ui = screen(saved);
    assert.deepEqual(ui.calls, []);
    assert.equal(ui.get('analysis-result').open, false);
    assert.equal(ui.get('analysis-result').classList.contains('hidden'), false);
    assert.match(ui.get('analysis-result-summary').textContent, /저장.*2026-12-23/);
    assert.equal(ui.get('analysis-title').textContent, saved.analysis_title);
    assert.match(ui.get('tab-summary').innerHTML, /요약 내용/);
    assert.match(ui.get('files-list').innerHTML, /입찰공고서/);
    assert.doesNotMatch(ui.get('files-list').innerHTML, /제안요청서/);
    assert.equal(ui.get('analyze-btn').textContent, '다시 분석');
    await ui.get('analyze-btn').onclick();
    assert.deepEqual(ui.calls, ['/api/tender/13/analyze?force=1']);
    await ui.finish();
    assert.equal(ui.get('analysis-result').open, true);
    assert.match(ui.get('files-list').innerHTML, /새 RFP/);
    assert.doesNotMatch(ui.get('files-list').innerHTML, /입찰공고서/);
    assert.match(ui.get('analysis-result-summary').textContent, /2026-12-24/);
    assert.doesNotMatch(ui.get('analysis-result-summary').textContent, /저장|캐시/);
});

test('첫 분석 완료 후 즉시 펼치고 캐시로 표시하지 않는다', async () => {
    const ui = screen();
    assert.deepEqual(ui.calls, []);
    await ui.start();
    await ui.finish();
    assert.deepEqual(ui.calls, ['/api/tender/13/analyze', '/api/tender/13/analyze?poll=1']);
    assert.equal(ui.get('analysis-result').open, true);
    assert.doesNotMatch(ui.get('analysis-result-summary').textContent, /저장|캐시/);
    assert.doesNotMatch(template, /⚡ 캐시됨/);
    assert.match(template, /<details id="analysis-result"/);
});


test('파일 안내와 금액의 출처·VAT를 구분하고 중복 강조만 지운다', () => {
    const notice = '제안요청서를 찾지 못해 공고문만 읽었습니다';
    const ui = screen({...saved, analysis_notice:notice,
        rule_extract:{문서금액:[['기초금액','282,591,070원','VAT 포함']]},
        gemini_sections:{summary:'****사업 목적****\n- **설계**: 2 * 3\n****예산 규모****\n- 기초금액 282,591,070원 VAT 포함'}},
        {headline_label:'배정예산',headline_price:285048760,price_rows:{배정예산:285048760,추정가격:256900000}});
    assert.equal(ui.get('analysis-notice').textContent, notice);
    const amounts = ui.get('key-budget-val').textContent;
    assert.match(amounts, /^배정예산 285,048,760원/);
    assert.match(amounts, /추정가격 256,900,000원/);
    assert.match(amounts, /기초금액 282,591,070원 .*VAT 포함/);
    assert.match(amounts, /다릅니다/);
    const summary = ui.get('tab-summary').innerHTML;
    assert.doesNotMatch(summary, /\*\*/);
    assert.match(summary, /사업 목적/);
    assert.match(summary, /2 \* 3/);
});

test('복합 단위로 적은 같은 금액은 경고하지 않고 목록과 표에서도 강조 기호를 제거한다', async () => {
    const ui = screen({...saved, analysis_notice:'공고문만 읽었습니다',
        rule_extract:{문서금액:[['기초금액','2억 8,000만원','VAT 포함']]},
        gemini_sections:{summary:'****사업 목적****\n- **대상자:** 실무자',
            kpi:'**교육 과정별 상세**\n|과정명|교육시간|목표인원|\n|---|---|---|\n|**기초**|4시간|30명|'}},
        {headline_price:280000000, headline_label:'배정예산'});
    assert.doesNotMatch(ui.get('key-budget-val').textContent, /다릅니다/);
    assert.doesNotMatch(ui.get('tab-summary').innerHTML + ui.get('tab-kpi').innerHTML, /\*\*/);
    assert.match(ui.get('tab-kpi').innerHTML, /기초/);
    await ui.get('analyze-btn').onclick();
    assert.equal(ui.get('analysis-notice').hidden, true);
});

test('저장된 요약의 금액명에 강조가 있어도 대표 금액과 비교한다', () => {
    const ui = screen({...saved, gemini_sections:{
        summary:'**예산 규모**\n- **기초금액**: 282,591,070원 (VAT 포함)'}},
        {headline_price:285048760,headline_label:'배정예산'});
    const text = ui.get('key-budget-val').textContent;
    assert.match(text, /기초금액.*282,591,070원.*VAT 포함/);
    assert.match(text, /다릅니다/);
});

test('이전 분석의 이름 없는 숫자를 기초금액으로 단정하지 않는다', () => {
    const ui = screen({...saved, rule_extract:{예산:'256,900,000'},
        gemini_sections:{summary:'**예산 규모**\n282,591,070원 VAT 포함'}},
        {headline_price:285048760,headline_label:'배정예산'});
    const text = ui.get('key-budget-val').textContent;
    assert.match(text, /^배정예산 285,048,760원/);
    assert.match(text, /구분 미확인.*256,900,000/);
    assert.match(text, /282,591,070원 VAT 포함/);
    assert.doesNotMatch(text,/기초금액/);
});
