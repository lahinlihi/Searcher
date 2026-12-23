"""동명 공고의 개별 번호와 동일 공고의 과거 보정 번호를 함께 지킨다."""
from hashlib import md5, sha256
from datetime import datetime

import pytest

from deduplication import mark_duplicates_in_db, remove_duplicates


def article(site, url):
    title = '공공기관 교육과정 위탁 운영'
    prefix = ''.join(c for c in site if c.isalnum())[:10]
    number = prefix + '-' + md5(title.encode()).hexdigest()[:8].upper()
    return dict(source_site=site, title=title, url=url, tender_number=number)


@pytest.mark.parametrize('site,template', [
    ('정보통신산업진흥원', 'https://www.nipa.kr/home/2-2/1700{}'),
    ('한국콘텐츠진흥원', 'https://www.kocca.kr/kocca/pims/view.do?intcNo=326D0003400{}&menuNo=204104'),
    ('한국과학창의재단', 'https://www.kosac.re.kr/menus/274/bns/PBANC_0000000000052{}?page=1'),
    ('한국과학창의재단', 'https://www.kosac.re.kr/menus/274/bns/ANCM00192{}?page=1'),
    ('산업통상부', 'https://www.motie.go.kr/kor/article/ATCL2826a2625/7145{}/view'),
    ('서울경제진흥원(SBA)', 'https://www.sba.seoul.kr/Pages/BusinessApply/PostingDetail.aspx?p=1&mid=5c1f0f82-3ced-f111-b404-d4f5ef4a1e3{}'),
    ('충남테크노파크', 'https://www.ctp.or.kr/business/datadetail.do?seq=270972{}'),
    ('포항테크노파크', 'https://www.ptp.or.kr/main/board/view.do?menu_idx=116&manage_idx=15&board_idx=828{}'),
])
def test_same_title_distinct_articles_and_repeat(app, make_tender, site, template):
    incoming = [article(site, template.format(i)) for i in (1, 2)]
    unique, repeats = mark_duplicates_in_db(app, [r.copy() for r in incoming])
    assert len(unique) == 2 and repeats == 0
    assert len({r['tender_number'] for r in unique}) == 2
    for row in unique:
        make_tender(**row)
    new, repeated = mark_duplicates_in_db(app, incoming[::-1])
    assert new == [] and repeated == 2
    assert [r['duplicate_of'] for r in incoming] == [r['tender_number'] for r in unique]


def test_seoul_same_number_with_distinct_revisions_is_repeatable(app, make_tender):
    url = 'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK01538794&bidPbancOrd={}&pbancType=pbanc'
    records = [article('서울특별시 입찰공고', url.format(n)) for n in ('000', '001', '002')]
    unique, _ = mark_duplicates_in_db(app, [r.copy() for r in records])
    assert len(unique) == 3
    for row in unique:
        make_tender(**row)
    assert mark_duplicates_in_db(app, records[::-1]) == ([], 3)
    assert [r['duplicate_of'] for r in records] == [r['tender_number'] for r in unique]


def test_seoul_prior_suffix_retains_original_number_and_other_revisions(app, make_tender):
    url = 'https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo={}&bidPbancOrd={}&pbancType=pbanc'
    site = '서울특별시 입찰공고'
    first = article(site, url.format('R26BK01538794', '000'))
    older = article(site, url.format('R26BK01538795', '001'))
    previous = older['tender_number'] + '-' + sha256(b'R26BK01538795').hexdigest()[:12]
    make_tender(**first)
    make_tender(**dict(older, tender_number=previous))
    another = article(site, url.format('R26BK01538795', '000'))
    new, duplicate = mark_duplicates_in_db(app, [another, older])
    assert new == [another] and duplicate == 1 and older['duplicate_of'] == previous
    assert another['tender_number'] not in (previous, first['tender_number'])


def test_page_options_and_unrelated_list_parameters_are_not_article_numbers():
    url = 'https://www.kocca.kr/kocca/pims/view.do?menuNo=204104&intcNo=326D00034009&pageIndex='
    rows = [article('한국콘텐츠진흥원', url + str(i)) for i in (1, 2)]
    assert len(remove_duplicates(rows)[0]) == 1
    rows = [article('기관', 'https://example.org/list?mid=' + str(i)) for i in (1, 2)]
    assert len(remove_duplicates(rows)[0]) == 1


