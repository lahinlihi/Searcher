"""현재 기간과 직전 기간을 같은 기준으로 대조. 운영 자료나 외부 서비스는 쓰지 않는다."""
from datetime import date, datetime, timedelta
import json

import pytest

from market.trends import build_trends


TODAY = date(2026, 12, 14)


def ago(days):
    return datetime(2026, 12, 14) - timedelta(days=days)


def test_direct_editions_do_not_recount_or_revive_cancelled_lots(app, make_tender):
    def post(n, state, days):
        return make_tender(tender_number='FEED:ex_service:202611805-' + n,
                           source_site='도로공사', announced_date=ago(days), status=state)
    post('1-1', '일반', 5)
    post('1-2', '취소공고', 0)
    post('2-1', '일반', 4)
    latest = post('2-2', '변경공고', 2)
    data = build_trends(1, today=TODAY, common_only=False, scope='direct')
    assert data['total'] == 1
    assert data['fields'][0]['samples'][0]['id'] == latest.id


def test_period_boundaries_and_new_sources(app, make_tender):
    for days in (0, 1, 7, 8, 14, 15):
        make_tender(announced_date=ago(days), deadline_date=None)
    make_tender(announced_date=ago(1), source_site='신설 채널')
    make_tender(announced_date=ago(1), is_duplicate=True)
    make_tender(announced_date=None)
    result = build_trends(1, today=TODAY)
    assert result['start'] == '2026-12-07' and result['end'] == '2026-12-13'
    assert result['previous_start'] == '2026-11-30' and result['previous_end'] == '2026-12-06'
    assert result['total'] == result['previous'] == result['unknown_deadline'] == 2
    assert result['all_sources'] == 2 and result['common_sources'] == result['excluded'] == 1
    assert [x['count'] for x in result['daily']] == [1, 0, 0, 0, 0, 0, 1]
    assert all(x['previous'] == x['count'] for x in result['daily'])
    assert build_trends(1, today=TODAY, common_only=False)['total'] == 3
    assert build_trends(1, days=30, today=TODAY, common_only=False)['total'] == 6
    json.dumps(result, allow_nan=False)


def test_stages_keep_only_valid_change_and_empty_denominator(app, make_tender):
    for stage in ('사전규격', '재공고', '변경공고', '취소공고', '결과공고'):
        make_tender(announced_date=ago(2), status=stage)
    make_tender(announced_date=ago(2), title='[취소공고] 교육 위탁')
    make_tender(announced_date=ago(2), title='아직모르는낱말')
    response = build_trends(1, common_only=False, today=TODAY)
    assert response['total'] == response['unclassified'] == 2
    assert response['changed'] == 1
    assert sum(i['count'] for i in response['stages']) == 6
    assert response['fields'][0]['previous_share'] is None
    assert response['fields'][0]['bookmark_share'] is None
    assert build_trends(1, today=TODAY)['total'] == 0
    assert response['topics'] == []


def test_interest_is_personal_and_attached_to_representative(app, make_user, make_tender, bookmark):
    user, other = make_user(), make_user()
    fields = dict(title='주거 공간 설계 용역', agency='한국철도공사', deadline_date=ago(-4))
    make_tender(**fields, announced_date=ago(2))
    copy = make_tender(**fields, source_site='알리오 공공기관 입찰공고', announced_date=ago(3))
    second = make_tender(announced_date=ago(1), title='평생교육 지원 사업')
    third = make_tender(announced_date=ago(10), title='탄소중립 연구 과제')
    bookmark(user, copy)
    bookmark(user, third)
    bookmark(other, second)
    result = build_trends(user.id, common_only=False, today=TODAY)
    assert result['total'] == 2
    assert result['bookmarked'] == result['previous_bookmarked'] == 1
    samples = [s for f in result['fields'] for s in f['bookmark_samples']]
    assert [s['id'] for s in samples] == [copy.id]
    assert samples[0]['url'] == f'/tender/{copy.id}'
    assert sum(i['count'] for i in result['fields']) == result['total']
    assert sum(i['bookmarked'] for i in result['fields']) == result['bookmarked']
    assert build_trends(other.id, common_only=False, today=TODAY)['previous_bookmarked'] == 0


