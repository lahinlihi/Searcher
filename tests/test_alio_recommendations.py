"""알리오의 번호·차수, 취소 뒤 재등록 및 추천 제외 전파를 함께 검증한다."""
from datetime import datetime, timedelta
import json

import pytest
from database import Tender
from deduplication import current_notices, detail_partner, unique_cross_posts
from routes.tenders import dashboard_candidates
from market.trends import build_trends


@pytest.fixture
def bid(make_tender):
    posted = (datetime.now() - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    def add(number, order=0, *, alio=None, agency='가기관', status='등록공고', title='인턴십 운영 용역'):
        when = posted + timedelta(days=15)
        values = dict(title=title, agency=agency, announced_date=posted, status=status)
        if alio:
            data = {'notice_verification': {'g2b_ref': [number, f'{order:03}']}} if number else {}
            values.update(tender_number=f'ALIO-{alio}', status='일반', source_site='알리오 공공기관 입찰공고',
                          url=f'https://www.alio.go.kr/occasional/bidDtl.do?seq={alio}',
                          deadline_date=when.replace(hour=23, minute=59, second=59),
                          extra_data=json.dumps(data))
        else:
            values.update(tender_number=number + (f'-{order:03}' if order else ''),
                          announced_date=posted.replace(hour=10, minute=order),
                          deadline_date=when.replace(hour=10))
        return make_tender(**values)
    return add


def test_cancelled_and_reissued_alio_links_leave_one_bid_and_one_source(tenders_app, client, login, fake_model, bid, make_user, bookmark):
    old = bid('R26BK01902907')
    cancel = bid('R26BK01902907', 1, status='취소공고')
    new = bid('R26BK01903090')
    prior = bid('R26BK01902907', alio=1)
    removed = bid('R26BK01902907', 1, alio=2)
    valid = bid('R26BK01903090', alio=3)
    me = make_user()
    bookmark(me, valid)
    assert current_notices([prior, removed, valid]) == [valid]
    login(me)
    result, = client.get('/api/tenders').get_json()['tenders']
    assert result['id'] == new.id
    assert [x['id'] for x in result['other_sources']] == [valid.id]
    assert detail_partner(new) == valid and detail_partner(valid) == new
    assert detail_partner(prior) is None
    report = build_trends(me.id, common_only=False)
    assert report['total'] == report['bookmarked'] == 1
    assert build_trends(me.id, common_only=False, scope='direct')['total'] == 1
    assert Tender.query.count() == 6


def test_one_explicitly_linked_bid_does_not_hide_a_different_number(bid):
    first = bid('R26BK01902907')
    second = bid('R26BK01903090')
    copy = bid('R26BK01903090', alio=1)
    assert unique_cross_posts([first, copy]) == [first, copy]
    assert unique_cross_posts([copy, first, second]) == [first, second]
    assert detail_partner(second) == copy and detail_partner(first) is None


def test_verified_branch_pair_has_one_recommendation_and_two_detail_links(bid):
    main = bid('R26BK01902907', agency='한국농어촌공사 충남지역본부')
    copy = bid('R26BK01902907', alio=1, agency='한국농어촌공사')
    prefs = dict(exclude_keywords=[], interest_keywords=[], budget_range={})
    sections, aliases = dashboard_candidates(datetime.now(), prefs, set())
    assert aliases == {copy.id: main.id}
    assert sections['urgent_tenders'] + sections['recent_tenders'] == [main]
    assert detail_partner(main) == copy and detail_partner(copy) == main


def test_a_later_correction_hides_only_its_predecessor(bid):
    old = bid('R26BK01902907')
    new = bid('R26BK01902907', 1, status='변경공고')
    former = bid('R26BK01902907', alio=1)
    current = bid('R26BK01902907', 1, alio=2)
    rows = current_notices([old, new, former, current])
    assert rows == [new, current]
    assert unique_cross_posts(rows) == [new]


@pytest.mark.parametrize('prefix', ['(재)', '재단법인'])
def test_foundation_and_dismissed_source_cannot_resurface(bid, prefix):
    main = bid('R26BK01899349')
    copy = bid(None, alio=3, agency=prefix+'가기관')
    prefs = dict(exclude_keywords=[], interest_keywords=[], budget_range={})
    for skipped in [set(), {main.id}, {copy.id}]:
        sections, aliases = dashboard_candidates(datetime.now(), prefs, skipped)
        assert aliases == {copy.id: main.id}
        assert sections['urgent_tenders'] == ([] if skipped else [main])
        assert not sections['recent_tenders']


def test_same_title_on_alio_without_an_official_reference_is_ambiguous(bid):
    rows = [bid('R26BK01902907'), bid(None, alio=1), bid(None, alio=2)]
    assert unique_cross_posts(rows) == rows
    assert current_notices(rows) == rows

def test_alio_cannot_return_after_the_official_closing_hour(bid):
    from routes.tenders import dashboard_candidates
    main = bid('R26BK01903090')
    mirror = bid('R26BK01903090', alio=1)
    main.deadline_date -= timedelta(days=13)
    mirror.deadline_date -= timedelta(days=13)
    sections, _ = dashboard_candidates(main.deadline_date + timedelta(minutes=1),
                                       dict(exclude_keywords=[], interest_keywords=[], budget_range={}), set())
    assert not sections['recent_tenders']
    assert detail_partner(mirror) == main


def test_trends_pair_with_latest_edition_while_preserving_interest(bid, make_user, bookmark):
    first = bid('R26BK01902907')
    last = bid('R26BK01902907', 1, status='변경공고')
    current = bid('R26BK01902907', 1, alio=2)
    me = make_user()
    bookmark(me, first)
    data = build_trends(me.id, common_only=False)
    assert data['total'] == data['changed'] == data['bookmarked'] == 1
    assert data['fields'][0]['samples'][0]['id'] == last.id


def test_cancellation_does_not_jump_to_another_bid(bid):
    valid = bid('R26BK01903090', alio=1)
    cancel = bid('R26BK01902907', 1, alio=2)
    cancel.status = '취소공고'
    assert current_notices([valid, cancel]) == [valid]
