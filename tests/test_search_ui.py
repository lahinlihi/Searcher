"""실제 검색 스크립트와 모의 응답으로 필터·목록의 마감 표시를 확인한다."""
from pathlib import Path
import shutil
import subprocess

import pytest


node = shutil.which('node')
pytestmark = pytest.mark.skipif(not node, reason='Node.js 미설치')


def run_search(checks):
    script = r"""
    const fs = require('fs'), assert = require('node:assert/strict');
    const html = fs.readFileSync('templates/search.html', 'utf8');
    const js = ['common', 'tender-row', 'search'].map(name =>
        fs.readFileSync('static/js/' + name + '.js', 'utf8')).join('\n');
    async function openSearch(search = '') {
        const fields = {}, ready = [], requests = [], searchActions = [];
        for (const [, tag, id] of html.matchAll(/(<[^>]*?\bid="([^"]+)"[^>]*>)/g)) {
            fields[id] = {value:'', checked:/\bchecked\b/.test(tag), disabled:false,
                scrollIntoView(){ this.scrolls = (this.scrolls || 0) + 1; }, classList:{add(){}, remove(){}},
                addEventListener(type, fn) { (this[type] ??= []).push(fn); }};
        }
        function set(id, value) {
            const field = fields[id];
            field[typeof value === 'boolean' ? 'checked' : 'value'] = value;
            for (const fn of field.change || []) fn({target:field});
        }
        const document = {getElementById:id => fields[id], querySelectorAll:() => [],
            addEventListener(type, fn) { if (type === 'DOMContentLoaded') ready.push(fn); }};
        fields['region-서울'] = {classList:{add(){}}};
        const window = {innerWidth:1100, location:{search}, addEventListener(){},
            history:{replaceState(_, title, url) { window.location.search = new URL(url, 'http://test').search; }}};
        async function fetch(path, options) {
            if (path.startsWith('/api/tenders?')) {
                requests.push(new URL(path, 'http://test').searchParams);
                searchActions.push(options?.headers?.['X-Usage-Search'] === '1');
            }
            if (path === '/api/interest-keywords')
                return {json:async () => ({keywords:['개인 관심어'], exclude_keywords:['제외어']})};
            return {json:async () => path === '/api/bookmarks/ids' ? [] : {pages:1, total:0}};
        }
        const api = new Function('document','window','fetch', js +
            ';return {searchTenders, removeFilter, resetFilters, renderResults}')(document, window, fetch);
        ready.forEach(fn => fn());
        await new Promise(setImmediate);
        return {...api, fields, set, searchActions, url:() => window.location.search, last:() => requests.at(-1), chips:() => fields['active-filters'].innerHTML};
    }
    """
    result = subprocess.run([node, '-e', script + '\n(async () => {' + checks + '})();'],
                            cwd=Path(__file__).resolve().parents[1], text=True, encoding='utf-8',
                            capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr


def test_recent_unknown_is_optional_and_reset_restores_the_default():
    run_search("""
    const page = await openSearch();
    await page.searchTenders();
    assert.equal(page.last().get('include_unknown'), '1');
    assert.equal(page.last().get('unknown_deadline'), '0');
    assert.match(page.chips(), /접수 중.*마감일 미확인.*30일/);
    page.removeFilter('include-unknown');
    await new Promise(setImmediate);
    assert.equal(page.fields['include-unknown'].checked, false);
    assert.notEqual(page.last().get('include_unknown'), '1');
    assert.doesNotMatch(page.chips(), /미확인/);
    page.resetFilters();
    await page.searchTenders(2);
    assert.equal(page.last().get('include_unknown'), '1');
    assert.equal(page.last().get('page'), '2');
    """)


def test_combined_search_yields_to_specific_filters_and_presets():
    run_search("""
    const page = await openSearch();
    for (const [id, value] of [['unknown-deadline', true], ['include-expired', true],
        ['announced-date-from','2026-12-01'], ['announced-date-to','2026-12-14'],
        ['deadline-date-from','2026-12-14'], ['deadline-date-to','2026-12-31'], ['notice-kind','결과']]) {
        page.set(id, value);
        assert.equal(page.fields['include-unknown'].checked, false);
        assert.equal(page.fields['include-unknown'].disabled, true);
        await page.searchTenders();
        assert.notEqual(page.last().get('include_unknown'), '1');
        assert.equal(page.last().get(id.replaceAll('-', '_')), value === true ? '1' : value);
        assert.doesNotMatch(page.chips(), /30일/);
        page.set(id, value === true ? false : '');
        assert.equal(page.fields['include-unknown'].checked, true);
    }
    page.set('include-unknown', false);
    page.set('include-expired', true);
    page.set('include-expired', false);
    await page.searchTenders();
    assert.notEqual(page.last().get('include_unknown'), '1');
    for (const url of ['?filter=pre','?filter=deadline','?filter=new','?filter=all','?use_interest=1','?unknown_deadline=1']) {
        const preset = await openSearch(url);
        assert.notEqual(preset.last().get('include_unknown'), '1');
        if (url.includes('unknown_deadline')) {
            assert.equal(preset.last().get('unknown_deadline'), '1');
            assert.ok(preset.last().get('announced_date_from'));
        }
    }
    """)


def test_separate_unconfirmed_closed_and_cancelled_rows_and_link_other_sources():
    run_search(r"""
    const page = await openSearch();
    page.renderResults([
        {id:1, days_left:null, title:'미상'}, {id:2, days_left:null, title:'종료', application_closed:true},
        {id:3, days_left:2, title:'모집', other_sources:[{id:5, source_site:'기관', title:'<img>'}]},
        {id:4, days_left:null, title:'취소', status:'취소공고'},
        {id:6, days_left:null, title:'결과 발표', notice_kind:'결과'},
        {id:7, days_left:7, title:'변경 전', inactive_reason:'이전 공고'},
    ]);
    const rows = page.fields['results-container'].innerHTML;
    assert.deepEqual([...rows.matchAll(/class="hs-list-label">([^<]+)|data-id="(\d+)"/g)].map(m => m[1] || m[2]),
        ['접수 중 1건', '3', '마감일 미확인 1건', '1', '마감된 일반공고 1건', '2', '결과 발표 1건', '6', '취소·변경 전 공고 2건', '4', '7']);
    assert.match(rows, /접수 중 1건<span[^>]*>현재 페이지 기준/);
    assert.match(rows, /href="\/tender\/3"[^>]*>출처 2곳<\/a>/);
    assert.doesNotMatch(rows, /<img>|출처 1곳/);
    """)


def test_user_search_and_page_turn_scroll_after_render():
    run_search("""
    const page = await openSearch();
    const results = page.fields['search-results'];
    assert.ok(!results.scrolls);
    page.set('min-price', '10000');
    await page.searchTenders();
    assert.equal(results.scrolls, 1);
    await page.searchTenders(1);
    assert.equal(results.scrolls, 2);
    await page.searchTenders(2, true);
    assert.equal(results.scrolls, 3);
    await page.searchTenders(1, true);
    assert.equal(results.scrolls, 4);
    """)


def test_url_restore_does_not_scroll_even_on_later_pages():
    run_search("""
    for (const url of ['?include_keywords=교육', '?page=3', '?use_interest=1&page=3',
        '?unknown_deadline=1', '?filter=new']) {
        const page = await openSearch(url);
        assert.ok(page.last(), url);
        assert.ok(!page.fields['search-results'].scrolls, url);
    }
    """)


def test_usage_marks_executions_but_not_paging_back_to_first_page():
    run_search("""
    const page = await openSearch();
    await page.searchTenders();
    await page.searchTenders(2, true);
    await page.searchTenders(1, true);
    await page.searchTenders(1);
    // 빈 주소의 첫 목록과 쪽 이동은 이용자가 실행한 검색에 넣지 않는다.
    assert.deepEqual(page.searchActions, [false, true, false, false, true]);
    """)


def test_search_link_restores_exact_request_once():
    run_search("""
    const page = await openSearch('?include_keywords=기획%2B교육&regions=서울');
    assert.equal(page.last().get('include_keywords'), '기획+교육');
    assert.equal(page.last().get('regions'), '서울');
    for (const [id, value] of [['exclude-keywords','행사 & 광고'], ['status-filter','사전규격'],
        ['notice-kind','모집·공모'], ['include-expired',true], ['show-result-notices',true],
        ['announced-date-from','2026-11-01'], ['deadline-date-to','2026-12-22'],
        ['min-price','123.5'], ['max-price','987'], ['demand-agency-include','교육청'],
        ['demand-agency-exclude','학교']]) page.set(id, value);
    await page.searchTenders(3, true);
    const back = await openSearch(page.url());
    assert.deepEqual([...back.last()], [...page.last()]);
    assert.equal(back.fields['mobile-search-input'].value, '기획+교육');
    assert.equal(back.fields['min-price'].value, '123.5');
    assert.deepEqual(back.searchActions, [false]);
    back.resetFilters();
    back.set('include-unknown', false);
    await back.searchTenders();
    assert.deepEqual([...(await openSearch(back.url())).last()], [...back.last()]);
    back.set('unknown-deadline', true);
    await back.searchTenders();
    assert.deepEqual([...(await openSearch(back.url())).last()], [...back.last()]);
    assert.equal((await openSearch('?other=1')).last(), undefined);
    const interest = await openSearch('?use_interest=1');
    await interest.searchTenders(2, true);
    assert.equal(interest.last().get('include_keywords'), '개인 관심어');
    assert.equal(new URLSearchParams(interest.url()).has('include_keywords'), false);
    assert.deepEqual([...(await openSearch(interest.url())).last()], [...interest.last()]);
    """)


def test_new_dashboard_preset_includes_only_yesterday_and_today_even_on_monday():
    run_search(r"""
    const RealDate = Date;
    global.Date = class extends RealDate {
        constructor(...args) { super(...(args.length ? args : ['2026-12-20T16:00:00Z'])); }
    };
    const page = await openSearch('?filter=new');
    assert.equal(page.last().get('announced_date_from'), '2026-12-20');
    assert.equal(page.last().get('announced_date_to'), '2026-12-21');
    assert.equal(page.fields['result-count'].textContent, '전체 0건');
    """)


def test_restored_amount_chip_and_removal_preserve_other_filters():
    run_search("""
    const page = await openSearch('?page=3&min_price=100000000&include_keywords=교육');
    assert.match(page.chips(), />1억 이상</);
    assert.doesNotMatch(page.chips(), /∞|10,000만원/);
    page.removeFilter('amount');
    await new Promise(setImmediate);
    assert.equal(page.last().get('page'), '1');
    assert.equal(page.last().get('include_keywords'), '교육');
    assert.ok(!page.last().has('min_price'));
    assert.doesNotMatch(page.chips(), /1억 이상/);
    """)
