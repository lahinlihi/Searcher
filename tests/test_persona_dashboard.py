"""제안 담당자의 추천 → 상세검색·상세 → 관심공고 흐름."""
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup


def test_new_count_is_search_total_before_paging(tenders_app, client, login, make_user, make_prefs, make_tender):
    user = make_user()
    make_prefs(user, interest=['교육'])
    login(user)
    today = datetime.now().date()
    yesterday = today - timedelta(days=1)
    make_tender(title='교육 운영', announced_date=datetime.combine(yesterday, datetime.min.time()))
    make_tender(title='공개 모집', bid_method=None, deadline_date=None)
    make_tender(title='접수 끝', deadline_date=datetime.now() - timedelta(days=1))
    make_tender(title='사업자 선정 결과 공고', status='결과공고')
    make_tender(title='중복', is_duplicate=True)
    make_tender(title='수의', bid_method='수의계약')
    make_tender(title='기한 밖', announced_date=datetime.now() - timedelta(days=3))
    result = client.get('/api/tenders', query_string={
        'announced_date_from': yesterday.isoformat(), 'announced_date_to': today.isoformat(), 'per_page': 1,
    }).get_json()
    assert len(result['tenders']) == 1 and result['total'] == 3
    assert client.get('/api/dashboard').get_json()['summary']['new_today'] == result['total']


def test_dashboard_uses_scored_matches_once(tenders_app, client, login, make_user, make_prefs,
                                           make_tender, monkeypatch):
    import scoring
    import relevance
    user = make_user()
    make_prefs(user, interest=['AI', '교육', '채용'])
    login(user)
    tender = make_tender(title='ai 교육 운영 용역')
    expected = relevance.Scorer(user.id).explain(tender)
    calls = []
    original = scoring._keyword_match_weight

    def counted(word, title):
        calls.append(word)
        return original(word, title)

    monkeypatch.setattr(scoring, '_keyword_match_weight', counted)
    row = client.get('/api/dashboard').get_json()['urgent_tenders'][0]
    assert row['score_matches'] == expected
    assert [x['keyword'] for x in expected] == ['AI', '교육']
    assert calls == ['AI', '교육']


def test_numeric_matches_do_not_become_display_keywords_or_change_scores(
        tenders_app, client, login, make_user, make_prefs, make_tender):
    import scoring

    user = make_user()
    prefs = make_prefs(user, interest=[60, '5G, 3D'])
    login(user)
    tender = make_tender(title='[A260586010] 5G 3D 지원')
    only_number = make_tender(title='60')
    keywords = prefs.get_interest_keywords()
    assert keywords == ['60', '5G', '3D']
    rows = {row['id']: row for row in client.get('/api/dashboard').json['urgent_tenders']}
    for item, raw_score, displayed in [(tender, 17.7, ['5G', '3D']), (only_number, 7.1, [])]:
        row = rows[item.id]
        assert scoring._score_and_type(item, keywords)[2] == raw_score
        assert [m['keyword'] for m in row['score_matches']] == displayed
        assert row['score_matches'] == scoring.explain_keywords(item, keywords)
        assert row['matched_keywords'] == displayed


def test_exclude_one_word_preserves_personal_preferences(app, client, login, make_user, make_prefs):
    from routes.settings import bp
    app.register_blueprint(bp)
    user, other = make_user(), make_user()
    prefs = make_prefs(user, interest=['교육', 'AI'], exclude=['공사'], budget_min=123)
    other_prefs = make_prefs(other, exclude=['기타'])
    login(user)
    for word in ('AI', 'ai'):
        response = client.post('/api/interest-keywords', json={'add_exclude_keyword': word})
        assert response.status_code == 200
    assert prefs.get_exclude_keywords() == ['공사', 'AI']
    assert prefs.get_interest_keywords() == ['교육', 'AI'] and prefs.budget_min == 123
    assert other_prefs.get_exclude_keywords() == ['기타']


