"""상세검색 표현식, 저장 필터와 사업 유형을 같은 임시 DB에서 대조한다."""
import json

import pytest

from database import Filter, db


@pytest.fixture
def search(tenders_app, client, make_user, make_prefs, login, fake_model, tmp_path, monkeypatch):
    import relevance

    monkeypatch.setattr(relevance, 'SETTINGS_FILE', str(tmp_path / 'settings.json'))
    user = make_user()
    make_prefs(user, interest=['AI 교육'])
    login(user)

    def get(**params):
        result = client.get('/api/tenders', query_string=params)
        assert result.status_code == 200, result.json
        return result.json

    return get, user


@pytest.mark.parametrize(('expression', 'matches'), [
    ('AI 교육', {0, 1, 2, 3}),
    ('  aI  \t 교육   ', {0, 1, 2, 3}),
    ('교육+AI', {0, 1, 2, 3}),
    ('역량강화   교육', {1, 4}),
    ('"AI 교육"', {0}),
    ('"AI 교육" + 운영, 역량강화', {0, 1, 4}),
    ('"AI,교육+기초"', {3}),
    ('"100%_수행"', {6}),
])
def test_words_and_literal_phrases(search, make_tender, expression, matches):
    get, _ = search
    titles = ['ai 교육 운영', '교육 역량강화 Ai 심화', 'AI·교육', 'AI,교육+기초',
              '역량강화 직무 교육', '교육 공고', '100%_수행', '100회 수행']
    for title in titles:
        make_tender(title=title)
    result = get(include_keywords=expression)
    assert {t['title'] for t in result['tenders']} == {titles[i] for i in matches}
    assert result['total'] == len(matches)


def test_presets_combine_entries_and_apply_same_exclusions(search, make_tender, tenders_app, client):
    from routes.filters import bp
    tenders_app.register_blueprint(bp)
    get, user = search
    for title in ['교육 심화 AI 운영', 'AI 교육 기초 과정 운영', 'AI 교육 기초 심화 과정 운영', 'AI 교육']:
        make_tender(title=title)
    preset = Filter(name='실습', user_id=user.id, include_keywords=json.dumps(['AI 교육', '운영']),
                    exclude_keywords=json.dumps(['"기초 과정"']))
    db.session.add(preset)
    db.session.commit()
    manual = get(include_keywords='AI+교육 운영', exclude_keywords='"기초 과정"')
    assert manual['total'] == 2
    assert get(filter_id=preset.id) == manual
    assert get(include_keywords='AI 교육 운영', exclude_keywords='과정 기초')['total'] == 1

    # 새 프리셋은 쉼표가 있는 식 전체를 한 항목으로 전달한다.
    expression = '"AI 교육 기초", 심화 운영'
    saved = client.post('/api/filters', json={'name': '대안', 'include_keywords': [expression]})
    assert saved.status_code == 201
    manual = get(include_keywords=expression)
    assert manual['total'] == 3
    assert get(filter_id=saved.json['id']) == manual


def test_interest_button_keeps_literal_keyword_matching(search, make_tender):
    get, _ = search
    make_tender(title='교육 심화 AI')
    make_tender(title='AI 교육')
    assert get(include_keywords='AI 교육')['total'] == 2
    assert get(include_keywords='AI 교육', use_interest=1)['total'] == 1


def test_facet_counts_after_other_filters_before_type_and_pagination(search, make_tender):
    get, _ = search
    for title in ['AI 교육 운영', 'AI 컨설팅', 'AI 기초 교육', 'AI 직무교육기관 운영', 'AI 교육 일정 공고']:
        make_tender(title=title, estimated_price=100_000_000)
    make_tender(title='AI 영상 제작', estimated_price=99_999_999)
    make_tender(title='의료 행사 운영', estimated_price=100_000_001)
    params = dict(include_keywords='AI', min_price=100_000_000)
    all_rows = get(**params)
    counts = all_rows['business_type_counts']
    assert sum(counts.values()) == all_rows['total'] == 5
    assert counts['교육운영'] == 3 and counts['컨설팅'] == 1 and counts['유형 미분류'] == 1
    assert counts['행사운영'] == counts['콘텐츠개발'] == 0
    selected = dict(params, business_types='교육운영,유형 미분류')
    choices = get(**selected)
    assert choices['tenders'] == [t for t in all_rows['tenders'] if t['business_type'] != '컨설팅']
    assert choices['total'] == 4
    second = get(**selected, per_page=2, page=2)
    assert second['pages'] == 2 and second['tenders'] == choices['tenders'][2:]
    assert second['business_type_counts'] == counts
    assert get(**params, business_types='행사운영')['total'] == 0


def test_type_filter_works_without_scoring_preferences(search, client, make_tender, make_user, login, make_prefs):
    get, _ = search
    user = make_user()
    make_prefs(user)
    login(user)
    make_tender(title='교육 운영 용역')
    make_tender(title='장비 구매')
    data = get(business_types='교육운영')
    assert data['total'] == 1
    item = data['tenders'][0]
    assert item['business_type'] == '교육운영' and item['relevance_score'] == 0
    assert client.get('/api/tenders?business_types=unknown').status_code == 400


