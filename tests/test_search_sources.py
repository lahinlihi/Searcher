"""검색을 넓힐 때도 원본·재공고·기간·마감을 구분한다."""
from datetime import datetime, timedelta
import json

import pytest

from deduplication import unique_cross_posts


@pytest.fixture
def search(tenders_app, make_user, login, client, fake_model):
    login(make_user())

    def get(**args):
        response = client.get('/api/tenders', query_string=args)
        assert response.status_code == 200, response.get_json()
        return response.get_json()['tenders']
    return get


def test_recent_unknown_is_opt_in_and_does_not_relax_dates(search, make_tender):
    now = datetime.now()
    one = make_tender()
    today = make_tender(deadline_date=None)
    past = make_tender(deadline_date=now - timedelta(days=1))
    edge = make_tender(deadline_date=None, announced_date=now - timedelta(days=29))
    old = make_tender(deadline_date=None, announced_date=now - timedelta(days=30))
    make_tender(deadline_date=None, status='취소공고')
    make_tender(deadline_date=None, status='결과공고')
    make_tender(deadline_date=None, title='공모 심사결과 발표')
    make_tender(deadline_date=None, tender_number='FEED:org:123',
                extra_data=json.dumps({'application_status':'접수마감'}))
    assert [r['id'] for r in search()] == [one.id]
    both = search(include_unknown=1)
    assert {r['id'] for r in both} == {one.id, today.id, edge.id}
    assert all(r['deadline_date'] is None for r in both if r['id'] != one.id)
    assert old.id in [r['id'] for r in search(unknown_deadline=1, include_unknown=1)]
    assert search(unknown_deadline=1) == search(unknown_deadline=1, include_unknown=1)
    assert search(include_expired=1) == search(include_expired=1, include_unknown=1)
    assert search(deadline_date_from=now.date().isoformat(), include_unknown=1) == search()
    assert past.id not in [r['id'] for r in both]


def pair(make_tender):
    posted = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    deadline = posted + timedelta(days=5, hours=18)
    centre = '중랑창업지원센터'
    common = dict(announced_date=posted, status='일반')
    portal = make_tender(**common, title='2027 상반기 '+centre+' 신규 입주기업 모집',
                         source_site='K-Startup', tender_number='FEED:kstartup:118', agency=centre,
                         deadline_date=deadline.replace(hour=23,minute=59,second=59),
                         url='https://www.k-startup.go.kr/web/contents/bizpbanc-ongoing.do?schM=view&pbancSn=118',
                         extra_data='{"deadline_date_only": true}')
    proof = {'incubator_verified':True, 'deadline_source':'첨부 공고문',
             'deadline':deadline.isoformat(' '), 'date_only':False}
    local = make_tender(**common, title='2027년 상반기 '+centre+' 입주기업 모집 공고',
                        source_site='서울 중랑구', tender_number='FEED:jungnang_eminwon:119', agency='기업지원과',
                        deadline_date=deadline, url='https://eminwon.jungnang.go.kr/view?not_ancmt_mgt_no=119',
                        extra_data=json.dumps({'notice_verification':proof},ensure_ascii=False))
    return portal,local


def test_search_combines_only_evidenced_pair_and_keeps_precise_source(search,make_tender):
    portal,local = pair(make_tender)
    rows = search(include_keywords='중랑창업지원센터',include_unknown=1)
    assert len(rows)==1 and rows[0]['id']==local.id
    assert rows[0]['deadline_date']==local.deadline_date.isoformat()
    other, = rows[0]['other_sources']
    assert other['id']==portal.id and other['url']==portal.url
    # 검색어가 포털 글에만 있어도 정확한 시각과 원문을 확인할 수 있다.
    single, = search(include_keywords='신규 입주기업')
    assert single['id']==portal.id and single['deadline_date']==local.deadline_date.isoformat()
    assert single['other_sources'][0]['id']==local.id
    assert portal.deadline_date.hour==23 and local.deadline_date.hour==18


def test_unrelated_or_ambiguous_posts_stay_separate(make_tender):
    from types import SimpleNamespace
    portal,local = pair(make_tender)
    assert unique_cross_posts([portal,local])==[local]
    assert unique_cross_posts([local,portal])==[local]
    other = SimpleNamespace(**{**vars(portal),'id':portal.id+100})
    assert len(unique_cross_posts([portal,local,other]))==3
    for row,field,value in (
        (local,'status','취소공고'),(portal,'status','변경공고'),(portal,'status','재공고'),
        (local,'extra_data',None),(local,'title',local.title+' (2차)'),
        (portal,'title',portal.title.replace('상반기','하반기')),
        (portal,'agency','다른창업지원센터'),(portal,'announced_date',portal.announced_date-timedelta(days=1)),
        (portal,'deadline_date',portal.deadline_date.replace(hour=16)),
        (portal,'deadline_date',portal.deadline_date+timedelta(days=1)),
    ):
        old = getattr(row,field)
        setattr(row,field,value)
        assert len(unique_cross_posts([portal,local]))==2
        setattr(row,field,old)


def test_existing_cross_posts_show_second_source(search,make_tender):
    at = datetime.now()+timedelta(days=5)
    make_tender(source_site='알리오 공공기관 입찰공고',deadline_date=at,agency='가공사',
                title='안전 점검',url='https://www.alio.go.kr/occasional/bidDtl.do?seq=573')
    make_tender(deadline_date=at,agency='가공사',title='안전 점검',url='https://www.g2b.go.kr/')
    assert search() == []  # 안전 점검은 기본 검색에서 제외한다.
    item, = search(include_goods=1)
    assert len(item['other_sources'])==1
    assert item['source_site']!=item['other_sources'][0]['source_site']

def test_recent_addition_respects_application_closed_and_later_version(search,make_tender):
    make_tender(deadline_date=None, tender_number='FEED:example:586', status='일반',
                extra_data=json.dumps({'application_status':'접수마감'}))
    assert search(include_unknown=1,status='일반') == []


def test_portal_cannot_reappear_when_deadline_passes(search,make_tender,monkeypatch):
    import routes.tenders as api
    portal, local = pair(make_tender)
    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return local.deadline_date+timedelta(minutes=5)
    monkeypatch.setattr(api,'datetime', Later)
    assert search(include_unknown=1)==[]
    assert search(status='일반',include_unknown=1)==[]
    assert len(search(include_expired=1))==1

def test_recent_missing_date_respects_explicit_title_cancel(search,make_tender):
    cancelled=make_tender(deadline_date=None,source_site='울산광역시',title='용역 입찰공고 취소공고 - 정수장 위탁처리')
    fresh=make_tender(deadline_date=None,source_site='부산광역시',title='[취소공고 후 신규공고] 정수장 처리 용역')
    assert [x['id'] for x in search(include_unknown=1)]==[fresh.id]
    assert [x['id'] for x in search(include_unknown=1,status='일반')]==[fresh.id]
    assert cancelled.id in [x['id'] for x in search(include_expired=1)]
