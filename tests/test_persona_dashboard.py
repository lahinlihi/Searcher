"""제안 담당자의 추천 → 상세검색·상세 → 관심공고 흐름."""
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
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


def test_numeric_keywords_score_only_as_separate_tokens_and_stay_hidden(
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
    for item, raw_score, displayed in [(tender, 14.1, ['5G', '3D']), (only_number, 7.1, [])]:
        row = rows[item.id]
        assert scoring._score_and_type(item, keywords)[2] == raw_score
        assert [m['keyword'] for m in row['score_matches']] == displayed
        assert row['score_matches'] == scoring.explain_keywords(item, keywords)
        assert row['matched_keywords'] == displayed


@pytest.mark.parametrize('word,title,weight', [
    ('AI', 'AI 기반', 2.0), ('AI', '생성형ai', 1.5), ('AI', 'AI·데이터', 2.0),
    ('AI', '(AI)', 1.0), ('AI', '생성형AI기반', 1.0), ('AI', 'AI_SW', 1.5),
    ('AI', 'Dubai AI', 2.0), ('IT', 'ITS / IT서비스', .75), ('MD', '기획mD', .75),
    ('3D', '교육3D모형', .5), ('5G', '5g-산업', 1.0), ('R&D', 'XR&D센터', .5),
    ('행사', '지역행사', .75), ('행사', '여행사 행사 운영', 1.0),
    ('행사', '행사대행사 선정', .75), ('행사', '기념행사운영', .5),
    ('대행사', '운영대행사 선정', .75), ('행사', '대 행사', 1.0),
    ('행사', '국외영주권자등병사주거래여행사용역', 0),
    ('행사', '소셜미디어 운영대행사 선정', 0), ('행사', '주관대행사 모집', 0),
    ('행사', '시행사', 0), ('행사', '발행사', 0), ('행사', '통행사', 0), ('행사', '은행사', 0),
    ('IT', '지능형교통체계(ITS)', 0), ('AI', 'WHX … Dubai 부스', 0), ('MD', 'SMDP', 0),
    ('AI', 'MAIN', 0), ('AI', 'AI2', 0), ('AI', '3Ai', 0), ('5G', '15GHz', 0),
    ('AI', 'AI2027년 사업', 0), ('AI', 'A2027년I 교육', 0),
])
def test_keyword_boundaries_match_score_explanation_and_title(word, title, weight):
    import scoring
    from database import Tender

    tender = Tender(title=title, agency='조달청', created_at=datetime.now())
    matches = []
    raw = scoring._score_and_type(tender, [word], matches=matches)[2]
    assert (raw > 0) == bool(weight)
    assert matches == scoring.explain_keywords(tender, [word])
    assert [(m['keyword'], m['weight']) for m in matches] == ([(word, weight)] if weight else [])
    assert tender.to_dict([word])['matched_keywords'] == ([word] if weight else [])


def test_recommendation_keyword_boundaries_precede_type_score_and_paging(
        tenders_app, client, login, make_user, make_prefs, make_tender):
    from routes.tenders import _dashboard_rows
    import scoring

    user = make_user()
    make_prefs(user, interest=['IT', 'AI', '행사', '60', 'MD', '역량강화'])
    login(user)
    rejected = ['여행사 운영 용역', '소셜미디어 운영대행사 선정', 'ITS 구축', 'Dubai 부스',
                'SMDP 운영 용역', '[G012606000] 사업 운영 용역', 'A-I 교육 운영']
    kept = ['생성형AI 교육', '행사 운영대행사 선정', 'IT·MD 교육', '60', '역량 강화 교육 운영']
    for title in rejected + kept:
        make_tender(title=title)
    dashboard = client.get('/api/dashboard').json
    assert {r['title'] for r in dashboard['urgent_tenders']} == set(kept)
    assert dashboard['summary']['keyword_match'] == len(kept)
    similar = _dashboard_rows(datetime.now(), scoring.load_user_prefs(user.id), similar=True)
    assert {t.title for t in similar['urgent_tenders']} == set(rejected)
    assert {t['title'] for t in client.get('/api/tenders?use_interest=1').json['tenders']} == set(kept)
    # 상세검색에서 사용자가 직접 입력한 문자열의 부분 검색은 유지한다.
    assert client.get('/api/tenders?include_keywords=IT').json['total'] == 2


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
