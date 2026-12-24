"""수집에서 동일 공고만 묶는다. 운영 DB나 외부 서비스는 쓰지 않는다."""
from datetime import datetime

import pytest

from database import Bookmark, Tender
from deduplication import mark_duplicates_in_db, remove_duplicates


G2B = '나라장터 API (용역)'
ALIO = '알리오 공공기관 입찰공고'
DEADLINE = datetime(2026, 12, 24, 10)


def test_smart_factory_techparks_share_only_the_same_notice_and_edition():
    base = 'https://www.smart-factory.kr/usr/bg/ba/ma/bsnsPbancDtl?pbancId=2027-U-0001'
    local = dict(title='스마트공장 보급', source_site='충남테크노파크 사업공고',
                 tender_number='FEED:ctp:2027-U-0001-0', url=base+'&pbancSn=0')
    linked = dict(local, source_site='전국 테크노파크 사업공고', tender_number='FEED:ktpa:10820')
    kept, duplicates = remove_duplicates([dict(linked), dict(local)])
    assert [x['tender_number'] for x in kept] == [local['tender_number']]
    assert len(duplicates) == 1
    for path in (base, base+'&pbancSn=1', base+'&pbancSn=x'):
        assert len(remove_duplicates([dict(local), dict(linked, url=path)])[0]) == 2
    assert len(remove_duplicates([dict(local, url=base), dict(linked, url=base)])[0]) == 2


def test_local_and_national_techpark_same_detail_page():
    from deduplication import unique_cross_posts
    url='https://dgtp.or.kr/bbs/BoardControllView.do?bbsId=BBSMSTR_000000000003&nttId=15908'
    local=dict(id=1,title='입주기업 모집공고',source_site='대구테크노파크',url=url,
               tender_number='대구테크노파크-12345678',status='일반',announced_date=datetime(2026,12,9))
    other=dict(local,id=2,source_site='전국 테크노파크 사업공고',tender_number='FEED:ktpa:11254')
    aliases={}
    assert unique_cross_posts([other,local],aliases=aliases)==[local]
    assert aliases=={2:1}
    assert len(remove_duplicates([dict(other),dict(local)])[0])==1
    for change in (dict(status='취소공고'),dict(url=url+'0'),dict(title='재공고')):
        assert len(unique_cross_posts([local,dict(other,**change)]))==2


def test_seoul_cancellation_supersedes_g2b_and_reverse(make_tender):
    from deduplication import inactive_notices
    base = 'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK01895299&bidPbancOrd='
    a = make_tender(tender_number='R26BK01895299', url=base+'000', announced_date=datetime(2026,12,11,13))
    b = make_tender(tender_number='서울-1', source_site='서울특별시 입찰공고', title='용역 (취소공고)',
                    url=base+'001&pbancType=pbanc', announced_date=datetime(2026,12,12))
    assert inactive_notices([a]) == {a.tender_number:'취소'}
    assert inactive_notices([b]) == {b.tender_number:'취소'}
    c = make_tender(tender_number='서울-2', source_site=b.source_site, url=base+'002',
                    announced_date=datetime(2026,12,13))
    assert inactive_notices([a,c]) == {a.tender_number:'이전 공고'}
    make_tender(tender_number='R26BK01895299-003', url=base+'003',
                status='취소공고', announced_date=datetime(2026,12,14))
    assert inactive_notices([c]) == {c.tender_number:'취소'}


def test_g2b_receipt_after_seoul_enriches_existing_deadline(app, make_tender):
    from scheduler import _refresh_notice
    link = 'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK01895299&bidPbancOrd=000'
    a = make_tender(tender_number='서울-1', source_site='서울특별시 입찰공고',
                    url=link+'&pbancType=pbanc',deadline_date=None)
    row = notice('R26BK01895299', url=link, deadline_date=DEADLINE, _site_key='g2b_api')
    assert mark_duplicates_in_db(app,[row]) == ([],1)
    assert row['duplicate_of'] == a.tender_number
    assert _refresh_notice(a,row) and a.deadline_date == DEADLINE
    assert a.source_site == '서울특별시 입찰공고' and a.tender_number == '서울-1'


