"""추천 목록에만 반영되는 계정별 제외 사례. 실제 임시 DB와 저장한 제목 벡터를 사용한다."""
from datetime import datetime, timedelta

import pytest

import tender_vectors


@pytest.fixture
def setup_feedback(cases_app, make_user, login, client, fake_model, make_tender, make_prefs):
    user = make_user()
    login(user)
    make_prefs(user, interest=['교육'])
    def add(title, **attrs):
        row = make_tender(title=title, **attrs)
        conn = tender_vectors.connect()
        try:
            tender_vectors.ensure(conn, [row], encoder=fake_model)
        finally:
            conn.close()
        return row
    def exclude(row, reason='field'):
        r = client.post(f'/api/tenders/{row.id}/dismiss', json={'reasons': [reason]})
        assert r.status_code == 200
    def report():
        response = client.get('/api/dashboard?fresh=1')
        assert response.status_code == 200
        data = response.get_json()
        ids = {t['id'] for group in ('pre_tenders', 'recent_tenders', 'urgent_tenders') for t in data[group]}
        return ids, data.get('feedback_hidden', [])
    return user, add, exclude, report


def test_two_distinct_exclusions_affect_next_recommendation_and_undo(setup_feedback, client):
    user, add, exclude, report = setup_feedback
    first, second, next_one = (add(name) for name in ['공예 교육', '목공 교육', '주말 공작 교육'])
    exclude(first)
    assert next_one.id in report()[0]
    exclude(second)
    ids, hidden = report()
    assert next_one.id not in ids
    assert len(hidden) == 1 and hidden[0]['id'] == next_one.id
    assert {e['id'] for e in hidden[0]['examples']} == {first.id, second.id}
    assert hidden[0]['reason'] == '사업영역이 다름'
    assert next_one.id in [t['id'] for t in client.get('/api/tenders').get_json()['tenders']]
    client.delete(f'/api/tenders/{second.id}/dismiss')
    assert next_one.id in report()[0]


def test_restore_is_personal_and_persistent(setup_feedback, client, make_user, make_prefs, login):
    user, add, exclude, report = setup_feedback
    a, b, c = [add(name) for name in ['공예 교육', '목공 교육', '창작 교육']]
    exclude(a)
    exclude(b)
    assert c.id not in report()[0]
    other = make_user()
    make_prefs(other, interest=['교육'])
    login(other)
    assert c.id in report()[0] and report()[1] == []
    exclude(a)
    exclude(b)
    assert c.id not in report()[0]
    for _ in range(2):
        assert client.put(f'/api/tenders/{c.id}/recommendation-override').status_code == 200
    assert c.id in report()[0] and report()[1] == []
    login(user)
    assert c.id not in report()[0]


@pytest.mark.parametrize('reason', ['budget', 'license', 'etc', 'target', 'cancelled'])
def test_other_reasons_do_not_reject_a_field(setup_feedback, reason):
    user, add, exclude, report = setup_feedback
    exclude(add('대학 교육'), reason)
    exclude(add('방학 교육'), reason)
    assert add('직무 교육').id in report()[0]


def test_repeated_title_does_not_count_twice_or_override_positive(setup_feedback, bookmark):
    user, add, exclude, report = setup_feedback
    exclude(add('대학 교육'))
    exclude(add('대학  교육'))
    candidate = add('위탁 교육')
    assert candidate.id in report()[0]
    bookmark(user, add('관심 교육'))
    exclude(add('교육 대행'))
    assert candidate.id in report()[0]


def test_field_rejection_of_spec_follows_same_project_only(setup_feedback):
    user, add, exclude, report = setup_feedback
    name = '전국 문화 교육 정산 컨설팅 운영'
    spec = add(name, agency='조달청', demand_agency='테스트기관', status='사전규격',
               announced_date=datetime.now()-timedelta(days=4))
    exclude(spec)
    main = add(name)
    other = add(name, agency='별도 기관')
    ids, hidden = report()
    assert main.id not in ids and other.id in ids
    assert [x['id'] for x in hidden] == [main.id]


def test_no_vectors_keeps_the_candidate(setup_feedback, make_tender):
    user, add, exclude, report = setup_feedback
    exclude(add('대학 교육'))
    exclude(add('방학 교육'))
    assert make_tender(title='첫 교육').id in report()[0]


def test_undo_direct_dismissal_keeps_similar_item_visible(setup_feedback, client):
    user, add, exclude, report = setup_feedback
    first, second, third = [add(name) for name in ['직무 교육', '직업 교육', '현장 교육']]
    for row in (first, second, third):
        exclude(row)
    client.delete(f'/api/tenders/{third.id}/dismiss')
    assert third.id in report()[0]