def test_topics_can_be_unanticipated_and_show_repeat_contracts(app, make_tender):
    make_tender(announced_date=ago(8), title='도시광산 시범 과제')
    make_tender(announced_date=ago(10), title='교통 안내')
    for i in range(3):
        make_tender(announced_date=ago(2), agency=f'기관{i}', title='도시광산 통합관제센터 유지보수')
        make_tender(announced_date=ago(1), agency='한곳', title='한곳에치우친사업')
    make_tender(announced_date=ago(11), title='기타 개발')
    topics = {i['name']: i for i in build_trends(1, today=TODAY)['topics']}
    assert topics['도시광산']['count'] == topics['도시광산']['maintenance'] == 3
    assert topics['도시광산']['previous'] == 1
    assert topics['통합관제']['agencies'] == len(topics['통합관제']['samples']) == 3
    assert '한곳에치우친사업' not in topics


def test_empty_and_supported_periods(app):
    result = build_trends(1, days=30, today=TODAY)
    assert result['total'] == result['previous'] == result['all_sources'] == 0
    assert result['fields'] == result['topics'] == []
    assert len(result['daily']) == 30
    with pytest.raises(ValueError):
        build_trends(1, days=-1)
    with pytest.raises(ValueError):
        build_trends(None)


def test_later_reposting_does_not_become_growth(app, make_tender):
    values = dict(title='시스템 점검 용역', agency='한국철도공사', deadline_date=ago(-4))
    make_tender(announced_date=ago(8), **values)
    make_tender(announced_date=ago(1), source_site='알리오 공공기관 입찰공고', **values)
    result = build_trends(1, common_only=False, today=TODAY)
    assert (result['previous'], result['total']) == (1, 0)


def test_custom_dates_include_both_days_and_today(app, make_tender):
    for day in (0, 1, 2, 3, 4):
        make_tender(announced_date=ago(day).replace(hour=23, minute=59, second=59))
    d = build_trends(1, today=TODAY, start='2026-12-13', end='2026-12-14')
    assert (d['previous_start'], d['previous_end']) == ('2026-12-11', '2026-12-12')
    assert (d['total'], d['previous'], d['days']) == (2, 2, 2)
    assert d['partial_today'] and not d['empty_days']
    day = build_trends(1, today=TODAY, start='2026-12-12', end='2026-12-12')
    assert day['days'] == day['total'] == day['previous'] == 1 and not day['partial_today']


@pytest.mark.parametrize('bad', [
    'start=2026-01-01', 'end=2026-02-01', 'start=&end=', 'start=2026-02-29&end=2026-03-01',
    'start=2026-02-01&end=2026-01-31', 'start=2099-01-01&end=2099-01-02',
    'start=0001-01-01&end=0001-01-01', 'start=2026-01-01&end=2026-04-01',
    'days=7&start=2026-01-01&end=2026-01-01', 'mode=unsupported', 'scope=other',
    'field=' + 'a' * 100, 'start=20261105&end=20261125',
])
def test_bad_trend_request_is_rejected(bad, tenders_app, login, make_user, client):
    login(make_user('admin'))
    res = client.get('/api/trends?' + bad)
    assert res.status_code == 400 and res.get_json()['error']