@pytest.mark.parametrize('url,source', [
    ('https://www.bizinfo.go.kr/sii/siia/selectSIIA200Detail.do?pblancId=PBLN_000000000128345', '중소벤처 24'),
    ('https://www.gntp.or.kr/biz/applyInfoN/3871', '경남테크노파크'),
])
def test_same_article_in_aggregator_and_original(app, make_tender, url, source):
    make_tender(**notice('original', source_site=source, url=url))
    other = notice('FEED:portal:102', source_site='지원 통합', url=url)
    assert mark_duplicates_in_db(app, [other]) == ([], 1)
    assert not other.get('duplicate_of')  # 타 기관 글로 기존 자료를 수정하지 않는다.
    copies = [notice('FEED:org:102', source_site='직접', url=url),
              notice('FEED:portal:100', source_site='지원 통합', url=url)]
    assert len(remove_duplicates(copies)[0]) == 1


def test_same_list_url_distinct_ids_stay_distinct():
    posts = [notice('FEED:a:1', source_site='기관1', url='https://example.org/list?bbsId=3'),
             notice('FEED:b:2', source_site='기관2', url='https://example.org/list?bbsId=3')]
    assert remove_duplicates(posts)[0] == posts


@pytest.mark.parametrize('url', [
    'https://www.ptp.or.kr/main/board/view.do?menu_idx=116&manage_idx=15&board_idx=8288',
    'https://www.ctp.or.kr/business/datadetail.do?seq=2709728',
])
def test_tp_aggregator_prefers_original_publishers_deadline(url):
    portal = notice('FEED:ktpa:11525', source_site='전국 테크노파크 사업공고', url=url, deadline_date=None)
    own = notice('FEED:ptp:8288', source_site='기관', url=url)
    assert remove_duplicates([portal, own])[0] == [own]


def test_direct_procurement_alio_dates_and_ambiguity():
    from deduplication import unique_cross_posts
    direct = notice('FEED:korail_bid:931034-00-00', source_site='코레일 직접')
    portal = notice('ALIO-33', source_site=ALIO, deadline_date=DEADLINE.replace(hour=23,minute=59,second=59))
    assert unique_cross_posts([portal, direct]) == [direct]
    other = dict(direct, tender_number='FEED:korail_bid:931035-00-00')
    assert unique_cross_posts([portal, direct, other]) == [portal, direct, other]
    assert len(unique_cross_posts([portal, dict(direct, status='취소공고')])) == 2


def test_expressway_revision_respects_lot_and_outside_filters(make_tender):
    from deduplication import current_notices, procurement_version
    def post(code, status):
        return make_tender(**notice('FEED:ex_service:' + code, status=status, source_site='도로공사',
                                    announced_date=datetime(2026, 12, 1)))
    first = post('202611805-1-1', '일반')
    other = post('202611805-2-1', '일반')
    latest = post('202611805-1-2', '변경공고')
    assert procurement_version(latest) == ('FEED:ex_service:202611805-1-1', 2)
    assert current_notices([first, other, latest]) == [other, latest]
    post('202611805-1-3', '취소공고')
    assert current_notices([first, other, latest]) == [other]


def notice(number, **kw):
    values = dict(tender_number=number, title='통합정보시스템 유지관리 용역',
                  agency='한국철도공사', deadline_date=DEADLINE, source_site=G2B, status='등록공고')
    values.update(kw)
    return values


def test_verified_cross_post_can_use_the_head_office_instead_of_the_branch():
    from deduplication import unique_cross_posts

    main = notice('R26BK01902907', id=1, agency='조달청', demand_agency='한국농어촌공사 충남지역본부',
                  estimated_price=10000000)
    mirror = notice('ALIO-23', id=2, source_site=ALIO, status='일반', agency='한국농어촌공사',
                    estimated_price=None, url='https://www.alio.go.kr/occasional/bidDtl.do?seq=23')
    assert unique_cross_posts([main, dict(mirror, agency=main['demand_agency'])]) == [main]
    assert unique_cross_posts([main, mirror]) == [main, mirror]
    mirror['extra_data'] = '{"notice_verification":{"g2b_ref":["R26BK01902907","000"]}}'
    aliases = {}
    assert unique_cross_posts([mirror, main], aliases=aliases) == [main]
    assert aliases == {2: 1}
    for change in (dict(title='다른 사업'), dict(tender_number='R26BK01902907-001'),
                   dict(demand_agency='한국철도공사'), dict(status='사전규격'),
                   dict(deadline_date=DEADLINE.replace(day=25)), dict(status='재공고')):
        assert len(unique_cross_posts([mirror, dict(main, **change)])) == 2
    assert len(unique_cross_posts([mirror, main, dict(main, id=3)])) == 3


