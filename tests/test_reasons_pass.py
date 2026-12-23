"""'자격 가능 · 참여 안 함' — 자격은 되는데 들어가지 않기로 한 공고 (검토 결과 세 번째 상태).

저장 방식: 사유 코드 pass_* 하나 + 'eligible' 을 함께 저장한다. 그래서 자격 규칙의 반례·평가 도구는 손대지 않아도
'자격 가능'으로 센다. 적합도와 목록 순서에는 영향이 없고, 목록에는 배지만 붙는다.
"""
import pytest

import reasons as RS


@pytest.fixture
def me(reasons_app, client, login, make_user, make_prefs, fake_model):
    u = make_user()
    make_prefs(u, interest=['교육'])
    login(u)
    return u


def test_pass_codes_form_their_own_group():
    codes = [c for c, v in RS.REASONS.items() if v['group'] == 'pass']
    assert codes == ['pass_field', 'pass_budget', 'pass_staff', 'pass_agency', 'pass_etc']
    assert RS.PASS_CODES == tuple(codes)
    assert RS.REASONS['pass_budget']['label'] == '금액·기간이 안 맞음'
    assert not set(codes) & set(RS.RULE_REASONS)            # 규칙 후보를 만드는 이유가 아니다
    assert not set(codes) & {c for c, v in RS.REASONS.items() if v['group'] in RS.DISMISS_GROUPS}   # 제외 화면에 나오지 않는다


def test_normalize_adds_eligible_and_keeps_one_pass_reason():
    assert RS.normalize(['pass_staff']) == ['eligible', 'pass_staff']
    assert RS.normalize(['pass_staff', 'eligible']) == ['eligible', 'pass_staff']
    assert RS.normalize(['pass_budget', 'pass_staff']) == ['eligible', 'pass_staff']      # 하나만 — 나중에 고른 것
    assert set(RS.normalize(['like_field', 'pass_etc'])) == {'eligible', 'pass_etc', 'like_field'}
    assert RS.normalize(['eligible']) == ['eligible']
    assert RS.normalize([]) == []


def test_normalize_rejects_pass_with_ineligible():
    with pytest.raises(ValueError):
        RS.normalize(['pass_etc', 'size'])


def test_put_pass_saves_eligible_too(me, client, make_tender):
    t = make_tender(title='교육 운영 용역')
    r = client.put(f'/api/tenders/{t.id}/reasons', json={'reasons': ['pass_budget']})
    assert r.status_code == 200 and r.get_json()['reasons'] == ['eligible', 'pass_budget']
    assert RS.get_reasons(me.id, [t.id]) == {t.id: ['eligible', 'pass_budget']}


def test_standalone_pass_is_not_a_reason_and_does_not_replace_saved_review(me, client, make_tender):
    t = make_tender()
    url = f'/api/tenders/{t.id}/reasons'
    assert client.put(url, json={'reasons': ['size']}).status_code == 200
    assert client.put(url, json={'reasons': ['pass']}).status_code == 400
    assert client.get(url).get_json() == {'reasons': ['size']}


def test_put_pass_with_ineligible_is_400(me, client, make_tender):
    t = make_tender()
    r = client.put(f'/api/tenders/{t.id}/reasons', json={'reasons': ['pass_etc', 'region']})
    assert r.status_code == 400 and RS.get_reasons(me.id, [t.id]) == {}


def test_options_expose_pass_group(me, client):
    opts = client.get('/api/reasons/options').get_json()['options']
    assert [o['code'] for o in opts if o['group'] == 'pass'] == list(RS.PASS_CODES)


def test_dismissing_as_ineligible_clears_pass(me, make_tender):
    t = make_tender()
    RS.set_reasons(me.id, t.id, RS.normalize(['pass_agency', 'like_field']))
    RS.set_dismiss_reasons(me.id, t.id, ['size'])
    got = RS.get_reasons(me.id, [t.id])[t.id]
    assert 'pass_agency' not in got and 'eligible' not in got and 'size' in got and 'like_field' in got


def test_dismissing_for_other_reason_keeps_pass(me, make_tender):
    t = make_tender()
    RS.set_reasons(me.id, t.id, RS.normalize(['pass_agency']))
    RS.set_dismiss_reasons(me.id, t.id, ['etc'])
    assert set(RS.get_reasons(me.id, [t.id])[t.id]) == {'eligible', 'pass_agency', 'etc'}


def test_pass_tender_still_counts_as_counterexample(me, make_tender):
    t = make_tender(title='여행업 연수 운영')
    RS.set_reasons(me.id, t.id, RS.normalize(['pass_field']))
    assert t.id in RS._counter_titles(me.id)


def test_attach_flags_adds_pass_label(me, make_tender):
    a, b = make_tender(title='교육 A'), make_tender(title='교육 B')
    RS.set_reasons(me.id, a.id, RS.normalize(['pass_staff']))
    d = [{'id': a.id, 'title': a.title}, {'id': b.id, 'title': b.title}]
    RS.attach_flags(me.id, d)
    assert d[0]['pass_label'] == '인력·일정이 안 맞음' and d[1]['pass_label'] is None
    assert d[0]['eligibility_flags'] == [] and d[1]['eligibility_flags'] == []


def test_pass_does_not_change_score_or_order(me, make_tender):
    import relevance as R
    a = make_tender(title='AI 교육 운영 용역')
    before = R.Scorer(me.id).score([a])[a.id]['total']
    RS.set_reasons(me.id, a.id, RS.normalize(['pass_budget']))
    assert R.Scorer(me.id).score([a])[a.id]['total'] == before
