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

function screen(stored) {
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
        TENDER_ID: 13,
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
