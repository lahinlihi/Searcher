'''추천·유사공고의 통합 조회가 원래 개별 조회의 사용자 조건과 순서를 보존하는지 확인한다.'''
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event

from database import db


@pytest.mark.parametrize('interest', [[], ['눈', 'a-i'], ['_']])
@pytest.mark.parametrize('similar', [False, True])
def test_grouped_candidates_match_separate_queries_in_order(tenders_app, make_tender, interest, similar):
    from routes.tenders import dashboard_section_queries, _apply_interest_filters, _dashboard_rows
    now = datetime.now().replace(microsecond=0)
    prefs = dict(interest_keywords=interest, exclude_keywords=['폐기'], budget_range={'max': 120})
    for site, status in [('나라장터 API', '일반'), ('g2b_api', '사전규격'), ('지자체', '일반')]:
        for title, price in [('눈길', None), ('AI 서비스', 120), ('교육', 50), ('폐기 교육', 80), ('눈꽃', 130)]:
            make_tender(title=title, estimated_price=price, source_site=site, status=status,
                        announced_date=now - timedelta(days=1), deadline_date=now)
    expected = {}
    for name, query in dashboard_section_queries(now).items():
        matching = _apply_interest_filters(query, prefs).all()
        if similar:
            skip = {t.id for t in matching} if interest else set()
            matching = [t for t in _apply_interest_filters(query, dict(prefs, interest_keywords=[])).all()
                        if t.id not in skip]
        expected[name] = [t.id for t in matching]
    statements = []

    def track(_conn, _cursor, statement, *_args):
        if statement.lstrip().upper().startswith(('SELECT', 'WITH')):
            statements.append(statement)

    event.listen(db.engine, 'before_cursor_execute', track)
    try:
        rows = _dashboard_rows(now, prefs, similar=similar)
        assert {key: [t.id for t in batch] for key, batch in rows.items()} == expected
        assert len(statements) == 1
    finally:
        event.remove(db.engine, 'before_cursor_execute', track)


def test_summary_range_and_nulls(tenders_app, make_tender):
    from routes.tenders import _dashboard_summary
    now = datetime.now().replace(microsecond=0)
    first = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0)
    make_tender(announced_date=first, deadline_date=now, status='사전규격')
    make_tender(announced_date=now, deadline_date=now + timedelta(days=3))
    make_tender(announced_date=now, deadline_date=now, bid_method='수의계약', status='사전규격')
    make_tender(announced_date=None, deadline_date=None, bid_method=None)
    assert _dashboard_summary(now) == {'new_today': 2, 'pre_announcement': 2, 'deadline_soon': 2, 'total': 4}


def test_dashboard_keeps_users_and_updates_separate(tenders_app, client, login, make_user, make_prefs, make_tender):
    route = '/api/dashboard?fresh=1'
    assert client.get(route).status_code == 401
    first, other = make_user(), make_user()
    make_prefs(first, interest=['교육'])
    make_prefs(other, interest=['사무'])
    training = make_tender(title='해양 교육').id
    supplies = make_tender(title='사무용품').id

    def ids(user):
        login(user)
        response = client.get(route)
        assert response.status_code == 200
        return {item['id'] for item in response.get_json()['urgent_tenders']}

    assert ids(first) == {training}
    assert ids(other) == {supplies}
    added = make_tender(title='도시 교육').id
    assert ids(first) == {training, added}
    assert ids(other) == {supplies}