def test_sources_and_disclosed_methods(app, make_tender):
    make_tender(announced_date=ago(1), title='피부특성 정보제공 플랫폼 고도화',
                extra_data=json.dumps({'pubPrcrmntLrgClsfcNm':'ICT 서비스', 'pubPrcrmntClsfcNm':'데이터서비스'}))
    make_tender(source_site='중소벤처 24', announced_date=ago(2), status='창업지원')
    make_tender(source_site='기관', title='낯선 이름', announced_date=ago(3), extra_data='not json')
    make_tender(source_site='경남테크노파크', title='마산 디지털 통합관제센터 구축사업 공동참여기관 모집',
                announced_date=ago(4), extra_data='[]')
    make_tender(source_site='기관', announced_date=ago(5), title='숲가꾸기', extra_data='{"notice_number":"개발"}')
    d = build_trends(1, today=TODAY, common_only=False, mode='popular')
    assert d['basis'] == dict(official=1, agency=1, inferred=2, unknown=1)
    assert sum(f['count'] for f in d['fields']) == d['total'] == sum(d['basis'].values())
    assert sum(item['count'] for item in d['daily']) == 5
    assert d['empty_days'] == 2 and d['previous_empty_days'] == 7
    field = next(f for f in d['fields'] if f['name'] == '정보화·디지털')
    assert field['basis']['official'] == field['basis']['inferred'] == 1
    assert any('데이터서비스' in r['original'] for r in field['samples'])
    direct = build_trends(1, today=TODAY, common_only=False, scope='direct', mode='popular', field=field['name'])
    assert direct['total'] == 4 and direct['topic_total'] == 1
    assert not direct['basis']['official'] and direct['basis']['agency'] == 1
    assert build_trends(1, today=TODAY, common_only=False, scope='g2b')['total'] == 1


def test_revision_crosses_period_and_preserves_first_date_and_interest(app, make_tender, make_user, bookmark):
    user = make_user()
    original = make_tender(tender_number='RNEW', announced_date=ago(8))
    latest = make_tender(tender_number='RNEW-001', announced_date=ago(1), status='변경공고', title='수정된 내용')
    bookmark(user, original)
    for root in ('CANCEL', 'OTHER'):
        make_tender(tender_number=root, announced_date=ago(4))
        make_tender(tender_number=root+'-001', announced_date=ago(3), status='변경공고')
    make_tender(tender_number='CANCEL-002', announced_date=ago(0), status='취소공고')
    d = build_trends(user.id, today=TODAY, common_only=False)
    assert d['total'] == d['previous'] == d['previous_bookmarked'] == d['changed'] == 1
    assert d['daily'][3]['count'] == 1 and d['daily'][6]['previous'] == 1
    old = build_trends(user.id, today=TODAY, start='2026-12-06', end='2026-12-06', common_only=False)
    assert old['fields'][0]['samples'][0]['id'] == latest.id
    assert old['fields'][0]['samples'][0]['changed'] and old['bookmarked'] == 1
    narrow = build_trends(user.id, today=TODAY, start='2026-12-13', end='2026-12-13', common_only=False)
    assert narrow['total'] == narrow['previous'] == 0


def test_cross_post_uses_official_field_on_earliest_day(app, make_tender):
    common = dict(title='동일 공고', agency='공기업', deadline_date=ago(-5))
    make_tender(**common, announced_date=ago(8), source_site='알리오 공공기관 입찰공고')
    make_tender(**common, announced_date=ago(6), extra_data='{"pubPrcrmntLrgClsfcNm":"ICT 서비스"}')
    d = build_trends(1, today=TODAY, common_only=False)
    assert not d['total'] and d['previous'] == 1
    assert d['fields'][0]['name'] == '정보화·디지털'


def test_cancelled_alio_and_reposted_go_to_history(app, make_tender):
    for num,title,status in [(92,'재해예방','일반'),(93,'[취소공고] 재해예방','취소공고'),
                             (94,'재해예방','일반'),(95,'재해예방(재공고)','변경공고')]:
        make_tender(title=title,status=status, source_site='알리오 공공기관 입찰공고',
                    announced_date=ago(3), deadline_date=ago(-1), tender_number=f'ALIO-{num}')
    d = build_trends(1, today=TODAY, common_only=False)
    assert d['total'] == 1 and not d['changed']
    assert next(s for s in d['stages'] if s['name'] == '재공고')['count'] == 1


