"""개인 메일 후보 선별. 사이트 검색·점수나 인터넷 연결 없이 SQLite 사본으로 확인한다."""
from datetime import datetime
import json
import sqlite3

import pytest

from digest_selection import select_items


NOW = datetime(2026, 12, 21, 15, 0)
G2B = '나라장터 API (용역)'
ALIO = '알리오 공공기관 입찰공고'


@pytest.fixture
def conn():
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE tenders (
            id INTEGER PRIMARY KEY, title TEXT, tender_number TEXT, source_site TEXT, agency TEXT,
            demand_agency TEXT, status TEXT, announced_date TEXT, deadline_date TEXT, url TEXT,
            extra_data TEXT, is_duplicate INTEGER DEFAULT 0
        );
        CREATE TABLE hr_news (
            id INTEGER PRIMARY KEY, title TEXT, original_link TEXT, naver_link TEXT, pub_date TEXT,
            source TEXT, passages TEXT, is_noise INTEGER DEFAULT 0, tier INTEGER DEFAULT 3
        );
        CREATE TABLE digest_news AS SELECT * FROM hr_news;
    """)
    yield db
    db.close()


def news(db, n, title, passage='서울시에서 초등학생 대상 AI 교육 정책을 내년부터 본격 추진하겠다고 밝혔다.',
         date='2026-12-21T07:00:00+09:00', link=None, noise=0):
    table = 'hr_news' if n > 0 else 'digest_news'
    db.execute(f'INSERT INTO {table} VALUES (?,?,?,?,?,?,?,?,?)',
               (n, title, link or f'https://news.example/{n}', '', date, 'news.example',
                json.dumps({'AI 교육': passage}, ensure_ascii=False), noise, 2))


def tender(db, n, title='AI 교육 서비스', site=G2B, status='등록공고', number=None, url=None,
           deadline='2026-12-23 15:00:00', extra=None, duplicate=0, day='2026-12-19 00:00:00'):
    db.execute('INSERT INTO tenders VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
               (n, title, number or f'R26BK{n:08}', site, '서울시', None, status, day, deadline,
                url, json.dumps(extra or {}, ensure_ascii=False), duplicate))


def test_news_uses_title_and_snippet_not_search_labels_or_marketing(conn):
    news(conn, 1, '서울시, 올해부터 AI 교육 과정 개편')
    news(conn, 2, '서울시, 공공주택 대량 공급 확정')
    news(conn, 3, '도로 건설사 AI 교육 실시', '이 기사는 실제로 새로운 아파트 분양 소식만을 다룬 자료다.')
    news(conn, 4, '서울시 AIR 교육 정책 시행')
    news(conn, 5, '[광고] 제주도 AI 교육 프로그램')
    news(conn, 6, '전국 AI 교육 현황 공개', noise=1)
    news(conn, 7, '전국 AI 교육 현황 공개', link='javascript:alert(1)')
    news(conn, 8, '전국 AI 교육 현황 공개', date='2026-12-21T15:00:01+09:00')
    news(conn, 9, '전국 AI 교육 현황 공개', date='2026-12-13T23:59:59+09:00')
    news(conn, 10, 'AI 교육 창업 정책 설명회', '전국 지자체의 AI 교육 설명회에서 게임이나 도박 예방 사례를 소개했다.')
    news(conn, 11, 'AI 교육 창업관련 출처 확인', 'AI 교육.')
    news(conn, 12, 'AI 교육 창업 동향 살펴보니')
    conn.execute("UPDATE hr_news SET passages = 'bad' WHERE id = 12")
    result = select_items(conn, {'news_keywords': ['ai+교육'], 'news_exclude': ['게임+도박']}, NOW)
    assert not result['tenders']
    assert [item['id'] for item in result['news']] == [1]
    assert result['news'][0]['reason'] == 'ai+교육'
    assert '초등학생' not in str(result)


def test_news_combines_both_sources_without_repeats(conn):
    title = '강릉시, 도내 최초 인공지능(AI) 교육 추진'
    news(conn, 1, title)
    news(conn, 2, '강릉시 도내 최초 인공지능 AI 교육 추진!')
    news(conn, -1, '강릉시 미래 일자리 AI 교육 강연', link='https://news.example/1')
    news(conn, -2, '대전시, 로봇 스마트 농업 일자리 지원', '로봇 산업 분야에서 스마트 농업 일자리를 지원하는 사업을 시행한다.')
    prefs = {'news_keywords': ['ai', '로봇']}
    first = select_items(conn, prefs, NOW)['news']
    assert len(first) == 2 and -2 in {row['id'] for row in first}
    assert select_items(conn, prefs, NOW)['news'] == first
    conn.execute('DROP TABLE hr_news')
    assert len(select_items(conn, prefs, NOW)['news']) == 2


def test_versions_applied_before_keywords_deadline_or_duplicate_filters(conn):
    tender(conn, 1)
    tender(conn, 2, '사업종료', number='R26BK00000001-001', status='취소공고',
           deadline='2026-12-19 10:00:00', duplicate=1)
    tender(conn, 3, 'AI 교육 공급')
    tender(conn, 4, 'AI 교육 공급 변경', number='R26BK00000003-001', status='변경공고')
    tender(conn, 5, 'AI 교육 공급 변경')  # 같은 제목, 별도 발주
    tender(conn, 6, deadline='2026-12-21 15:00:00')
    tender(conn, 7, day='2026-12-22 00:00:00')
    tender(conn, 8, status='결과공고')
    tender(conn, 9, duplicate=1)
    tender(conn, 10, extra={'application_status': '접수마감'}, number='FEED:x:123', site='시청')
    tender(conn, 11, 'AI 교육 장비 구매')
    tender(conn, 12, 'AI 교육 신청 취소공고', site='시청', status='일반')
    items = select_items(conn, {'tender_keywords': ['AI+교육'], 'tender_exclude': ['장비']}, NOW)['tenders']
    assert {row['id'] for row in items} == {4, 5}
    assert len({row['key'] for row in items}) == 2


def test_g2b_preferred_and_same_bid_cancellations_apply_to_alio(conn):
    tender(conn, 1)
    tender(conn, 2, status='취소공고', number='R26BK00000001-001')
    tender(conn, 3)
    for i, ref in enumerate([(1, '000'), (1, '001'), (3, '000')], 11):
        tender(conn, i, site=ALIO, status='일반', number=f'ALIO-{i}',
               url=f'https://www.alio.go.kr/occasional/bidDtl.do?seq={i}',
               deadline='2026-12-23 23:59:59',
               extra={'notice_verification': {'g2b_ref': [f'R26BK{ref[0]:08}', ref[1]]}})
    prefs = {'tender_keywords': ['교육']}
    items = select_items(conn, prefs, NOW)['tenders']
    assert [row['id'] for row in items] == [3]
    conn.execute('DELETE FROM tenders WHERE id = 3')
    assert select_items(conn, prefs, NOW)['tenders'][0]['key'] == items[0]['key']


def test_administrative_title_exceptions_and_unknown_deadlines(conn):
    for i, title in enumerate([
        '채용촉진 지원사업 사업수행기관 모집 공고',
        '불법주정차 단속장비 유지보수 용역 견적제출',
        '기술보증기금 채용 대행 용역',
        '선정결과 안내 및 추가 모집',
        '기간제 채용 합격자 발표',
        '주민등록 직권조치 공시송달',
        '제안서 평가결과 공개',
        '계약직 직원 채용 안내',
    ], 1):
        tender(conn, i, title, '부산시', status='일반', deadline=None)
    result = select_items(conn, {'tender_keywords': ['채용', '불법주정차', '결과', '주민등록']}, NOW)
    assert {row['id'] for row in result['tenders']} == {1, 2, 3, 4}
    assert all('미확인' in row['deadline'] for row in result['tenders'])


def test_disabled_no_queries_and_bounded_results(conn):
    assert select_items(conn, {}, NOW) == {'tenders': [], 'news': []}
    for n in range(1, 60):
        tender(conn, n)
    conn.execute('PRAGMA query_only=ON')
    assert len(select_items(conn, {'tender_keywords': ['교육']}, NOW)['tenders']) == 50


def test_syndication_and_query_evidence(conn):
    lead = '충남대학교가 AI 전공 학생의 실무 능력을 객관적으로 파악하는 평가 환경을 조성해 취업 준비로 연결한다.'
    news(conn, 1, '충남대, AI 전공생 역량 진단… 실무형 교육 강화 나선다', lead)
    news(conn, 2, '충남대 AI전공 학생 수준별 맞춤형 AI 교육 설계', lead.replace('취업 준비로', '현장 경험으로'))
    news(conn, 3, '충남대 AI 교육 기념 커피차 캠페인', '충남대학교가 AI 인재 교육을 기념하기 위해 학생들에게 무료 커피를 제공했다.')
    news(conn, 4, '충남대 AI 교육 트랙 공개', 'AI 관련 교내 모집 공고가 처음으로 홈페이지에 공개된다.', link='https://x:y@host.example')
    news(conn, 5, '충남대 AI 교육 트랙 개설', 'AI 관련 교내 모집 공고가 처음으로 홈페이지에 공개된다.', link='https://host.example:a')
    result = select_items(conn, {'news_keywords': ['AI 교육', 'AI+교육']}, NOW)
    assert [item['id'] for item in result['news']] == [3, 2]


def test_cancellation_with_unlinked_alio_does_not_resurrect_earlier_post(conn):
    tender(conn, 1, '공공기관 교육 대행', ALIO, '일반', number='ALIO-100')
    tender(conn, 2, '[취소공고] 공공기관 교육 대행', ALIO, '취소공고', number='ALIO-102')
    tender(conn, 3, '공공기관 교육 대행', ALIO, '재공고', number='ALIO-103')
    result = select_items(conn, {'tender_keywords': ['교육']}, NOW)
    assert [item['id'] for item in result['tenders']] == [3]


def test_unverified_crosspost_with_one_matching_deadline_prefers_g2b(conn):
    tender(conn, 1)
    tender(conn, 2, site=ALIO, status='일반', number='ALIO-101',
           deadline='2026-12-23 23:59:59')
    result = select_items(conn, {'tender_keywords': ['교육']}, NOW)
    assert [item['id'] for item in result['tenders']] == [1]


def test_invalid_source_dates_and_future_revisions(conn):
    news(conn, 1, '전국 AI 교육 지원 예고', date='2026-12-19oops')
    news(conn, 2, '청소년 AI 교육 자료 모음', date='2026-12-21T15:00:00+09:00')
    tender(conn, 1, day='2026-12-14 00:00:00')
    tender(conn, 2, status='취소공고', number='R26BK00000001-001', day='2026-12-21 17:00:00')
    tender(conn, 3, day='2026-12-13 23:59:59')
    tender(conn, 4, extra={'application_status': ['지원']})
    result = select_items(conn, {'news_keywords': ['AI'], 'tender_keywords': ['AI']}, NOW)
    assert [row['id'] for row in result['news']] == [2]
    assert [row['id'] for row in result['tenders']] == [4, 1]


def test_only_saved_batch_before_limit_including_late_notices(conn):
    # 50개를 넘는 다른 회차의 공고와 이번에 비로소 찾은 오래된 공고.
    for i in range(1, 62):
        tender(conn, i)
    tender(conn, 101, day='2026-11-01 13:00:00')
    tender(conn, 102, day='2026-11-02 13:00:00', deadline='2026-12-20 23:00:00')
    tender(conn, 103, status='취소공고')
    prefs = {'tender_keywords': ['교육']}
    conn.execute('PRAGMA query_only=ON')
    assert len(select_items(conn, prefs, NOW)['tenders']) == 50
    all_nums = {f'R26BK{i:08d}' for i in range(1,62)}
    assert len(select_items(conn, prefs, NOW, new_numbers=all_nums)['tenders']) == 61
    nums = {'R26BK00000001', 'R26BK00000101', 'R26BK00000102', 'R26BK00000103'}
    rows = select_items(conn, prefs, NOW, new_numbers=nums)['tenders']
    assert [r['id'] for r in rows] == [1, 101]


def test_empty_batch_keeps_news_and_sends_no_old_tenders(conn):
    tender(conn, 1)
    news(conn, 1, '서울시, 올해부터 AI 교육 과정 개편')
    prefs = {'tender_keywords': ['교육'], 'news_keywords': ['AI']}
    items = select_items(conn, prefs, NOW, new_numbers=set())
    assert items['tenders'] == []
    assert [r['id'] for r in items['news']] == [1]


def test_batch_considers_existing_corrections_and_cross_posts(conn):
    tender(conn, 1, day='2026-11-15 13:00:00')
    tender(conn, 2, title='공급 취소 안내', number='R26BK00000001-001', status='취소공고',
           day='2026-11-16 13:00:00', duplicate=1)
    tender(conn, 3, title='해양 교육', day='2026-11-15 13:00:00')
    tender(conn, 4, title='해양 교육', site=ALIO, status='일반', number='ALIO-4',
           deadline='2026-12-23 23:59:59')
    tender(conn, 5, title='직무 교육', site=ALIO, status='일반', number='ALIO-5')
    tender(conn, 6, title='[취소공고] 직무 교육', site=ALIO, status='취소공고', number='ALIO-6')
    tender(conn, 7, title='실무 교육', number='R26BK00000007-001', status='변경공고')
    tender(conn, 8, title='실무 교육')
    tender(conn, 9, title='실무 교육 정정', number='R26BK00000008-001', status='변경공고')
    numbers = {'R26BK00000001', 'ALIO-4', 'ALIO-5', 'R26BK00000007-001', 'R26BK00000008'}
    prefs = {'tender_keywords': ['교육']}
    assert [t['id'] for t in select_items(conn, prefs, NOW, new_numbers=numbers)['tenders']] == [7]
    numbers.add('R26BK00000003')
    assert {t['id'] for t in select_items(conn, prefs, NOW, new_numbers=numbers)['tenders']} == {7, 3}


def test_batch_honors_revisions_stored_under_a_city_number(conn):
    tender(conn, 1)
    tender(conn, 2, '사업 취소 안내', site='서울특별시 입찰공고', number='서울-101', status='취소공고',
           url='https://www.g2b.go.kr/link/PNPE027_01/single/?bidPbancNo=R26BK00000001&bidPbancOrd=001')
    result = select_items(conn, {'tender_keywords': ['교육']}, NOW, new_numbers={'R26BK00000001'})
    assert result['tenders'] == []
