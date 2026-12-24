"""실제 검색·추천·상세와 별도 SQLite 연결에서 같은 목록을 사용한다."""
from datetime import datetime, timedelta
import json
import sqlite3

import pytest

from database import Company, GoodsRuleSetting, db
from goods_rules import DEFAULT_RULES, load_rules

API = '/api/settings/goods'


@pytest.fixture
def web(tenders_app, client, make_user, login, make_prefs, fake_model):
    from routes import data, filters, pages, settings
    for mod in (data, filters, pages, settings):
        tenders_app.register_blueprint(mod.bp)
    tenders_app.jinja_env.globals.update(now=datetime.now, parse_g2b_dt=lambda s: None)
    tenders_app.jinja_env.filters.update(safe_url=lambda u: u or '#', format_price=str)
    user = make_user('moderator')
    make_prefs(user, interest=['지역'], exclude=['개인제외'])
    login(user)
    return user


def change(client, word, action='add', target='words', preview=False):
    result = client.post(API + ('/preview' if preview else ''), json={
        'word': word, 'action': action, 'list': target})
    assert result.status_code == 200, result.get_data(as_text=True)
    return result.json


def test_preview_and_legacy_edits(web, make_tender, client, make_user, login):
    for i in range(12):
        make_tender(title=f'지역 특강 {i} 운영 용역')
    make_tender(title='지역 특강 교육 운영')
    make_tender(title='지역 특강 구매')
    make_tender(title='지역 특강', is_duplicate=True)
    make_tender(title='지역 특강', deadline_date=None, announced_date=datetime.now() - timedelta(days=36))
    assert client.get('/settings/goods').status_code == 200
    preview = change(client, '특강', preview=True)
    assert preview['count'] == 12 and len(preview['examples']) == 10
    assert '특강' not in client.get(API).json['words']
    change(client, '특강')
    login(make_user('admin'))
    assert '특강' in client.get(API).json['words']
    assert change(client, '지역', target='exceptions', preview=True)['count'] == 13
    change(client, '지역', target='exceptions')
    assert not load_rules(web.id).reason('지역 특강')
    change(client, '지역', 'remove', 'exceptions')
    change(client, '특강', 'remove')
    change(client, '구매', 'remove')
    change(client, '교육', 'remove', 'exceptions')
    delta = json.loads(db.session.connection().exec_driver_sql('SELECT delta FROM goods_rules').scalar())
    assert delta['words'] == {'add': [], 'remove': ['구매']}
    assert delta['exceptions'] == {'add': [], 'remove': ['교육']}
    assert load_rules(web.id).reason('교육 버스 임차')
    assert not load_rules(web.id).reason('노트북 구매')
    assert client.post(API, json={'action': 'reset'}).json['words'] == list(DEFAULT_RULES.words)
    assert load_rules(web.id) is DEFAULT_RULES
    for word in [None, [], '', '  ', 'x' * 1000]:
        assert client.post(API, json=dict(action='add', list='words', word=word)).status_code == 400


def test_company_settings_and_cross_process_cache(web, client, make_user, login, make_tender):
    from scoring import business_type
    import tender_brief
    another = make_user('admin')
    peer = make_user('moderator')
    for key, members in [('a', [web, peer]), ('b', [another])]:
        co = Company(name=key, slug=key, plan_code='basic', seat_limit=5)
        db.session.add(co)
        db.session.flush()
        for member in members:
            member.company_id = co.id
    db.session.commit()
    row = make_tender(title='지역 마켓 운영 용역')
    with sqlite3.connect(db.engine.url.database) as conn:
        conn.row_factory = sqlite3.Row
        assert business_type(row, load_rules(web.id))[0] == '사업운영'
        assert [r['id'] for r in tender_brief.candidates(conn, {})] == [row.id]
        change(client, '마켓')
        assert business_type(row, load_rules(peer.id))[0] == '기타'
        assert load_rules(peer.id, conn=conn).match(row) == '마켓'
        assert not tender_brief.candidates(conn, {})
        login(another)
        assert '마켓' not in client.get(API).json['words']
        assert business_type(row, load_rules(another.id))[0] == '사업운영'
        assert client.get('/api/tenders').json['total'] == 1
        login(web)
        assert client.get('/api/tenders').json['total'] == 0
        change(client, '마켓', 'remove')
        assert business_type(row, load_rules(web.id))[0] == '사업운영'
        assert len(tender_brief.candidates(conn, {})) == 1