def test_personal_visibility_across_periods_and_search_suggestions(
        tenders_app, client, make_user, login, make_tender, make_prefs, bookmark):
    from database import Tender, Filter, db
    me, other = make_user('admin'), make_user('admin')
    pref = make_prefs(me, exclude=['청소'])
    make_prefs(other, exclude=['다른사람전용'])
    db.session.add(Filter(name='개인', user_id=me.id, exclude_keywords='["시설업무"]'))
    db.session.commit()
    for when in (datetime.now() - timedelta(days=1), datetime.now() - timedelta(days=8)):
        for title, category in [('청 소사업', '시설물관리 및 청소서비스'), ('건물 관리', '시설물관리 및 청소서비스'),
                              ('자원 선별', '폐기물 처리 및 재활용서비스')]:
            t = make_tender(title=title, announced_date=when,
                            extra_data=json.dumps({'pubPrcrmntLrgClsfcNm': category}))
            bookmark(me, t)
    route = '/api/trends/preferences'
    payload = dict(fields=['폐기물·재활용'], keywords=['청소', '청 소'])
    assert client.put(route, json=payload).status_code in (401,403)
    login(me)
    def read(args=''):
        return client.get('/api/trends?mode=popular'+args).get_json()
    before = read()
    assert set(before['visibility']['suggested']) == {'청소','시설업무'}
    assert before['total'] == 3
    assert client.put(route, json=payload).get_json()['keywords'] == ['청소']
    filtered = read()
    assert filtered['total'] == filtered['previous'] == filtered['bookmarked'] == 1
    assert filtered['visibility']['hidden_count'] == filtered['visibility']['previous_hidden_count'] == 2
    assert filtered['fields'][0]['name'] == '시설관리·청소' and filtered['fields'][0]['share'] == 100
    assert all(t['name'] != '청소' for t in filtered['topics'])
    assert read('&show_hidden=1')['total'] == 3 and read()['total'] == 1
    login(other)
    assert read()['total'] == 3 and read()['visibility']['suggested'] == ['다른사람전용']
    login(me)
    assert client.put(route, json=dict(fields=['시설관리·청소','폐기물·재활용'], keywords=[])).status_code == 200
    assert read()['total'] == 0 and '시설관리·청소' in read()['visibility']['available_fields']
    assert client.put(route, json=dict(fields=[], keywords=[])).status_code == 200
    assert read()['total'] == 3 and pref.get_exclude_keywords() == ['청소'] and Tender.query.count()==6


def test_invalid_visibility_cannot_clear_an_existing_setting(tenders_app, client, login, make_user):
    login(make_user('admin'))
    path = '/api/trends/preferences'
    assert client.put(path, json=dict(fields=[], keywords=['기존'])).status_code == 200
    for payload in [None, {}, {'fields':[]}, {'user_id':4, 'fields':[], 'keywords':[]},
                    dict(fields=[], keywords='틀림'),dict(fields=[], keywords=['-']),
                    dict(fields=[], keywords=['길'*41]), dict(fields=[None], keywords=[])]:
        assert client.put(path, json=payload).status_code == 400
    assert client.get('/api/trends').get_json()['visibility']['keywords'] == ['기존']


@pytest.mark.parametrize('title, hidden', [
    ('소방청 소셜미디어 운영', False), ('청소년수련원 위탁운영', False),
    ('경인지방우정청 소방시설점검', False), ('아동·청소년 지원사업', False),
    ('청소년수련원 청소용역', True), ('청 소사업', True), ('공공청사 청소 업무', True)
])
def test_cleaning_keyword_is_not_youth(title, hidden):
    from market.visibility import visibility_rule
    from market.fields import classify
    match = visibility_rule(dict(fields=[], keywords=['청소']))
    assert match('기타', title) == hidden
    if '소방시설점검' not in title:
        assert (classify('기관', title, {})['field'] == '시설관리·청소') == hidden


