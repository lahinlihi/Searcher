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
        el['dash-sort'].value = 'new';
        resetPageAndRender();
        assert.deepEqual(counts(), [32,20,0,12]);

        // 새 묶음에 어제보다 최근에 수집된 공고가 섞여도 앞의 15건은 움직이지 않는다.
        const batches = rows.map((t,i) => ({...t, created_at:i>=15 && i%2 ? '2026-12-22' : '2026-12-21'}));
        global.fetch = async path => {
            const n = Number(new URL(path, 'http://test').searchParams.get('offset'));
            return {ok:true, json:async () => ({include_keywords:['교육'], urgent_tenders:batches.slice(n,n+15),
                totals:{urgent_tenders:32}, has_more:{urgent_tenders:n+15<32}})};
        };
        await loadDashboardData();
        const first = ids();
        await showMoreRecommendations();
        assert.deepEqual(ids(), [...first,85,83,81,79,77,75,73,71,84,82,80,78,76,74,72]);
        const next = ids();
        await showMoreRecommendations();
        assert.deepEqual(ids(), [...next,69,70]);
        assert.equal(more.hidden, true);
        el['dash-sort'].value = 'rec';
        resetPageAndRender();
        assert.deepEqual(ids(), first);
        assert.deepEqual(counts(), [32,0,32,0]);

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