def test_same_title_is_not_an_id_in_db_or_batch(app, make_tender):
    make_tender(**notice('R26BK00000001'))
    batch = [notice('R26BK00000002'), notice('R26BK00000003', agency='한국전력공사'),
             notice('R26BD00000001', source_site='나라장터 사전규격 (용역)', status='사전규격'),
             notice('R26BK00000004', status='재공고')]
    assert mark_duplicates_in_db(app, batch) == (batch, 0)


def test_repeated_number_keeps_bookmark_and_reports_representative(app, make_user, make_tender, bookmark):
    original = make_tender(**notice('R26BK00000001'))
    bookmark(make_user(), original)
    repeat = notice('R26BK00000001', title='제목 수정')
    first, second = notice('R26BK00000002'), notice('R26BK00000002')
    assert mark_duplicates_in_db(app, [repeat, first, second]) == ([first], 2)
    assert [(r['duplicate_reason'], r['duplicate_of']) for r in (repeat, second)] == [
        ('number', 'R26BK00000001'), ('number', 'R26BK00000002')]
    assert Bookmark.query.one().tender_id == original.id and Tender.query.count() == 1


@pytest.mark.parametrize('url', [
    'https://www.gb.go.kr/Main/page.do?mnu_uid=6789&BD_CODE=gosi_notice',
    'https://www.g2b.go.kr', 'https://test.kr/bbs/BoardControll.do?bbsId=13',
])
def test_shared_listing_is_not_an_id_even_if_one_new_item(app, make_tender, url):
    make_tender(**notice('경상북도-11111111', source_site='경상북도', url=url))
    item = notice('경상북도-1658053', source_site='경상북도', url=url)
    assert mark_duplicates_in_db(app, [item]) == ([item], 0)


@pytest.mark.parametrize('site,old,new', [
    ('경남테크노파크', 'https://www.gntp.or.kr/biz/applyInfo/3869',
     'https://www.gntp.or.kr/biz/applyInfoN/3869'),
    ('경상남도', 'https://minwon.gyeongnam.go.kr/citynet/jsp/sap/SAPGosiBizProcess.do?sno=56342',
     'https://minwon.gyeongnam.go.kr/citynet/jsp/sap/SAPGosiBizProcess.do?sno=56342'),
])
def test_new_source_id_resolves_to_legacy_detail(app, make_tender, site, old, new):
    original = make_tender(**notice(site + '-ABCD1234', source_site=site, url=old))
    item = notice(site + '-새번호', source_site=site, title='원문 제목 수정', url=new)
    assert mark_duplicates_in_db(app, [item]) == ([], 1)
    assert (item['duplicate_reason'], item['duplicate_of']) == ('url', original.tender_number)


def test_same_g2b_detail_across_channels_prefers_g2b_without_rewriting_another_source():
    link = 'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK00000001&bidPbancOrd=000'
    other = notice('서울-101', source_site='서울특별시 입찰공고', status='일반', url=link + '&pbancType=pbanc')
    g2b = notice('R26BK00000001', url=link)
    assert remove_duplicates([other, g2b]) == ([g2b], [other])
    assert other['duplicate_reason'] == 'url' and 'duplicate_of' not in other


@pytest.mark.parametrize('changed', [
    {'agency': '한국전력공사'}, {'deadline_date': None},
    {'deadline_date': datetime(2026, 12, 25)}, {'status': '재공고'}, {'status': '사전규격'},
])
def test_cross_post_requires_matching_agency_deadline_and_stage(app, make_tender, changed):
    make_tender(**notice('R26BK00000001'))
    item = notice('ALIO-123', source_site=ALIO, **changed)
    assert mark_duplicates_in_db(app, [item]) == ([item], 0)


def test_distinct_numbers_in_one_channel_are_not_collapsed_via_another(app, make_tender):
    make_tender(**notice('ALIO-123', source_site=ALIO))
    batch = [notice('R26BK00000001'), notice('R26BK00000002')]
    assert mark_duplicates_in_db(app, batch) == (batch, 0)