def test_linked_seoul_revision_uses_number_not_title(app, make_tender):
    for number, sign in [('R26BK01849752','정정공고'), ('R26BK01895299','취소공고')]:
        make_tender(title='선택적 복지제도', tender_number=number, announced_date=ago(5),
                    extra_data='{"pubPrcrmntLrgClsfcNm":"ICT 서비스"}')
        make_tender(title='변경된 제목 ('+sign+')', source_site='서울특별시 입찰공고', announced_date=ago(4),
                    url=f'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo={number}&bidPbancOrd=001&pbancType=pbanc')
    d = build_trends(1, today=TODAY, common_only=False)
    assert d['total'] == d['changed'] == d['basis']['official'] == 1
    assert d['fields'][0]['samples'][0]['title'] == '변경된 제목 (정정공고)'
    assert d['daily'][2]['count'] == 1
    direct = build_trends(1, today=TODAY, common_only=False, scope='direct')
    assert direct['total'] == 1 and direct['basis']['official'] == 0


def test_overview_skips_keyword_ranking_and_respects_new_records(tenders_app, make_tender, login,
                                                                   make_user, client, monkeypatch):
    from market import trends
    login(make_user('admin'))
    calls = []
    original = trends.rank_topics

    def counted(*args, **kwargs):
        calls.append(args[-1])
        return original(*args, **kwargs)

    monkeypatch.setattr(trends, 'rank_topics', counted)
    make_tender(announced_date=datetime.now() - timedelta(days=1), title='돌봄 서비스')
    url = '/api/trends?common=0&mode=popular'
    brief = client.get(url + '&topics=0').get_json()
    assert not calls and brief['topics'] is None
    full = client.get(url).get_json()
    assert calls == ['popular'] and full['topics']
    assert {**full, 'topics': None} == brief
    make_tender(announced_date=datetime.now() - timedelta(days=1), title='통합 교육')
    second = client.get(url + '&topics=0').get_json()
    assert second['total'] == brief['total'] + 1
    assert client.get(url + '&topics=bad').status_code == 400


def test_topics_requested_once_and_failure_does_not_block_other_tabs():
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js 미설치')
    script = r"""
    const assert = require('node:assert/strict');
    const requests = [], fields = {};
    const element = () => ({
        addEventListener(type, fn) { this[type] = fn; },
        querySelector(sel) { return fields[sel] ??= element(); },
        querySelectorAll() { return []; },
        replaceChildren() {}
    });
    const root = element();
    global.document = {getElementById: () => root};
    global.location = {search: ''};
    global.window = element();
    global.history = {replaceState() {}};
    global.matchMedia = element;
    global.fetch = (url, {signal}) => new Promise((resolve, reject) => requests.push({url, signal, reject}));
    require('./static/js/trends.js');
    const click = view => {
        const target = {dataset: {view}, closest: sel => sel === 'button, a' ? target : null};
        root.click({preventDefault() {}, target});
    };
    assert.match(requests[0].url, /topics=0/);
    click('interest');
    assert.equal(requests.length, 1);
    click('topics');
    click('topics');
    click('topics');
    assert.equal(requests.length, 2);
    assert.ok(requests[0].signal.aborted);
    assert.doesNotMatch(requests[1].url, /topics=0/);
    requests[1].reject(new Error('test failure'));
    setImmediate(() => {
        click('overview');
        assert.equal(requests.length, 3);
        assert.match(requests[2].url, /topics=0/);
        window['trend-visibility-change']();
        assert.ok(requests[2].signal.aborted);
        assert.equal(requests.length, 4);
    });
    """
    subprocess.run([node, '-e', script], cwd=Path(__file__).resolve().parents[1], check=True, timeout=10)