def test_toggle_counts_export_note_and_roles(web, client, make_user, login, make_tender, add_mark):
    visible = make_tender(title='지역 축제 운영 용역')
    hidden = make_tender(title='지역 축제 운영 물품 구매', status='사전규격',
                         deadline_date=datetime.now() + timedelta(days=1))
    add_mark(web, '테스트기관', 'key')
    data = client.get('/api/tenders').json
    assert [t['id'] for t in data['tenders']] == [visible.id]
    assert data['hidden_goods'] == 1 and sum(data['business_type_counts'].values()) == 1
    data = client.get('/api/tenders?include_goods=1&per_page=1').json
    assert (data['total'], data['hidden_goods'], data['pages']) == (2, 0, 2)
    assert data['business_type_counts']['유형 미분류'] == 1
    assert client.get('/api/tenders?business_types=행사운영').json['hidden_goods'] == 0
    item = client.get('/api/tenders?include_goods=1&business_types=유형 미분류').json['tenders'][0]
    assert item['goods_word'] == '구매'
    assert item['id'] == hidden.id and item['business_type'] == '기타'
    summary = client.get('/api/dashboard').json['summary']
    assert summary == dict(total=1, new_today=1, keyword_match=1, deadline_soon=0, pre_announcement=0)
    assert [t['id'] for t in client.get('/api/dashboard/key-agencies').json['items']] == [visible.id]
    assert hidden.title not in client.get('/api/export/csv').get_data(as_text=True)
    saved = client.post('/api/filters', json=dict(name='포함', include_goods=True, business_types=['유형 미분류']))
    assert saved.status_code == 201
    query = '?filter_id=' + str(saved.json['id'])
    assert [t['id'] for t in client.get('/api/tenders' + query).json['tenders']] == [hidden.id]
    page = client.get('/search' + query).get_data(as_text=True)
    assert 'data-goods="1"' in page and 'data-types="유형 미분류"' in page
    csv = client.get('/api/export/csv' + query).get_data(as_text=True)
    assert hidden.title in csv and visible.title not in csv
    assert client.get('/api/tenders' + query + '&include_goods=0').json['total'] == 0
    detail = f'/tender/{hidden.id}'
    html = client.get(detail).get_data(as_text=True)
    assert "추천과 검색에서 숨긴 공고입니다 · 검색의 '물품·공사 포함'을 켜면 보입니다" in html
    assert 'href="/settings/goods"' in html
    login(make_user())
    html = client.get(detail).get_data(as_text=True)
    assert '걸린 낱말: 구매' in html and 'href="/settings/goods"' in html
    view = client.get('/settings/goods').get_data(as_text=True)
    assert '건강검진' in view and '교육' in view and 'data-save' not in view and 'data-reset' not in view
    assert 'href="/settings/goods"' in page and '유형 없음' in page
    assert client.get(API).json['words'] == list(DEFAULT_RULES.words)
    for path in [API, API + '/preview']:
        assert client.post(path, json={'action': 'reset'}).status_code == 403


def test_default_removal_and_exceptions_do_not_override_personal_exclusions(web, client, make_tender):
    make_tender(title='지역 개인제외 교육 운영 용역')
    make_tender(title='지역 직원 교육 장비 구매')
    make_tender(title='지역 장비 구매')
    assert client.get('/api/dashboard').json['summary']['keyword_match'] == 0
    change(client, '구매', 'remove')
    assert client.get('/api/dashboard').json['summary']['keyword_match'] == 2
    assert client.get('/api/tenders?use_interest=1').json['total'] == 2
    assert client.get('/api/tenders').json['total'] == 3


def test_facility_work_is_hidden_from_search_and_recommendations(
        tenders_app, client, make_user, make_prefs, login, fake_model, make_tender):
    user = make_user()
    make_prefs(user, interest=['미화', '청소', '서버'])
    login(user)
    facilities = ('2027년 SW․AI교육거점센터', '○○교육원', '○○연구원', '○○교육청')
    tasks = (
        ('환경미화 용역', '미화'),
        ('청소 용역', '청소'),
        ('서버 구매', '구매'),
        ('운영서버 도입', '서버 도입'),
        ('서버 구축 사업', '서버 구축'),
    )
    expected = {}
    for facility in facilities:
        for task, reason in tasks:
            for title in (f'{facility} {task}', facility + task.replace(' ', '')):
                make_tender(title=title, agency='조달청')
                expected[title] = reason

    default = client.get('/api/tenders?per_page=40').json
    assert (default['total'], default['hidden_goods']) == (0, 40)
    assert default['tenders'] == []
    included = client.get('/api/tenders?include_goods=1&per_page=40').json
    assert (included['total'], included['hidden_goods']) == (40, 0)
    assert {t['title']: t['goods_word'] for t in included['tenders']} == expected
    dashboard = client.get('/api/dashboard').json
    assert dashboard['summary']['total'] == dashboard['summary']['keyword_match'] == 0
    assert not any(dashboard[key] for key in ('urgent_tenders', 'recent_tenders', 'pre_tenders'))


