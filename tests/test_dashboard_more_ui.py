"""추천 탭의 더 보기. 서버가 준 순서를 지키고 마지막 쪽에서 멈춘다."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_more_recommendations_keeps_rank_and_stops():
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js 미설치')
    script = r"""
    const assert = require('node:assert/strict'), el = {};
    global.document = {addEventListener(){}, querySelectorAll:() => [], getElementById: id => el[id] ??= {}};
    global.window = {addEventListener(){}};
    global.HS_USER_ID = 7;
    for (const name of ['common', 'tender-row', 'dashboard'])
        require('node:vm').runInThisContext(require('fs').readFileSync('static/js/'+name+'.js', 'utf8'));
    const rows = Array.from({length:32}, (_, i) => ({id:100-i, relevance_score:90-i}));
    global.fetch = async path => {
        const url = new URL(path, 'http://test'), offset = Number(url.searchParams.get('offset'));
        const key = url.pathname.endsWith('key-agencies') ? 'items' : 'urgent_tenders';
        return {ok:true, json:async () => ({include_keywords:['교육'], agencies:['기관'], totals:{[key]:32},
            [key]:rows.slice(offset, offset+15), has_more:{[key]:offset+15<rows.length}})};
    };
    (async () => {
        await loadDashboardData();
        const more = el['recommendations-more'];
        const ids = () => [...el['hs-list'].innerHTML.matchAll(/data-id="(\d+)"/g)].map(m=>Number(m[1]));
        const counts = () => ['all','pre','urgent','recent'].map(k => Number(el['cnt-'+k].textContent));
        assert.equal(ids().length, 15);
        assert.deepEqual(counts(), [32,0,32,0]);
        assert.equal(el['list-caption'].textContent, '아직 안 본 맞는 공고 중 상위 15건');
        assert.equal(more.hidden, false);
        await Promise.all([showMoreRecommendations(), showMoreRecommendations()]);
        assert.deepEqual(ids(), rows.slice(0,30).map(t=>t.id));
        await showMoreRecommendations();
        assert.deepEqual(ids(), rows.map(t=>t.id));
        assert.equal(more.hidden, true);
        assert.equal(el['list-caption'].textContent, '아직 안 본 맞는 공고 32건 (전부)');
        setTab('urgent');
        assert.equal(ids().length, 15);
        await showMoreRecommendations();
        assert.equal(ids().length, 30);
        setTab('key');
        await loadKeyAgencies();
        assert.equal(Number(el['cnt-key'].textContent), 32);
        await showMoreRecommendations();
        assert.deepEqual(ids(), rows.slice(0,30).map(t=>t.id));
        setTab('recent_viewed');
        assert.equal(more.hidden, true);
        // 전체 탭의 첫 15개가 한 구역에 몰려도 16위는 다른 구역보다 앞설 수 있다.
        global.fetch = async path => {
            const offset = Number(new URL(path, 'http://test').searchParams.get('offset'));
            return {ok:true, json:async () => ({include_keywords:['교육'], totals:{pre_tenders:20,recent_tenders:12},
                pre_tenders:rows.slice(offset, Math.min(20,offset+15)),
                recent_tenders:offset ? [] : rows.slice(20),
                has_more:{pre_tenders:!offset, recent_tenders:false}})};
        };
        setTab('all');
        await loadDashboardData();
        await showMoreRecommendations();
        assert.deepEqual(ids(), rows.slice(0,30).map(t=>t.id));
        await showMoreRecommendations();
        assert.deepEqual(ids(), rows.map(t=>t.id));
        assert.equal(more.hidden, true);
        assert.deepEqual(counts(), [32,20,0,12]);
        // 적합도 31위가 가장 최근이다. 첫 쪽부터 세 구역을 수집 시각순으로 합친다.
        const ranked = rows.map(t => ({...t, created_at:'2026-12-17T01:00:00'}));
        Object.assign(ranked[30], {created_at:'2026-12-22T02:00:00.000002', relevance_score:19.5});
        Object.assign(ranked[31], {created_at:'2026-12-21T01:00:00', relevance_score:18.5});
        const newest = [ranked[30], ranked[31], ...ranked.slice(0,30)];
        const pre = [{id:101, created_at:'2026-12-22T02:00:00.000001', relevance_score:10}];
        const recent = [{id:102, created_at:'2026-12-21T01:00:00', relevance_score:5}];
        const all = [70,101,102,69,...ranked.slice(0,30).map(t => t.id)];
        global.fetch = async path => {
            const url = new URL(path, 'http://test'), n = Number(url.searchParams.get('offset'));
            const ordered = url.searchParams.get('sort') === 'new' ? newest : ranked;
            const section = url.pathname.endsWith('key-agencies') ? 'items' : 'urgent_tenders';
            return {ok:true, json:async () => ({include_keywords:['교육'], agencies:['기관'],
                [section]:ordered.slice(n,n+15), pre_tenders:n ? [] : pre, recent_tenders:n ? [] : recent,
                totals:{[section]:32,pre_tenders:1,recent_tenders:1}, has_more:{[section]:n+15<32}})};
        };
        resetPageAndRender();
        await loadDashboardData();
        const first = ids();
        assert.deepEqual(first, ranked.slice(0,15).map(t => t.id));
        el['dash-sort'].value = 'new';
        await resetPageAndRender();
        assert.deepEqual(ids(), all.slice(0,15));
        await showMoreRecommendations();
        assert.deepEqual(ids(), all.slice(0,30));
        await showMoreRecommendations();
        assert.deepEqual(ids(), all);
        assert.equal(more.hidden, true);
        setTab('key');
        await showMoreRecommendations();
        assert.deepEqual(ids(), newest.slice(0,30).map(t => t.id));
        setTab('all');
        el['dash-sort'].value = 'rec';
        await resetPageAndRender();
        assert.deepEqual(ids(), first);
        assert.deepEqual(counts(), [34,1,32,1]);

        // 이전 형식의 캐시에도 빈 설정이면 잘못된 요약과 더 보기를 표시하지 않는다.
        keyData = {agencies:[], items:[]};
        similarData = {enabled:false, items:[]};
        recentData = {items:[]};
        applyDashboardData({include_keywords:[], summary:{keyword_match:5103}, recent_tenders:rows,
            has_more:{recent_tenders:true}});
        for (const tab of ['all','pre','urgent','recent']) {
            setTab(tab);
            assert.deepEqual(counts(), [0,0,0,0]);
            for (const tab of ['key','similar','recent_viewed']) assert.equal(String(el['cnt-'+tab].textContent), '0');
            assert.equal(el['keyword-match'].textContent, '0');
            assert.equal(el['hs-today'].hidden, true);
            assert.equal(el['list-caption'].textContent, '');
            assert.match(el['hs-list'].innerHTML, /관심 키워드/);
            assert.equal(more.hidden, true);
        }
    })();
    """
    subprocess.run([node, '-e', script], cwd=Path(__file__).resolve().parents[1], check=True, timeout=10)