def test_history_uses_displayed_agency_and_explains_lookup(tenders_app, login, client, make_tender,
                                                         make_user, make_prefs):
    from routes.pages import bp
    tenders_app.register_blueprint(bp)
    tenders_app.jinja_env.globals.update(now=datetime.now, parse_g2b_dt=lambda s: None)
    tenders_app.jinja_env.filters.update(safe_url=lambda u: u or '#', format_price=str)
    user = make_user()
    make_prefs(user)
    login(user)
    name = '서울 교육청 & A+B/연구'
    tender = make_tender(agency='조달청', demand_agency=name)
    page = BeautifulSoup(client.get(f'/tender/{tender.id}').data, 'html.parser')
    link = page.find('a', string='이 기관의 계약 이력')
    assert link
    url = urlsplit(link['href'])
    assert url.path == '/awards' and parse_qs(url.query) == {'mode': ['agency'], 'q': [name]}
    description = page.find(id=page.find(id='history-toggle-btn')['aria-describedby']).get_text()
    assert '나라장터' in description and '외부' in description and '비슷한' in description


def test_recommendations_use_displayed_budget_before_paging_and_bypass_only_this_visit(
        tenders_app, client, make_tender, make_prefs, make_user, login):
    import json
    import missed_diagnosis

    user = make_user()
    prefs = make_prefs(user, interest=['교육'], budget_min=100_000_000, budget_max=200_000_000)
    login(user)

    def add(title, price=None, **extra):
        return make_tender(title=title + ' 교육 운영 용역', estimated_price=price,
                           extra_data=json.dumps(extra))

    small = add('소액', asignBdgtAmt='33,300,000')
    other = add('검증', notice_verification={'budget': '30000000'})
    too_big = add('초과', 150_000_000, presmptPrce='200000001')
    lower = add('하한', 90_000_000, asignBdgtAmt='100000000')
    upper = add('상한', 200_000_000)
    unknown = add('미정', 0)
    missing = add('미상')
    route = '/api/dashboard?fresh=1&limit=2'
    result = client.get(route).json
    assert result['totals']['urgent_tenders'] == 4
    assert result['budget_range'] == {'min': 100_000_000, 'max': 200_000_000}
    rows = result['urgent_tenders'] + client.get(route + '&offset=2').json['urgent_tenders']
    assert {t['id']: t['headline_price'] for t in rows} == {
        lower.id: 100_000_000, upper.id: 200_000_000, unknown.id: None, missing.id: None}
    relaxed = client.get(route + '&ignore_budget=1').json
    assert relaxed['totals']['urgent_tenders'] == 7
    assert client.get(route).json['totals']['urgent_tenders'] == 4
    assert prefs.get_budget_range() == result['budget_range']
    for tender in (small, other, too_big):
        assert '금액 범위 밖' in missed_diagnosis._interest_reasons(tender, {
            'interest_keywords': ['교육'], 'exclude_keywords': [], 'budget_range': result['budget_range']})


def test_non_procurement_detail_has_no_history(tenders_app, login, client, make_tender, make_user, make_prefs):
    from routes.pages import bp
    tenders_app.register_blueprint(bp)
    tenders_app.jinja_env.globals.update(now=datetime.now, parse_g2b_dt=lambda s: None)
    tenders_app.jinja_env.filters.update(safe_url=lambda u: u or '#', format_price=str)
    user = make_user()
    make_prefs(user)
    login(user)
    for title in ['컨설팅 지원사업', '문화예술강사 모집', '프로그램 참가팀 모집', '체납처분 공고']:
        row = make_tender(title=title, source_site='기타 채널')
        html = client.get(f'/tender/{row.id}').get_data(as_text=True)
        assert '수행이력 조회' not in html and '개찰·낙찰' not in html and 'history-toggle-btn' not in html
        assert 'bookmark-btn' in html
