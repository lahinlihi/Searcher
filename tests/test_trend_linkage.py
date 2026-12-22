"""동향은 원문에서 입찰번호·차수와 제목까지 확인한 글을 한 번만 센다."""
from datetime import date, datetime
import json

import pytest

from database import Tender
from market.visibility import save_visibility
from market.trends import build_trends


ROOT = 'R26BK01906772'
ALIO = '알리오 공공기관 입찰공고'
TITLE = '농지은행사업 고객안내 및 홍보시스템 구축 용역'


def _bid(make, day=12, status='등록공고', edition=0, **kw):
    return make(tender_number=ROOT + (f'-{edition:03}' if edition else ''),
                announced_date=datetime(2026, 12, day, 11), status=status,
                title=TITLE, agency='한국농어촌공사 충남지역본부',
                deadline_date=datetime(2026, 12, 27, 10),
                extra_data=json.dumps(dict(pubPrcrmntLrgClsfcNm='ICT 서비스',
                                           pubPrcrmntMidClsfcNm='SW 및 시스템 개발')), **kw)


def _copy(make, seq=1, number=ROOT, edition=0, title=TITLE, day=15):
    proof = {'notice_verification': {'g2b_ref': [number, f'{edition:03}']}} if number else {}
    return make(tender_number=f'ALIO-{seq}', title=title, source_site=ALIO, agency='한국농어촌공사',
                url=f'https://www.alio.go.kr/occasional/bidDtl.do?seq={seq}',
                announced_date=datetime(2026, 12, day), deadline_date=datetime(2026, 12, 30),
                extra_data=json.dumps(proof))


def _read(uid=1, **kwargs):
    return build_trends(uid, today=date(2026, 12, 18), common_only=False, **kwargs)


def test_exact_mirror_collapses_even_if_branch_deadline_and_posting_day_differ(make_tender, make_user, bookmark):
    main = _bid(make_tender)
    a = _copy(make_tender)
    b = _copy(make_tender, 2)
    user = make_user()
    bookmark(user, b)
    result = _read(user.id)
    assert result['total'] == result['bookmarked'] == 1
    assert result['fields'][0]['samples'][0]['id'] == main.id
    assert result['basis']['official'] == 1
    assert result['daily'][1]['count'] == 1
    assert _read(user.id, scope='direct')['total'] == 2
    assert _read(user.id, scope='g2b')['total'] == 1
    assert _read(user.id, scope='g2b')['bookmarked'] == 0
    assert Tender.query.count() == 3
    assert a.title == b.title == main.title


def test_later_mirror_and_revision_cannot_shift_the_original_period(make_tender, make_user, bookmark):
    user = make_user()
    _bid(make_tender, day=9)
    revised = _bid(make_tender, day=12, status='변경공고', edition=1)
    copy = _copy(make_tender, edition=1)
    bookmark(user, copy)
    result = _read(user.id)
    assert (result['previous'], result['total'], result['previous_bookmarked']) == (1, 0, 1)
    assert _read(user.id, scope='direct')['total'] == 1
    assert revised.id != copy.id


@pytest.mark.parametrize(('day', 'status'), [(1, '등록공고'), (12, '재공고'), (12, '취소공고')])
def test_older_and_reannounced_official_edition_does_not_return(make_tender, day, status):
    _bid(make_tender, day=day, status=status)
    _copy(make_tender)
    assert _read()['total'] == 0
    assert _read(scope='direct')['total'] == int(status != '취소공고')


def test_personal_field_visibility_applies_to_the_representative(make_tender, make_user):
    user = make_user()
    _bid(make_tender)
    _copy(make_tender)
    save_visibility(user.id, {'fields': ['정보화·디지털'], 'keywords': []})
    result = _read(user.id)
    assert result['visibility']['hidden_count'] == 1
    assert _read(user.id, show_hidden=True)['total'] == 1


def test_no_match_without_the_same_reference_and_title(make_tender):
    _bid(make_tender)
    _copy(make_tender, 1, number=None)
    _copy(make_tender, 2, number='R26BK01906773')
    _copy(make_tender, 3, title='별도 사업 구축 용역')
    _copy(make_tender, 4, edition=1)
    assert _read()['total'] == 5



def test_short_common_window_preserves_one_eligible_mirror_if_main_source_is_out(make_tender):
    _bid(make_tender, day=15)
    _copy(make_tender, day=15)
    _copy(make_tender, 2, day=15)
    _copy(make_tender, 3, number=None, title='어제의 별도 청사 전기설비 공사', day=14)
    period = dict(today=date(2026, 12, 18), start='2026-12-15', end='2026-12-15', include_topics=False)
    both = build_trends(1, common_only=True, **period)
    assert (both['previous'], both['total']) == (1, 1)
    assert both['fields'][0]['samples'][0]['source_site'] == ALIO
    assert build_trends(1, common_only=False, **period)['total'] == 1


def test_short_common_window_never_moves_an_earlier_official_into_today(make_tender):
    _bid(make_tender, day=14)
    _copy(make_tender, day=15)
    _copy(make_tender, 2, number=None, title='어제의 별도 청사 전기설비 공사', day=14)
    period = dict(today=date(2026, 12, 18), start='2026-12-15', end='2026-12-15', include_topics=False)
    both = build_trends(1, common_only=True, **period)
    assert (both['previous'], both['total']) == (1, 0)


def test_different_mirror_days_keep_earliest_and_later_saved_reference(make_tender, make_user, bookmark):
    user = make_user()
    _bid(make_tender, day=15)
    late = _copy(make_tender, 1, day=17)
    early = _copy(make_tender, 2, day=16)
    _copy(make_tender, 3, number=None, title='직전 기간의 별도 청사 전기설비 공사', day=14)
    bookmark(user, late)
    both = build_trends(user.id, common_only=True, today=date(2026, 12, 18),
                        start='2026-12-15', end='2026-12-17', include_topics=False)
    assert (both['previous'], both['total'], both['bookmarked']) == (1, 1, 1)
    assert both['fields'][0]['samples'][0]['id'] == early.id
    assert [d['count'] for d in both['daily']] == [0, 1, 0]