def test_old_company_spellings_merge_with_editable_server_defaults(web, client):
    delta = {'words': {'add': ['서버도입', '서버구축', '특 강', '특강'], 'remove': []},
             'exceptions': {'add': [], 'remove': []}}
    db.session.add(GoodsRuleSetting(scope_key='legacy', delta=json.dumps(delta)))
    db.session.commit()
    rules = load_rules(web.id)
    assert rules.words == DEFAULT_RULES.words + ('특 강',)
    assert rules.reason('서버도입부 검토') is None
    assert rules.reason('서버 구축 사업') == '서버 구축'
    change(client, '서버구축', 'remove')
    assert load_rules(web.id).reason('서버 구축 사업') is None
    assert load_rules(web.id).reason('서버도입') == '서버 도입'
    change(client, '서버구축')
    assert load_rules(web.id).reason('서버구축사업') == '서버 구축'


def test_snapshot_key_and_custom_exceptions(web, client, make_tender):
    import tender_brief as tb

    row = make_tender(title='지역 교류 프로그램 운영 용역')
    with sqlite3.connect(db.engine.url.database) as conn:
        conn.row_factory = sqlite3.Row
        tb.save_preset(conn, dict(include_keywords=['지역']))
        first = tb.build_section_cached(conn)
        assert not first['cached'] and first['count'] == 1
        assert tb.build_section_cached(conn)['cached']
        change(client, '교류')
        assert not tb.build_section_cached(conn)['count']
        change(client, '지역', target='exceptions')
        restored = tb.build_section_cached(conn)
        assert not restored['cached'] and restored['count'] == 1
        assert restored['items'][0]['type'] == '사업운영'
        assert not load_rules(web.id, conn=conn).match(row)
        change(client, '', 'reset', 'exceptions')
        assert load_rules(web.id, conn=conn).match(row) == '교류'


def test_literal_added_word_is_reversible(web, client, make_tender):
    make_tender(title='지역 [A+] 프로젝트 운영')
    make_tender(title='지역 A 프로젝트 운영')
    assert change(client, '[A+]', preview=True)['count'] == 1
    change(client, '[A+]')
    assert client.get('/api/tenders').json['total'] == 1
    change(client, '[a+]', 'remove')
    assert client.get('/api/tenders').json['total'] == 2


def test_counted_kinds_and_assets_are_editable_default_reasons(web, client, make_tender):
    examples = {'지역 전선 외 3종': '종', '지역 토지 매각': '매각', '지역 공유재산 대부 입찰': '대부',
                '지역 매장 임대 입찰': '임대 입찰', '지역 임대사업자 모집': '임대사업자 모집',
                '지역 매점 사용·수익허가': '사용수익허가', '지역 주차장 사용허가 입찰': '사용허가'}
    for title in examples:
        make_tender(title=title)
    kept = make_tender(title='지역 임대주택 관리 용역')
    assert [t['id'] for t in client.get('/api/dashboard').json['urgent_tenders']] == [kept.id]
    found = client.get('/api/tenders?include_goods=1').json['tenders']
    assert {t['title']: t['goods_word'] for t in found if t['id'] != kept.id} == examples
    for title, word in examples.items():
        assert change(client, word, 'remove', preview=True)['restored'] == 1
        change(client, word, 'remove')
        assert load_rules(web.id).reason(title) is None
        if word == '종':
            assert load_rules(web.id).reason(title + ' 구매') == '구매'
        change(client, word)
        assert load_rules(web.id).reason(title) == word
    change(client, '지역', target='exceptions')
    assert client.get('/api/tenders').json['hidden_goods'] == 0


def test_counted_goods_use_company_defaults_and_overrides(web, client, make_tender, make_user, login):
    other = make_user('admin')
    for slug, user in [('a', web), ('b', other)]:
        company = Company(name=slug, slug=slug, plan_code='basic', seat_limit=5)
        db.session.add(company)
        db.session.flush()
        user.company_id = company.id
    db.session.commit()
    item = make_tender(title='지역 롤러베어링 외 1품목')
    service = make_tender(title='지역 차륜 8품목 점검 용역')
    assert [t['id'] for t in client.get('/api/dashboard').json['urgent_tenders']] == [service.id]
    assert client.get('/api/tenders').json['hidden_goods'] == 1
    included = client.get('/api/tenders?include_goods=1').json['tenders']
    assert next(t for t in included if t['id'] == item.id)['goods_word'] == '품목'
    assert change(client, '품목', 'remove', preview=True)['count'] == 1
    change(client, '품목', 'remove')
    assert load_rules(web.id).match(item) is None
    assert load_rules(web.id).reason('차륜 1품목 구매') == '구매'
    assert client.get('/api/tenders').json['total'] == 2
    assert load_rules(other.id).match(item) == '품목'
    change(client, '품목')
    assert load_rules(web.id).match(item) == '품목'
    assert load_rules(web.id).reason('품목 선정') is None
    change(client, '롤러베어링', target='exceptions')
    assert load_rules(web.id).match(item) is None
    change(client, '점검')
    assert load_rules(web.id).match(service) == '점검'
    login(other)
    assert client.get('/api/tenders').json['hidden_goods'] == 1