def test_nia_procurement_requires_more_than_equal_title(app, make_tender):
    from deduplication import unique_cross_posts
    original = make_tender(**notice('R26BK00000001', agency='한국지능정보사회진흥원'))
    item = notice('NIA-A', title='[조달입찰공고] 통합정보시스템 유지관리 용역',
                  agency='한국지능정보사회진흥원', source_site='한국지능정보사회진흥원')
    assert mark_duplicates_in_db(app, [item]) == ([item], 0)
    assert unique_cross_posts([original, item]) == [original]
    later = dict(item, deadline_date=datetime(2026, 12, 28))
    assert mark_duplicates_in_db(app, [later]) == ([later], 0)
    assert unique_cross_posts([original, later]) == [original, later]


def test_g2b_link_ignores_display_option_but_keeps_revision(app, make_tender):
    link = 'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK00000001&bidPbancOrd='
    make_tender(**notice('R26BK00000001', url=link + '000'))
    first = notice('서울-101', source_site='서울특별시 입찰공고', url=link + '000&pbancType=pbanc',
                   title='원문과 다른 제목', deadline_date=None)
    later = dict(first, tender_number='서울-102', url=link + '001&pbancType=pbanc')
    assert mark_duplicates_in_db(app, [first, later]) == ([later], 1)
    assert first['duplicate_reason'] == 'url' and 'duplicate_of' not in first


def test_distinct_board_ids_survive_same_listing_with_query_ids(app, make_tender):
    url = 'https://example.test/board/list.do?id=123'
    make_tender(**notice('경상북도-100', url=url, source_site='경상북도'))
    item = notice('경상북도-101', url=url, source_site='경상북도')
    assert mark_duplicates_in_db(app, [item]) == ([item], 0)


def test_nonzero_g2b_revision_has_its_own_identity_in_batch_and_db(app, make_tender):
    first = notice('R26BK00000001')
    second = notice('R26BK00000001-001', status='변경공고')
    assert remove_duplicates([second, first]) == ([second, first], [])
    make_tender(**first)
    assert mark_duplicates_in_db(app, [second]) == ([second], 0)


def test_legacy_number_saved_with_nonzero_revision_keeps_the_original_link(app, make_tender):
    link = 'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK00000001&bidPbancOrd='
    original = make_tender(**notice('R26BK00000001', url=link + '001', status='변경공고'))
    zero = notice('R26BK00000001', url=link + '000')
    one = notice('R26BK00000001-001', url=link + '001', status='변경공고')
    assert mark_duplicates_in_db(app, [one, zero]) == ([zero], 1)
    assert one['duplicate_of'] == original.tender_number
    assert zero['tender_number'] == 'R26BK00000001-000'
    make_tender(**zero)
    again = notice('R26BK00000001', url=link + '000')
    assert mark_duplicates_in_db(app, [again]) == ([], 1)
    assert again['duplicate_of'] == 'R26BK00000001-000'


def test_nia_display_skips_other_agencies_and_preliminary_specs(make_tender):
    from deduplication import unique_cross_posts
    site = '한국지능정보사회진흥원'
    title = '통합정보시스템 유지관리 용역'
    nia = make_tender(**notice('NIA-A', title='[조달입찰공고] ' + title, agency=site, source_site=site))
    other = make_tender(**notice('R26BK00000001', agency='다른 기관'))
    spec = make_tender(**notice('R26BD00000001', agency=site, source_site='나라장터 사전규격 (용역)', status='사전규격'))
    assert unique_cross_posts([nia, other, spec]) == [nia, other, spec]
    assert not nia.is_duplicate


@pytest.mark.parametrize('existing_first', [False, True])
def test_matching_metadata_without_a_common_id_keeps_both_sources(app, make_tender, existing_first):
    first = notice('ALIO-123', source_site=ALIO, status='일반')
    second = notice('R26BK00000001')
    if existing_first:
        first, second = second, first
    make_tender(**first)
    assert mark_duplicates_in_db(app, [second]) == ([second], 0)


