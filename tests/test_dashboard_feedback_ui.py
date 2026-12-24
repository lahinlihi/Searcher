"""추천공고의 개인별 숨김과 복원 동작을 오프라인에서 확인한다."""
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_hidden_feedback_panel_starts_closed():
    html = (ROOT / 'templates/dashboard.html').read_text(encoding='utf8')
    panel = html.split('<details id="feedback-hidden"', 1)[-1].split('>', 1)[0]
    assert 'hidden' in panel and 'open' not in panel
    assert '제외 성향으로 숨긴 공고' in html
    assert html.count('id="feedback-more"') == 1 and 'aria-controls="feedback-list"' in html


def test_restore_or_dismiss_refreshes_recommendations_without_storing_evidence():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js 미설치')
    script = r"""
    const assert = require('node:assert/strict');
    const run = file => require('node:vm').runInThisContext(require('node:fs').readFileSync(file, 'utf8'));
    const el = {}, store = {}, calls = [];
    global.document = {addEventListener() {}, getElementById: id => el[id] ??= {}};
    global.window = {addEventListener() {}};
    global.localStorage = {getItem: k => store[k], setItem: (k,v) => store[k]=v, removeItem: k => delete store[k]};
    global.HS_USER_ID = 7;
    const timers = [];
    global.setTimeout = (fn, ms) => timers.push({fn, ms});
    store.dashboard_cache_v5_u7 = '이전 추천';
    store.dashboard_cache_v6_u8 = '다른 사용자';
    run('static/js/common.js');
    run('static/js/dashboard.js');
    renderList = renderKeywords = updateCounts = () => {};
    let allowed = false, items = [{id: 3, title: '<test>', reason: '사업영역이 다름',
                                    examples: [{id: 5, title: '사례&예시'}]}];
    global.fetch = async (url, options) => {
        calls.push(url);
        if (url.endsWith('/recommendation-override')) {
            assert.equal(options.method, 'PUT');
            if (allowed) items = [];
            return {ok: true, json: async () => ({ok: allowed})};
        }
        const hidden = [...items];
        if (items.length && '/api/cases/similar' === url) hidden.push({...items[0], id: 8});
        if (items.length && '/api/dashboard/key-agencies?limit=15' === url) hidden.push({...items[0], id: 9});
        return {ok: true, json: async () => ({feedback_hidden: hidden})};
    };
    (async () => {
        await loadDashboardData();
        const list = el['feedback-list'], panel = el['feedback-hidden'];
        assert.equal(panel.hidden, false);
        for (const part of ['/tender/3"', '/tender/5"', '&lt;test&gt;', '사례&amp;예시', '사업영역이 다름', '추천 대상에 복원'])
            assert.ok(list.innerHTML.includes(part), part);
        assert.equal(store.dashboard_cache_v5_u7, undefined);
        assert.equal(store.dashboard_cache_v6_u8, '다른 사용자');
        assert.ok(!store.dashboard_cache_v6_u7.includes('사업영역이 다름'));
        await Promise.all([loadSimilar(), loadKeyAgencies()]);
        assert.equal(el['feedback-count'].textContent, '3');
        assert.equal(list.innerHTML.split('/tender/3"').length, 2);
        assert.ok(list.innerHTML.includes('/tender/8"') && list.innerHTML.includes('/tender/9"'));
        const button = {closest: () => null};
        await restoreRecommendation(3, button);
        assert.equal(button.disabled, false);
        assert.match(el['feedback-status'].textContent, /다시 시도/);
        assert.equal(panel.hidden, false);
        // 늦게 도착한 복원 전 응답 때문에 근거 목록이 되살아나지 않아야 한다.
        let release;
        const initial = items, fetchNow = fetch;
        global.fetch = () => new Promise(resolve => { release = resolve; });
        const oldRequest = loadDashboardData();
        global.fetch = fetchNow;
        allowed = true;
        calls.length = 0;
        await Promise.all([restoreRecommendation(3, button), restoreRecommendation(3, button), restoreRecommendation(3, {})]);
        const reload = ['/api/dashboard?fresh=1&limit=15', '/api/cases/similar', '/api/dashboard/key-agencies?limit=15'];
        assert.deepEqual(calls, ['/api/tenders/3/recommendation-override', ...reload]);
        release({ok: true, json: async () => ({feedback_hidden: initial})});
        await oldRequest;
        assert.equal(panel.hidden, true);
        assert.equal(list.innerHTML, '');
        calls.length = 0;
        await _dismissWithReasons(23, button, ['field']);
        assert.deepEqual(calls, ['/api/tenders/23/dismiss', ...reload]);
        const notice = el['dismiss-notice'], undo = el['dismiss-undo'];
        assert.equal(notice.hidden, false);
        assert.equal(timers.at(-1).ms, 6000);
        assert.ok(dismissedIds.has(23));
        calls.length = 0;
        global.fetch = async (url, options) => {
            if (url.endsWith('/dismiss')) {
                assert.equal(options.method, 'DELETE');
                calls.push(url);
                return {ok:true, json:async () => ({dismissed:false})};
            }
            return fetchNow(url, options);
        };
        await Promise.all([undo.onclick(), undo.onclick()]);
        assert.deepEqual(calls, ['/api/tenders/23/dismiss', ...reload]);
        assert.equal(dismissedIds.has(23), false);
        assert.equal(notice.hidden, true);
        global.fetch = fetchNow;
        calls.length = 0;
        await _dismissWithReasons(24, button, ['field']);
        timers.at(-1).fn();
        assert.equal(notice.hidden, true);
        assert.ok(dismissedIds.has(24));
        // 119건은 10건씩 표시하고 끝에 9건이 남는다. 새 요청 없이 이미 받은 항목에서 더 본다.
        items = Array.from({length:119}, (_,i) => ({...initial[0], id: 100+i, type: i ? 'similar' : 'spec',
            examples: i ? [...initial[0].examples,{id:6,title:'사례 2'}] : initial[0].examples}));
        await loadDashboardData();
        const more = el['feedback-more'];
        const shown = () => list.innerHTML.match(/onclick="restoreRecommendation/g).length;
        assert.equal(shown(), 10);
        assert.match(list.innerHTML, /사전규격/);
        assert.match(list.innerHTML, /유사/);
        assert.match(el['feedback-progress'].textContent, /119건 중 10건/);
        assert.equal(more.hidden, false);
        let focused = false;
        list.children = {10: {querySelector: () => ({focus: () => { focused = true; }})}};
        for (let step=2; step<=11; step++) {
            showMoreFeedback();
            assert.equal(shown(), step*10);
        }
        assert.equal(focused, true);
        assert.match(more.textContent, /9건/);
        showMoreFeedback();
        assert.equal(shown(), 119);
        assert.equal(more.hidden, true);
        resetFeedbackLimit();
        assert.equal(shown(), 10);
        assert.equal(calls.length, 5);
    })().catch(err => {console.error(err); process.exitCode = 1});
    """
    subprocess.run([node, '-e', script], cwd=ROOT, check=True, timeout=10)