def test_edited_title_matching_another_article_reuses_own_record(app, make_tender):
    first = article('정보통신산업진흥원', 'https://www.nipa.kr/home/2-2/17006')
    second = dict(first, url='https://www.nipa.kr/home/2-2/17007')
    make_tender(**first)
    prior = make_tender(**dict(second, title='변경 전 공고명', tender_number='정보통신산업진흥원-01234567'))
    assert mark_duplicates_in_db(app, [second]) == ([], 1)
    assert second['duplicate_of'] == prior.tender_number


@pytest.mark.parametrize('site, old, new', [
    ('성동구', 'https://www.sd.go.kr/main/selectBbsNttView.do?bbsNo=184&nttNo=363049&pageIndex=1',
     'https://www.sd.go.kr/main/selectBbsNttView.do?bbsNo=184&nttNo=363049&pageIndex=4'),
    ('부산광역시', 'https://www.busan.go.kr/nbgosi/view?sno=80763&gosiGbn=A&curPage=2',
     'https://www.busan.go.kr/nbgosi/view?sno=80763&gosiGbn=A&curPage=10'),
    ('보건복지부', 'https://www.mohw.go.kr/board.es?mid=a10501010100&bid=0003&list_no=1492882&nPage=1',
     'https://www.mohw.go.kr/board.es?mid=a10501010100&bid=0003&list_no=1492882&nPage=4'),
    ('한국콘텐츠진흥원', 'https://www.kocca.kr/kocca/pims/view.do?intcNo=326D00034009&menuNo=204104&pageIndex=1',
     'https://www.kocca.kr/kocca/pims/view.do?intcNo=326D00034009&menuNo=204104&pageIndex=2'),
    ('한국산업인력공단', 'https://www.hrdkorea.or.kr/3/1/1?k=55618&pageNo=&searchText=',
     'https://www.hrdkorea.or.kr/3/1/1?pageNo=4&k=55618&searchText=공지'),
    ('한국보건산업진흥원', 'https://www.khidi.or.kr/board/view?pageNum=1&rowCnt=10&no1=993&linkId=48943715&menuId=MENU01108&maxIndex=432',
     'https://www.khidi.or.kr/board/view?pageNum=8&no1=869&linkId=48943715&menuId=MENU01108&minIndex=128'),
])
def test_legacy_article_moves_and_title_changes_use_number_index(app, make_tender, site, old, new):
    from sqlalchemy import event
    from database import db
    prior = make_tender(source_site=site, url=old, tender_number=site + '-2026-12345', title='변경 전')
    incoming = article(site, new)
    reads = []
    def capture(conn, cursor, sql, params, context, many):
        if 'FROM tenders' in sql:
            reads.append((sql, params))
    event.listen(db.engine, 'before_cursor_execute', capture)
    try:
        assert mark_duplicates_in_db(app, [incoming]) == ([], 1)
    finally:
        event.remove(db.engine, 'before_cursor_execute', capture)
    assert incoming['duplicate_of'] == prior.tender_number
    assert reads and any('GLOB' in sql for sql, _ in reads)
    for sql, params in reads:
        plan = db.session.connection().exec_driver_sql('EXPLAIN QUERY PLAN ' + sql, params)
        assert all('SCAN tenders' not in row[3] for row in plan)
    assert len(remove_duplicates([article(site, old), dict(incoming, title='정정 후', tender_number=site + '-123')])[0]) == 1


def test_prefer_older_match_by_title_and_date(app, make_tender):
    site = '한국산업인력공단'
    url = 'https://www.hrdkorea.or.kr/3/1/1?k=55800&pageNo='
    incoming = dict(article(site, url + '4'), announced_date=datetime(2026, 5, 11))
    current = make_tender(**dict(incoming, url=url, tender_number=site + '-2026-34567'))
    make_tender(**dict(incoming, tender_number=site + '-2026-12345', title='예전 제목',
                       url=url, announced_date=datetime(2026, 5, 3)))
    assert mark_duplicates_in_db(app, [incoming]) == ([], 1)
    assert incoming['duplicate_of'] == current.tender_number


@pytest.mark.parametrize('other', [
    'https://example.com/3/1/1?k=55800&pageNo=2',
    'https://www.hrdkorea.or.kr/3/1/1?k=55801&pageNo=2',
    'https://www.hrdkorea.or.kr/3/1/1?k=55800&pageNo=2&bidPbancOrd=001',
])
def test_paged_artifacts_retain_domain_and_revision(other):
    site = '한국산업인력공단'
    rows = [article(site, 'https://www.hrdkorea.or.kr/3/1/1?k=55800&pageNo=1'), article(site, other)]
    assert len(remove_duplicates(rows)[0]) == 2