def test_same_generic_title_hash_with_distinct_articles_can_be_recrawled(app, make_tender):
    first = notice('부산광역시-154CF142', source_site='부산광역시', url='https://www.busan.go.kr/nbgosi/view?sno=111')
    second = dict(first, url='https://www.busan.go.kr/nbgosi/view?sno=112')
    batch = [first.copy(), second.copy()]
    assert mark_duplicates_in_db(app, batch) == (batch, 0)
    assert batch[0]['tender_number'] != batch[1]['tender_number']
    for t in batch:
        make_tender(**t)
    assert mark_duplicates_in_db(app, [second, first]) == ([], 2)
    assert [first['duplicate_of'], second['duplicate_of']] == [t['tender_number'] for t in batch]


def test_alio_display_uses_strict_match_and_preserves_rows_and_sort_order(make_tender):
    from deduplication import unique_cross_posts

    alio = make_tender(**notice('ALIO-123', source_site=ALIO, status='일반', agency='한전KDN',
                               title='[재공고] 한전 ERP 연결결산분야 유지운영 인력지원',
                               deadline_date=datetime(2026, 12, 24, 23, 59)))
    g2b = make_tender(**notice('R26BK01898651', agency='조달청', demand_agency='한전KDN(주)',
                               title='[재공고] 한전 ＥＲＰ 연결결산분야 유지운영 인력지원', status='재공고'))
    assert unique_cross_posts([alio, g2b]) == [alio]
    assert unique_cross_posts([g2b, alio]) == [g2b]
    assert Tender.query.filter_by(is_duplicate=False).count() == 2


@pytest.mark.parametrize('change', [
    {'agency': '한국철도공사 서울본부'}, {'deadline_date': None},
    {'deadline_date': datetime(2026, 12, 25)}, {'status': '재공고'}, {'status': '사전규격'},
    {'status': '변경공고'}, {'status': '취소공고'}, {'tender_number': 'R26BK00000001-001'},
])
def test_alio_display_preserves_distinct_notices(make_tender, change):
    from deduplication import unique_cross_posts

    alio = make_tender(**notice('ALIO-123', source_site=ALIO, status='일반'))
    g2b = make_tender(**dict(notice('R26BK00000001'), **change))
    assert unique_cross_posts([g2b, alio]) == [g2b, alio]


def test_alio_display_never_chooses_between_ambiguous_matches(make_tender):
    from deduplication import unique_cross_posts

    rows = [make_tender(**notice('ALIO-123', source_site=ALIO, status='일반')),
            make_tender(**notice('R26BK00000001')), make_tender(**notice('R26BK00000002'))]
    assert unique_cross_posts(rows) == rows


def test_bookmarked_cross_post_can_be_counted_under_displayed_id(make_tender):
    from deduplication import unique_cross_posts

    rows = [make_tender(**notice('R26BK00000001')),
            make_tender(**notice('ALIO-123', source_site=ALIO, status='일반'))]
    aliases = {}
    assert unique_cross_posts(rows, aliases=aliases) == [rows[0]]
    assert aliases == {rows[1].id: rows[0].id}


def test_alio_date_only_yields_to_exact_time_in_results_but_not_chronology(make_tender):
    from deduplication import unique_cross_posts
    alio = make_tender(**notice('ALIO-123', source_site=ALIO, status='일반',
                               deadline_date=DEADLINE.replace(hour=23, minute=59, second=59)))
    exact = make_tender(**notice('R26BK00000001'))
    aliases = {}
    assert unique_cross_posts([alio, exact], aliases=aliases) == [exact]
    assert aliases == {alio.id: exact.id}
    assert unique_cross_posts([alio, exact], keep_earliest=True) == [alio]


def test_reused_g2b_link_does_not_override_a_different_explicit_order(app, make_tender):
    link = 'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK00000001&bidPbancOrd=000'
    make_tender(**notice('R26BK00000001', url=link))
    correction = notice('R26BK00000001-001', status='변경공고', url=link)
    assert mark_duplicates_in_db(app, [correction]) == ([correction], 0)


def test_title_hash_collision_stays_resolved_after_page_change(app, make_tender):
    first = notice('부산광역시-154CF142', source_site='부산광역시',
                   url='https://www.busan.go.kr/nbgosi/view?sno=111&curPage=1')
    second = dict(first, url='https://www.busan.go.kr/nbgosi/view?sno=112&curPage=1')
    stored, _ = mark_duplicates_in_db(app, [first.copy(), second.copy()])
    assert len(stored) == 2
    for row in stored:
        make_tender(**row)
    second['url'] = 'https://www.busan.go.kr/nbgosi/view?sno=112&curPage=2'
    assert mark_duplicates_in_db(app, [second]) == ([], 1)
    assert second['duplicate_of'] == stored[1]['tender_number']