def test_shared_browser_does_not_load_staff_sort_or_pre_migration_recommendations():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js 미설치')
    script = r"""
    const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
    const js = fs.readFileSync('static/js/dashboard.js','utf8');
    const shared = new Map([['dashboard_cache_v6_u2', 'old defaults']]);
    function keys(id, personal) {
      const ctx = vm.createContext({HS_USER_ID:id, document:{addEventListener(){}},
          window:{addEventListener(){}, HS_PERSONAL_DASHBOARD:personal},
          localStorage:{removeItem:k=>shared.delete(k)}});
      return vm.runInContext(js+'\n;[_SORT_KEY, _RECOMMENDATION_CACHE_KEY]',ctx);
    }
    const a=keys(1, false), b=keys(2, true), u=keys(3, true);
    shared.set(a[0],'price');
    assert.equal(a[0],'dashboard_sort');
    assert.equal(shared.get(b[0]),undefined);
    assert.equal(shared.get(b[1]),undefined);
    assert.notEqual(u[0],b[0]);
    """
    subprocess.run([node, '-e', script], cwd=ROOT, check=True)


def test_scored_keyword_chips_escape_confirm_and_save_one_exclusion():
    script = r"""
    const assert = require('node:assert/strict');
    const fs = require('node:fs'), vm = require('node:vm');
    global.document = {addEventListener(){}, getElementById(){return {}}};
    global.window = {addEventListener(){}};
    global.HS_USER_ID = 8;
    for (const name of ['common','tender-row','dashboard'])
        vm.runInThisContext(fs.readFileSync('static/js/' + name + '.js','utf8'));
    const word = 'AI"><img>';
    const html = renderTenderRow({id:7,title:'교육',business_type:'교육운영',relevance_score:55,
        score_breakdown:{type:25,base:55},score_matches:[{keyword:word}]}, {explain:true});
    assert.match(html,/이 낱말 제외/);
    assert.match(html,/교육운영/);
    assert.ok(!html.includes('<img>'));
    const row = {id:8, title:'코드 A260586010 5G', matched_keywords:['5G'], score_matches:[{keyword:'5G'}]};
    const recommended = renderTenderRow(row, {explain:true, keywords:['60','5G']});
    assert.match(recommended, /<mark class="hs-mark">5G<\/mark>/);
    assert.doesNotMatch(recommended, /<mark class="hs-mark">60<\/mark>/);
    assert.match(renderTenderRow(row, {keywords:['60']}), /<mark class="hs-mark">60<\/mark>/);
    const saved = [], button = {dataset:{keyword:word}};
    let refreshes=0;
    refreshRecommendations = async () => { refreshes++; };
    global.fetch = async (path, options) => {
        assert.equal(path,'/api/interest-keywords');
        saved.push(JSON.parse(options.body));
        return {ok:true, json:async()=>({exclude_keywords:[word]})};
    };
    (async () => {
        global.confirm = () => false;
        await excludeMatchedKeyword(button);
        assert.equal(saved.length,0);
        global.confirm = () => true;
        await excludeMatchedKeyword(button);
        assert.deepEqual(saved,[{add_exclude_keyword:word}]);
        assert.equal(refreshes,1);
    })();
    """
    if not shutil.which('node'):
        pytest.skip('Node.js 미설치')
    subprocess.run(['node', '-e', script], cwd=ROOT, check=True)
