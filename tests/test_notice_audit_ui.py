"""브라우저의 점검 요약과 수집 이력 갱신을 모의 응답으로 확인한다."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which('node'), reason='Node.js 미설치')
def test_page_comparison_shows_later_failures_but_no_internal_proof():
    script = """
    const fs = require('fs');
    const render = new Function('document', fs.readFileSync('common.js','utf8') +
        fs.readFileSync('logs.js','utf8') + ';return siteLine;')({addEventListener(){}});
    const old = {count:4, success:true, pages_read:2};
    const site = {...old, page_checks:[
        {rows:3,new:3,repeated:0},
        {rows:3,new:2,repeated:1,outside_range:1,sample_id:'internal',sample_digest:'secret'},
        {rows:2,new:0,repeated:1,skipped:1,unread:4}
    ]};
    console.log(JSON.stringify([render(['a',site],true), render(['a',old],false)]));
    """
    result = subprocess.run([shutil.which('node'), '-e', script], check=True, text=True, encoding='utf-8',
                            cwd=Path(__file__).parents[1] / 'static' / 'js', capture_output=True)
    new, old = json.loads(result.stdout)
    assert '목록별 수집 내역' in new and '목록별 수집 내역' not in old
    assert '3쪽' in new and '판독 실패 1행' in new and '미확인 4행' in new
    assert '기간 밖 1건' in new and '반복 1건' in new
    assert 'secret' not in new and 'internal' not in new


@pytest.mark.skipif(not shutil.which('node'), reason='Node.js 미설치')
def test_audit_summary_refresh_and_failure_isolation():
    script = """
    const elements = {};
    const document = {getElementById: id => elements[id] ??= {}, addEventListener() {}};
    const audit = {
        checked: 2020, matched: 2018, pending: 12, deadlines: 11, budgets: 13, eligibility: 14,
        retries: 4, last_checked: '2026-12-14 12:00:00',
        issues: [{site:'<기관>', reason:'<불일치>', count:2}],
        official: {
            lh_service: {status:'compared', count:81, matched:41, deadline_candidates:6, deadline_conflicts:4},
            kstartup: {status:'missing_key', message:'숨길 정보'},
        },
    };
    let unavailable = false;
    async function fetch(path) {
        if (path === '/api/logs?overview=1') return {ok:true, json:async () => ({logs:[],storage:{}})};
        if (path === '/api/notice-audit') return {ok:!unavailable, json:async () => audit};
        throw Error(path);
    }
    const fs = require('fs');
    const run = new Function('document', 'fetch', fs.readFileSync('common.js', 'utf8') +
                            fs.readFileSync('logs.js', 'utf8') + ';return loadLogs;')(document, fetch);
    (async () => {
        await run();
        console.log(JSON.stringify(elements));
        unavailable = true;
        await run();
        console.log(JSON.stringify(elements));
    })();
    """
    result = subprocess.run([shutil.which('node'), '-e', script], check=True, text=True, encoding='utf-8',
                            cwd=Path(__file__).resolve().parents[1] / 'static/js', capture_output=True, timeout=15)
    first, failed = map(json.loads, result.stdout.splitlines())
    assert '2,020' in first['audit-summary']['textContent']
    assert '&lt;불일치&gt;' in first['audit-issues']['innerHTML']
    assert '&lt;기관&gt;' in first['audit-issues']['innerHTML']
    assert '마감 불일치 4건' in first['audit-lh_service']['textContent']
    assert '인증키' in first['audit-kstartup']['textContent'] and '숨길 정보' not in result.stdout
    assert '불러오지 못했습니다' in failed['audit-summary']['textContent']
    assert '수집 기록' in failed['logs-list']['innerHTML']
    assert '2,020' not in str(failed) and '마감 불일치' not in str(failed)


@pytest.mark.skipif(not shutil.which('node'), reason='Node.js 미설치')
def test_audit_queue_separates_first_checks_matches_and_new_arrivals():
    script = """
    const fs = require('fs');
    const elements = {};
    const document = {getElementById: id => elements[id] ??= {}, addEventListener() {}};
    const data = {checked: 3412, matched: 3001, pending: 824};
    const queue = {
        started_at:'2026-12-14 13:35:00', initial:1200, remaining:800, incoming:24, held:9,
        last_hour:{arrived:33, processed:22, matched:18, deadlines:6},
        top:[{site:'<기관 A>',count:440},{site:'기관 B',count:24}]
    };
    let ok = true;
    async function fetch(path) {
        if (path !== '/api/notice-audit') throw Error(path);
        return {ok, json:async () => data};
    }
    const run = new Function('document', 'fetch', fs.readFileSync('common.js','utf8') +
        fs.readFileSync('logs.js','utf8') + ';return loadNoticeAudit;')(document, fetch);
    (async () => {
        const revised = {...queue, initial:1, remaining:0, incoming:1, held:0, completed:0,
                         last_hour:{arrived:1, processed:0, matched:0, deadlines:0}};
        for (const value of [{...queue, completed:400}, {...queue, initial:0, remaining:0, top:[]},
                             {...queue, initial:9999, remaining:1}, {...queue, remaining:0, completed:1200},
                             {...queue, held:1000}, undefined, revised, {...queue, incoming:0},
                             {...queue, last_hour:{...queue.last_hour, arrived:22}}, null]) {
            data.queue = value;
            data.pending = value ? value.remaining + value.incoming : 824;
            ok = value !== null;
            await run();
            console.log(JSON.stringify(elements));
        }
    })();
    """
    result = subprocess.run([shutil.which('node'), '-e', script], check=True, text=True, encoding='utf-8',
                            cwd=Path(__file__).resolve().parents[1] / 'static/js', capture_output=True, timeout=15)
    first, empty, almost, done, invalid, legacy, revised, clear, equal, failed = map(json.loads, result.stdout.splitlines())
    summary = first['audit-summary']['textContent']
    assert '대기 824건' in summary and '이 중 보류 9건' in summary
    quick = first['audit-queue']['innerHTML']
    for label in ('최근 1시간', '새 공고 33건', '첫 점검 22건', '원문 일치 18건', '마감 근거 6건',
                  '1,200건 중 400건 점검', '33.3%', 'max="1200"', 'value="400"'):
        assert label in quick
    detail = first['audit-queue-details']['innerHTML']
    assert '2026-12-14 13:35:00' in detail and '800건' in detail and '24건' in detail
    assert '&lt;기관 A&gt;' in detail and '<기관 A>' not in detail and '440건' in detail
    assert '3,412' in first['audit-totals']['textContent']
    assert '처음 대기한 공고가 없습니다' in empty['audit-queue']['innerHTML']
    assert '<progress' not in empty['audit-queue']['innerHTML'] and '기관 B' not in str(empty)
    assert '100%' not in almost['audit-queue']['innerHTML']
    assert '대기에서 빠짐' in almost['audit-queue']['innerHTML']
    assert '100%' in done['audit-queue']['innerHTML'] and '대기 24건' in done['audit-summary']['textContent']
    corrected = revised['audit-queue']['innerHTML']
    assert '1건 중 0건 점검' in corrected and '제외 1건' in corrected and '100%' not in corrected
    assert '수정·취소' in revised['audit-queue-details']['innerHTML']
    warning = '첫 점검한 공고보다 새로 들어온 공고가 많습니다'
    assert warning in quick and warning not in str(clear) and warning not in str(equal)
    assert '3,412' in invalid['audit-summary']['textContent']
    assert '3,412' in legacy['audit-summary']['textContent']
    assert '불러오지 못했습니다' in failed['audit-summary']['textContent']
    for state in (invalid, legacy, failed):
        assert not state['audit-queue']['innerHTML'] and not state['audit-queue-details']['innerHTML']
    assert 'NaN' not in result.stdout and 'Infinity' not in result.stdout


@pytest.mark.skipif(not shutil.which('node'), reason='Node.js 미설치')
def test_collection_filters_recovery_and_issue_groups():
    script = """
    const elements = {};
    const document = {getElementById: id => elements[id] ??= {}, addEventListener() {}};
    const audit = {
        checked:12,
        collection:{total:4, normal:2, stopped:1, partial:0, stale:0, untried:1, once:1, rows:[
            {key:'a',name:'<기관> A',state:'ok',attempts:3,count:11,failures:2,streak:0,last_at:'2026-12-14 10:00:00'},
            {key:'b',name:'경기 B',state:'ok',attempts:1,count:4,failures:0,streak:0,last_at:'2026-12-14 11:00:00'},
            {key:'c',name:'세종 C',state:'failed',attempts:2,count:0,failures:2,streak:2,reason:'<오류>'},
            {key:'d',name:'대구 D',state:'untried',attempts:0,count:0,failures:0,streak:0}
        ]},
        history:{rounds:11,latest:'2026-12-14 11:05:00',repeat:[
            {site:'기관 E',stage:'첨부',streak:3,reason:'<해석>'}
        ]},
        issues:[
            {category:'첨부 확인',site:'기관 E',reason:'기한 확인',count:7},
            {category:'첨부 확인',site:'기관 F',reason:'손상',count:2},
            {category:'제한·대기',site:'기관 G',reason:'HTTP 429',count:8}
        ]
    };
    const logs = [
        {status:'completed',started_at:'2026-12-14T10:00:00',site_results:{a:{success:true,count:11}}},
        {status:'partial',started_at:'2026-12-13T10:00:00',site_results:{
            a:{success:false,errors:['시간 초과']},g:{success:false,errors:['HTTP 429']}}}
    ];
    let requests = 0, available = true;
    async function fetch(path) {
        requests++;
        if (path === '/api/logs?overview=1') return {ok:true, json:async () => ({logs,storage:{}})};
        if (path === '/api/notice-audit') return {ok:available, json:async () => audit};
        throw Error(path);
    }
    const fs = require('fs');
    const ui = new Function('document', 'fetch', fs.readFileSync('common.js', 'utf8') +
             fs.readFileSync('logs.js', 'utf8') + ';return {loadLogs,renderCollection};')(document, fetch);
    (async () => {
        const loading = Promise.all([ui.loadLogs(),ui.loadLogs()]);
        console.log(JSON.stringify(elements['refresh-logs'].disabled));
        await loading;
        console.log(JSON.stringify({elements,requests}));
        for (const [name,filter] of [[' 경 기 ',''],['','recovered'],['','once'],['','repeat'],['대구','failed']]){
            document.getElementById('collection-search').value = name;
            document.getElementById('collection-filter').value = filter;
            ui.renderCollection();
            console.log(JSON.stringify(elements['collection-list'].innerHTML));
        }
        available = false;
        await ui.loadLogs();
        console.log(JSON.stringify(elements));
    })();
    """
    result = subprocess.run([shutil.which('node'), '-e', script], check=True, text=True, encoding='utf-8',
                            cwd=Path(__file__).resolve().parents[1] / 'static/js', capture_output=True, timeout=15)
    busy, initial, searched, recovered, once, repeated, empty, unavailable = map(json.loads, result.stdout.splitlines())
    assert busy and initial['requests'] == 2
    first = initial['elements']
    assert not first['refresh-logs']['disabled']
    assert '4개' in first['collection-summary']['textContent']
    assert '경기 B' in searched and '세종 C' not in searched
    assert '&lt;기관&gt; A' in recovered and '경기 B' not in recovered
    assert '경기 B' in once and '기관' not in once
    assert '연속 2회' in repeated and '&lt;오류&gt;' in repeated and '경기 B' not in repeated
    assert '검색 조건' in empty
    assert '첨부 확인 9건' in first['audit-issues']['innerHTML']
    assert '제한·대기 8건' in first['audit-issues']['innerHTML']
    assert '&lt;해석&gt;' in first['audit-history']['innerHTML']
    assert '연속 3회' in first['audit-history']['innerHTML']
    assert '이후 정상 수집' in first['logs-list']['innerHTML']
    assert 'data-site="a"' in unavailable['logs-list']['innerHTML']
    assert 'data-site="g"' not in unavailable['logs-list']['innerHTML']
    assert '세종 C' not in str(unavailable) and '기관 E' not in str(unavailable)
