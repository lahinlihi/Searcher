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
        return {ok:true, json:async () => ({include_keywords:['교육'], agencies:['기관'],
            [key]:rows.slice(offset, offset+15), has_more:{[key]:offset+15<rows.length}})};
    };
    (async () => {
        await loadDashboardData();
        const more = el['recommendations-more'];
        const ids = () => [...el['hs-list'].innerHTML.matchAll(/data-id="(\d+)"/g)].map(m=>Number(m[1]));
        assert.equal(ids().length, 15);
        assert.equal(more.hidden, false);
        await Promise.all([showMoreRecommendations(), showMoreRecommendations()]);
        assert.deepEqual(ids(), rows.slice(0,30).map(t=>t.id));
        await showMoreRecommendations();
        assert.deepEqual(ids(), rows.map(t=>t.id));
        assert.equal(more.hidden, true);
        setTab('urgent');
        assert.equal(ids().length, 15);
        await showMoreRecommendations();
        assert.equal(ids().length, 30);
        setTab('key');
        await loadKeyAgencies();
        await showMoreRecommendations();
        assert.deepEqual(ids(), rows.slice(0,30).map(t=>t.id));
        setTab('recent_viewed');
        assert.equal(more.hidden, true);
        // 전체 탭의 첫 15개가 한 구역에 몰려도 16위는 다른 구역보다 앞설 수 있다.
        global.fetch = async path => {
            const offset = Number(new URL(path, 'http://test').searchParams.get('offset'));
            return {ok:true, json:async () => ({include_keywords:['교육'],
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
    })();
    """
    subprocess.run([node, '-e', script], cwd=Path(__file__).resolve().parents[1], check=True, timeout=10)