@pytest.mark.parametrize('kind', ['csv', 'excel'])
def test_export_uses_search_words_phrases_amount_and_type(search, tenders_app, client, make_tender, kind):
    from routes.data import bp

    tenders_app.register_blueprint(bp)
    for title in ['교육 운영 심화 AI', '교육 강좌 운영 AI', '교육 운영 AI 기초', '교육 운영 초급 AI']:
        make_tender(title=title, estimated_price=90_000_000 if '초급' in title else 100_000_000)
    make_tender(title='교육 운영팀 AI', estimated_price=100_000_000, status='결과공고')
    params = dict(include_keywords='AI "교육 운영"', exclude_keywords='기초', min_price=100_000_000,
                  business_types='교육운영')
    response = client.get('/api/export/' + kind, query_string=params)
    assert response.status_code == 200
    text = response.get_data(as_text=True)
    assert '교육 운영 심화 AI' in text
    for other in ['교육 강좌 운영 AI', '교육 운영 AI 기초', '교육 운영 초급 AI', '교육 운영팀 AI']:
        assert other not in text


def test_zero_and_alternatives_preserve_filters_and_visibility(search, make_tender):
    from datetime import datetime, timedelta

    get, _ = search
    params = dict(min_price=100_000_000, exclude_keywords='해외', business_types='교육운영')
    end = datetime.now() + timedelta(days=3)
    for title, amount, site in [
        ('리더십 직무교육기관 운영', 100_000_000, '나라장터 API (용역)'),
        ('리더십 직무교육기관 운영', 100_000_000, '알리오 공공기관 입찰공고'),
        ('리더십 해외 교육 운영', 100_000_000, '기관'),
        ('리더십 교육 운영', 99_999_999, '기관'),
        ('리더십 컨설팅', 200_000_000, '기관'),
        ('역량 강화 교육 운영', 200_000_000, '기관'),
        ('역량 심화 강화 교육 운영', 200_000_000, '기관'),
    ]:
        make_tender(title=title, estimated_price=amount, source_site=site, deadline_date=end)
    make_tender(title='리더십 교육 운영', estimated_price=200_000_000, status='취소공고')

    empty = get(include_keywords='리더십 + "역량 강화"', **params)
    assert empty['total'] == 0
    assert empty['term_counts'] == [{'term': '리더십', 'count': 1}, {'term': '"역량 강화"', 'count': 1}]
    for item in empty['term_counts']:
        assert get(include_keywords=item['term'], **params)['total'] == item['count']


def test_zero_and_counts_capped_no_work_for_or_interest_or_nonempty(search, make_tender):
    from sqlalchemy import event

    get, _ = search
    make_tender(title='리더십 아카데미')
    make_tender(title='교육 운영')
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if 'replace(tenders.title' in statement.lower():
            statements.append(statement)

    event.listen(db.engine, 'before_cursor_execute', record)
    try:
        for expression, extra in [('없음', {}), ('없는, 검색어', {}), ('리더십 아카데미', {}),
                                  ('리더십 교육', {'use_interest': 1})]:
            statements.clear()
            assert not get(include_keywords=expression, **extra).get('term_counts')
            assert len(statements) == 1
        statements.clear()
        result = get(include_keywords='리더십 교육 리더십 연구 공감 관리 지원')
        assert [v['term'] for v in result['term_counts']] == ['리더십', '교육', '연구', '공감', '관리']
        assert [v['count'] for v in result['term_counts']] == [1, 1, 0, 0, 0]
        assert 1 < len(statements) <= 6
    finally:
        event.remove(db.engine, 'before_cursor_execute', record)


@pytest.mark.parametrize('subject,first_agency,include_goods,expected', [
    ('청소 용역', '서울시', 0, 0),  # 기관명의 ‘교육’이 청소용역을 보호하지 않는다.
    ('청소 용역', '서울시', 1, 1),
    ('청소 및 프로그램 운영 용역', '서울시', 0, 0),  # 붙여 쓴 대표 제목에도 기관명 외의 예외어가 없다.
    ('청소 및 프로그램 운영 용역', '서울시', 1, 1),
    ('청소 및 교육 프로그램 운영 용역', '서울시', 0, 1),  # 기관명 뒤 실제 교육 과업은 보호한다.
    # 첫 게시에서만 ‘시민교육’이 발주기관명으로 빠진다. 건수도 최신 대표의 판정을 따라야 한다.
    ('청소 및 시민교육 프로그램 운영 용역', '사단법인 시민교육', 0, 1),
])
def test_zero_count_uses_same_cross_post_representative_as_link(
        search, make_tender, make_user, login, make_prefs, subject, first_agency, include_goods, expected):
    from datetime import datetime, timedelta

    get, _ = search
    user = make_user()
    make_prefs(user)
    login(user)
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    deadline = today + timedelta(days=3, hours=15)
    for title, site, agency, days_ago in [
        ('한국교육원 ' + subject, '나라장터 API (용역)', first_agency, 2),
        ('한국교육원' + subject.replace(' ', ''), '알리오 공공기관 입찰공고', '서울시', 1),
    ]:
        make_tender(title=title, source_site=site, agency=agency, demand_agency='서울시',
                    announced_date=today - timedelta(days=days_ago), deadline_date=deadline)
    single = get(include_keywords='청소', include_goods=include_goods)
    assert single['total'] == expected
    empty = get(include_keywords='청소 없는말', include_goods=include_goods)
    assert empty['term_counts'][0] == {'term': '청소', 'count': single['total']}