def test_repeated_reference_does_not_turn_the_first_occurrence_into_a_duplicate():
    row = notice('R26BK00000001')
    kept, repeated = remove_duplicates([row, row])
    assert len(kept) == len(repeated) == 1
    assert not kept[0]['is_duplicate'] and repeated[0]['is_duplicate']


def test_current_notices_checks_out_of_scope_revisions_without_changing_history(make_tender):
    from deduplication import current_notices

    original = make_tender(**notice('R26BK00000001'))
    cancelled = make_tender(**notice('R26BK00000001-001', status='취소공고', deadline_date=None))
    second = make_tender(**notice('R26BK00000002'))
    change = make_tender(**notice('R26BK00000002-003', status='변경공고', title='수정된 제목'))
    other = make_tender(**notice('R26BK00000003'))
    alio = make_tender(**notice('ALIO-123', source_site=ALIO, status='취소공고'))
    assert current_notices([original, other, second]) == [other]
    assert current_notices([change, cancelled, second, other, alio, original]) == [change, other]
    assert Tender.query.filter_by(is_duplicate=False).count() == 6


def test_current_notices_understands_legacy_url_and_keeps_other_stages(make_tender):
    from deduplication import current_notices

    link = 'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK00000001&bidPbancOrd=001'
    day = datetime(2026, 12, 12)
    change = make_tender(**notice('R26BK00000001', url=link, status='변경공고', announced_date=day))
    zero = make_tender(**notice('R26BK00000001-000', announced_date=day))
    pre = make_tender(**notice('R26BD00000001', source_site='나라장터 사전규격 (용역)', status='사전규격'))
    assert current_notices([zero, pre]) == [pre]
    assert current_notices([change, zero, pre]) == [change, pre]


def test_current_notices_does_not_assume_an_older_notice_is_a_later_correction(make_tender):
    from deduplication import current_notices

    candidate = make_tender(**notice('R26BK00000001', announced_date=datetime(2026, 12, 12)))
    make_tender(**notice('R26BK00000001-001', status='취소공고', announced_date=datetime(2026, 12, 1)))
    assert current_notices([candidate]) == [candidate]


def test_alio_cancel_matches_only_one_prior_notice_in_same_round(make_tender):
    from deduplication import current_notices
    def post(n, title, agency='공기업'):
        return make_tender(**notice(f'ALIO-{n}', source_site=ALIO, agency=agency, title=title,
                                    announced_date=datetime(2026, 12, 10),
                                    status='취소공고' if '취소공고' in title else '일반'))
    first = post(1, '점검 용역')
    post(2, '[취소공고] 점검 용역')
    second = post(3, '점검 용역')
    post(4, '[취소공고] 점검 용역')
    reopened = post(5, '점검 용역')
    numbered = post(6, '[K260891010] 장비 구매')
    other = post(7, '[K260891011] 장비 구매')
    another = post(8, '[K260891010] 장비 구매', '다른 기관')
    post(9, '[취소공고K260891010] 장비 구매')
    twins = [post(10, '소독'), post(11, '소독')]
    post(12, '[취소공고] 소독')
    assert current_notices([first, second, reopened, numbered, other, another, *twins]) == [
        reopened, other, another, *twins]
    assert current_notices([first]) == []
    assert current_notices([twins[0]]) == [twins[0]]


def test_current_notices_batches_revision_lookup(app, make_tender):
    from sqlalchemy import event
    from database import db
    from deduplication import current_notices

    for i in range(12):
        make_tender(**notice(f'R26BK{i:08d}'))
    make_tender(**notice('R26BK00000005-002', status='취소공고', announced_date=None))
    candidates = Tender.query.filter_by(status='등록공고').all()
    calls = []

    def count_queries(*_):
        calls.append(1)

    event.listen(db.engine, 'before_cursor_execute', count_queries)
    try:
        active = current_notices(candidates)
    finally:
        event.remove(db.engine, 'before_cursor_execute', count_queries)
    assert active == [r for r in candidates if r.tender_number != 'R26BK00000005']
    assert len(calls) == 1