def test_hide_one_trend_topic_is_personal_and_reversible(
        tenders_app, client, make_user, login, make_tender, bookmark):
    me, other = make_user('admin'), make_user('admin')
    row = make_tender(title='정보시스템 유지보수', announced_date=datetime.now() - timedelta(days=1))
    bookmark(me, row)
    url = '/api/trends/hidden-topics'
    change = dict(topic='유지보수', hidden=True)
    def read(extra=''):
        return client.get('/api/trends?common=0&mode=popular' + extra).get_json()
    def names(report):
        return {t['name'] for t in report['topics']}

    assert client.put(url, json=change).status_code in (401, 403)
    login(me)
    assert client.put('/api/trends/preferences', json=dict(fields=[], keywords=['도시광산'])).status_code == 200
    before = read()
    for body in [None, {}, {**change, 'user_id': other.id}, {**change, 'hidden': 'false'},
                 {**change, 'topic': []}, {**change, 'topic': ' '}, {**change, 'topic': '가' * 41}]:
        assert client.put(url, json=body).status_code == 400
    for _ in range(2):
        reply = client.put(url, json=change)
        assert reply.status_code == 200 and 'no-store' in reply.headers['Cache-Control']
    after = read()
    assert after['visibility']['hidden_topics'] == ['유지보수']
    assert names(after) == {'정보시스템'}
    assert not after['topics'][0]['related']
    assert after['visibility']['keywords'] == ['도시광산']
    for key in ('total', 'topic_total', 'previous', 'bookmarked', 'daily', 'fields'):
        assert after[key] == before[key]
    assert names(read('&show_hidden=1')) == names(before) == {'유지보수', '정보시스템'}
    assert names(read('&days=30')) == {'정보시스템'}
    login(other)
    assert names(read()) == names(before) and not read()['visibility']['hidden_topics']
    login(me)
    assert client.put(url, json={**change, 'topic': '정보시스템'}).status_code == 200
    assert not read()['topics']
    for _ in range(2):
        assert client.put(url, json={**change, 'hidden': False}).status_code == 200
    assert names(read()) == {'유지보수'}
    assert read()['visibility']['hidden_topics'] == ['정보시스템']


def test_market_work_groups_preserve_full_paths_basis_and_periods(app, make_tender, make_user, bookmark):
    def bid(day, large, middle, detail, title='위탁업무'):
        return make_tender(announced_date=ago(day), title=title, extra_data=json.dumps(dict(
            pubPrcrmntLrgClsfcNm=large, pubPrcrmntMidClsfcNm=middle, pubPrcrmntClsfcNm=detail)))
    ict = '정보화·디지털'
    prev = bid(9, 'ICT 서비스', '운영 및 유지관리', '운영위탁서비스')
    bid(9, 'ICT 서비스', '시스템 개발', '개발서비스')
    bid(2, 'ICT 서비스', '운영 및 유지관리', '운영위탁서비스')
    bid(1, 'ICT 서비스', '운영 및 유지관리', '전산장비유지관리서비스')
    bid(1, '기술용역', '기타', '자문서비스')
    bid(3, 'ICT 서비스', '기타', '자문서비스')
    bid(5, 'ICT 서비스', '', '데이터서비스')
    make_tender(announced_date=ago(2), source_site='일반기관', title='정보시스템 유지보수')
    me, other = make_user(), make_user()
    bookmark(me, prev)
    def report(uid, **opts):
        return build_trends(uid, common_only=False, today=TODAY, mode='popular', **opts)
    data = report(me.id)
    assert data['work_groups'] == report(other.id)['work_groups']
    assert (data['total'], data['previous']) == (6, 2)
    groups = {tuple(r['path']): (r['count'], r['previous']) for r in data['work_groups']}
    assert groups[ict, '운영 및 유지관리'] == (2, 1)
    assert groups[ict, '운영 및 유지관리', '운영위탁서비스'] == (1, 1)
    assert groups[ict, '기타'] == groups['기술용역', '기타'] == (1, 0)
    assert groups[ict, '기타', '자문서비스'] == groups['기술용역', '기타', '자문서비스'] == (1, 0)
    assert groups[ict, '시스템 개발', '개발서비스'] == (0, 1)
    assert groups[ict, '', '데이터서비스'] == (1, 0)
    assert sum(t[0] for p,t in groups.items() if len(p)==2) == 4
    assert sum(t[0] for p,t in groups.items() if len(p)==3) == 5
    assert not report(me.id, scope='direct')['work_groups']
    selected = report(me.id, field=ict, middle='운영 및 유지관리', detail='운영위탁서비스')
    assert (selected['topic_total'], selected['topic_previous']) == (1, 1)
    assert selected['topics'][0]['count'] == 1
    assert report(me.id, field=ict, middle='운영 및 유지관리')['topic_total'] == 2
    assert report(me.id, field=ict, detail='데이터서비스')['topic_total'] == 1
    assert report(me.id, field=ict)['topic_total'] == 5


def test_work_group_selection_requires_valid_parent(tenders_app, client, login, make_user):
    login(make_user('admin'))
    for args in ('middle=abc', 'detail=abc', 'field=abc&middle=' + 'a'*101):
        assert client.get('/api/trends?' + args).status_code == 400


def test_work_table_switching_filters_and_sorting():
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js 미설치')
    script = r"""
    const assert = require('node:assert/strict');
    global.location = {search: ''};
    global.window = {};
    global.safeHtml = s => String(s).replaceAll('<', '&lt;');
    require('./static/js/trend-work.js');
    const w = window.trendWork;
    const row = (path, count, previous) => ({path, count, previous, samples: []});
    const report = {total: 50, previous: 40,
        fields: [{name:'디지털', count:40, previous:30}, {name:'기술용역', count:10, previous:10}],
        work_groups: [row(['디지털','기타'],5,3),row(['기술용역','기타'],6,9),
            row(['디지털','관리'],20,25),row(['디지털','관리','장비'],13,24),
            row(['디지털','관리','위탁'],7,1),row(['디지털','기타','<예시>'],5,3)]};
    let t = w.table(report);
    assert.deepEqual(t.rows.map(r => r.count), [5,6,20]);
    assert.match(t.html, /19건/);
    w.set('sort', 'count');
    assert.deepEqual(w.table(report).rows.map(r => r.count), [20,6,5]);
    w.set('sort', 'growth');
    w.set('level', 'detail');
    w.set('parent', '디지털');
    w.set('branch', '관리');
    t = w.table(report);
    assert.deepEqual(t.rows.map(r => r.name), ['위탁','장비']);
    assert.deepEqual(t.rows[0].path, ['디지털','관리','위탁']);
    w.set('parent', '기술용역');
    assert.equal(w.table(report).rows.length, 0);
    w.set('level','large');
    assert.equal(w.table(report).rows.length, 2);
    assert.equal(report.fields[0].name, '디지털');
    const samples = [1, 2, 3, 4].map(id => ({id}));
    assert.deepEqual(w.examples({samples}, [{samples}, {samples:[{id:7}]}, {samples:[]}])
        .map(t => t.id), [1, 7, 2, 3]);
    """
    subprocess.run([node, '-e', script], cwd=Path(__file__).resolve().parents[1], check=True, timeout=10)


def test_top_issuer_is_compared_against_the_same_issuer_in_both_periods():
    from market.trends import _work_groups
    def rows(issuers):
        return [dict(field='정보화·디지털', middle='운영 및 유지관리', detail='운영위탁서비스',
                     basis='official', agency=issuer, id=i) for i, issuer in enumerate(issuers)]
    now = rows(['한전KDN(주)'] * 37 + ['한전 KDN'] + ['시청'] * 13 + ['도청', '미상'])
    old = rows(['한전KDN'] * 10 + ['도청'] * 17)
    for group in _work_groups((now, old)):
        assert (group['count'], group['previous']) == (53, 27)
        assert (group['agencies'], group['previous_agencies']) == (3, 2)
        assert group['leader'] == dict(name='한전KDN(주)', count=38, previous=10)
        assert [r['agency'] for r in group['samples'][:3]] == ['한전KDN(주)', '시청', '도청']
    for group in _work_groups((rows(['기타', '미상']), old)):
        assert group['agencies'] == 0 and group['leader'] is None
    for group in _work_groups(([], old)):
        assert group['count'] == 0 and group['previous_agencies'] == 2 and group['leader'] is None
