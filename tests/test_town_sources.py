"""새올 공개 목록의 HTML 구조와 원문 링크를 시험한다."""
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from crawlers.notice_feed import NoticeCrawler
from crawlers.town_sources import FEEDS


FIXTURES = Path(__file__).parent / 'fixtures' / 'collectors_20261222'


@pytest.mark.parametrize('first,retry', [
    ('', True),
    ('<form name="form1"><input name="pageIndex" value="1"><input name="ofr_pageSize"></form>', True),
    ('<title>접근 제한</title>', False),
    ('<form name="form1"><input name="pageIndex" value="1"><input name="ofr_pageSize"></form>'
     '<script>alert("접근 제한")</script>', False),
    ('<form name="form1"><input name="pageIndex" value="2"></form>', False),
])
def test_hwasun_one_empty_first_page_recovery_with_no_block_bypass(monkeypatch, first, retry):
    key = 'hwasun_eminwon'
    worker = NoticeCrawler(key, FEEDS[key])
    row = """<table><tr><td>25</td><td>제2026-11호</td><td onclick="searchDetail('126')">모집</td>
             <td>지원과</td><td>2026-12-14</td></tr></table>"""
    sent = []
    def respond(request, **kwargs):
        sent.append(request.url)
        response = requests.Response()
        response.url = request.url
        response.status_code = 200
        response._content = (first if len(sent) == 1 else row).encode()
        return response
    monkeypatch.setattr(worker.session, 'send', respond)
    monkeypatch.setattr('time.sleep', lambda _: None)
    result = worker.crawl()
    assert len(sent) == 1 + int(retry) and len(set(sent)) == 1
    assert result['success'] is retry and worker.page_retries == int(retry)
    if not retry:
        assert result['errors']


def test_hwasun_stops_after_second_empty_and_reports_missing_rows(monkeypatch):
    key = 'hwasun_eminwon'
    worker = NoticeCrawler(key, FEEDS[key])
    sent = []
    def respond(request, **kwargs):
        sent.append(request.url)
        response = requests.Response()
        response.url = request.url
        response.status_code = 200
        response._content = b''
        return response
    monkeypatch.setattr(worker.session, 'send', respond)
    monkeypatch.setattr('time.sleep', lambda _: None)
    result = worker.crawl()
    assert not result['success'] and len(sent) == 2 and '빈 결과' in str(result['errors'])
    assert len(result['errors']) == 1 and '0바이트' in result['errors'][0]


def read_page(monkeypatch, key, rows, page=1, worker=None):
    feed = FEEDS[key]
    worker = worker or NoticeCrawler(key, feed)
    sent = []

    def respond(request, **kwargs):
        sent.append(request.url)
        response = requests.Response()
        response.status_code = 200
        response._content = f'<form name="form1"><table>{rows}</table></form>'.encode('utf-8')
        return response

    monkeypatch.setattr(worker.session, 'send', respond)
    batch = feed.fetch(worker, page)
    url, = sent
    return batch, urlsplit(url)


def test_yongin_page_two_and_complete_public_detail_parameters(monkeypatch):
    rows = """<tbody><tr><td>10525</td><td>용인시 고시 제2026-701호</td>
        <td><a href="#" onclick="javaScript:searchDetail('150419')">백암면 기초생활거점 조성사업</a></td>
        <td>농업정책과</td><td>2026-12-14</td><td>2026-12-14 ~ 2027-01-14</td><td>0</td></tr></tbody>"""
    batch, listing = read_page(monkeypatch, 'yongin_eminwon', rows, page=2)
    assert listing.netloc == 'eminwon.yongin.go.kr'
    query = parse_qs(listing.query)
    assert query['method'] == ['selectListOfrNotAncmt']
    assert query['methodnm'] == ['selectListOfrNotAncmtHomepage']
    assert query['pageIndex'] == ['2'] and query['ofr_pageSize'] == ['50']
    # 용인시에서 실제 2쪽을 받은 공개 목록 요청 그대로 보낸다.
    assert listing.query == (
        'Key=B_Subject&context=NTIS&homepage_pbs_yn=Y&jndinm=OfrNotAncmtEJB'
        '&method=selectListOfrNotAncmt&methodnm=selectListOfrNotAncmtHomepage'
        '&not_ancmt_se_code=01%2C02%2C03%2C04%2C05&ofr_pageSize=50&pageIndex=2&subCheck=Y'
    )
    notice, = batch.rows
    detail = urlsplit(notice.url)
    assert detail.scheme == 'https' and detail.netloc == listing.netloc
    assert detail.path == '/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do'
    assert parse_qs(detail.query) == {
        'context': ['NTIS'], 'jndinm': ['OfrNotAncmtEJB'], 'method': ['selectOfrNotAncmt'],
        'methodnm': ['selectOfrNotAncmtRegst'], 'not_ancmt_mgt_no': ['150419'],
        'homepage_pbs_yn': ['Y'], 'subCheck': ['Y'], 'not_ancmt_se_code': ['01,02,03,04,05'],
    }
    assert notice.uid == '150419' and notice.title == '백암면 기초생활거점 조성사업'
    assert notice.extra['notice_number'] == '용인시 고시 제2026-701호'
    assert notice.agency == '농업정책과' and notice.posted == datetime(2026, 12, 14)
    assert notice.deadline is None


def test_server_ignoring_page_index_fails(monkeypatch):
    with pytest.raises(ValueError):
        read_page(monkeypatch, 'jejusi_eminwon', '<input name="pageIndex" value="1">', page=2)


@pytest.mark.parametrize('key,cell', [
    ('jincheon_eminwon', """<td><a href="javaScript:searchDetail('46946')">도로 정비...</a></td>"""),
    ('mapo_eminwon', """<td onclick="javaScript:searchDetail('46946')"><p>도로 정비...</p></td>"""),
], ids=['title-anchor', 'cell-onclick'])
def test_legacy_tables_preserve_abbreviated_titles_and_flag_malformed_rows(monkeypatch, key, cell):
    valid = f'<tr><td>42</td><td>제2026-1호</td>{cell}<td>건설과</td><td>2026-12-13</td></tr>'
    header = '<tr><td>번호</td><td>고시공고번호</td><td>제목</td><td>담당부서</td><td>등록일</td></tr>'
    batch, _ = read_page(monkeypatch, key, header + valid + valid.replace('46946', 'x')
                         + valid.replace('2026-12-13', '미상'))
    assert batch.skipped == 2 and batch.last
    notice, = batch.rows
    assert notice.uid == '46946' and notice.title == '도로 정비...'
    assert notice.extra['title_truncated'] is True


def test_busans_seogu_omits_the_notice_number_column(monkeypatch):
    rows = """<tr><td onclick="javaScript:searchDetail('37390')">1296</td>
        <!-- <td>구 공고 제2026-1423호</td> -->
        <td class="l"><a href="#" onclick="searchDetail('37390');return false;">이행강제금 공고</a></td>
        <td>건축과</td><td>2026-12-14</td><td>0</td></tr>"""
    batch, _ = read_page(monkeypatch, 'bsseogu_eminwon', rows)
    notice, = batch.rows
    assert (notice.title, notice.agency, notice.posted) == ('이행강제금 공고', '건축과', datetime(2026, 12, 14))
    assert not notice.extra


def test_same_management_number_in_two_towns_is_not_a_duplicate(monkeypatch):
    rows = ''.join(f"""<tr><td>{i}</td><td>공고 제{i}호</td>
        <td><a href="#" onclick="searchDetail('{i}')">사업자 선정 공고</a></td>
        <td>건설과</td><td>2026-12-13</td></tr>""" for i in range(1, 51))
    ids = set()
    for key in ('gijang_eminwon', 'wanju_eminwon'):
        batch, _ = read_page(monkeypatch, key, rows)
        assert not batch.last and not batch.skipped
        worker = NoticeCrawler(key, FEEDS[key])
        ids.update(worker._row(item)['tender_number'] for item in batch.rows)
    assert len(ids) == 100


@pytest.mark.parametrize('key,selector,link,dept,page_key,uid', [
    ('gumi_eminwon', 'bod_list gosi',
     'href="#" data-action="/portal/saeol/gosi/view.do?notAncmtMgtNo=75316&mid=0401040000"',
     '<td>첨부</td><td class="list_dept">사업과</td>', 'page', '75316'),
    ('andong_eminwon', 'bod_list gosi',
     'href="/portal/saeol/gosi/view.do?notAncmtMgtNo=65999&isLinkage=Y&mId=0401020100"',
     '<td class="list_dept">사업과</td>', 'page', '65999'),
    ('gyeyang_eminwon', 'board_list',
     'href="/open_content/main/eminwon/announce/eminwonDetail.do?seq=55533&amp;pgno=2"',
     '<td>사업과</td>', 'pgno', '55533'),
    ('changwon_eminwon', 't3 w100',
     'href="?amode=view&amp;not_ancmt_mgt_no=214957&amp;cpage=2&amp;section=gosi"',
     '<td>사업과<br/>(<a href="tel:123">123</a>)</td>', 'cpage', '214957'),
], ids=['gumi', 'andong', 'gyeyang', 'changwon'])
def test_town_portal_detail_and_department(monkeypatch, key, selector, link, dept, page_key, uid):
    body = f"""<table class="{selector}"><tbody><tr><td>20</td><td>시청 공고<br/>제2026-10호</td>
        <td><a {link}>사업 선정 공고<img alt="새글"></a></td>{dept}
        <td class="list_date">2026-12-14</td><td>2</td></tr></tbody></table>"""
    batch, listing = read_page(monkeypatch, key, body, page=2)
    assert parse_qs(listing.query)[page_key] == ['2']
    item, = batch.rows
    assert item.uid == uid and item.agency == '사업과'
    assert item.title == '사업 선정 공고' and item.posted == datetime(2026, 12, 14)
    assert item.extra['notice_number'] == '시청 공고 제2026-10호'
    assert urlsplit(item.url).netloc == listing.netloc and uid in urlsplit(item.url).query
    assert page_key not in parse_qs(urlsplit(item.url).query)


def test_changwon_counts_unlinked_titles_across_pages_and_resets(monkeypatch):
    page13 = (FIXTURES / 'changwon_p13.html').read_text(encoding='utf-8')
    page21 = (FIXTURES / 'changwon_p21.html').read_text(encoding='utf-8')
    key = 'changwon_eminwon'
    worker = NoticeCrawler(key, FEEDS[key])
    batch, _ = read_page(monkeypatch, key, page13, page=13, worker=worker)
    assert [row.uid for row in batch.rows] == ['215316'] and not batch.skipped
    assert worker.unlinked == 3
    batch, _ = read_page(monkeypatch, key, page21, page=21, worker=worker)
    assert [row.uid for row in batch.rows] == ['215203'] and not batch.skipped
    assert worker.unlinked == worker.unlinked_expired == 4
    batch, _ = read_page(monkeypatch, key, page21.replace('20261218', '20991218'), worker=worker)
    assert worker.unlinked == 1 and not batch.skipped


def test_changwon_all_unlinked_is_a_parse_failure(monkeypatch):
    html = (FIXTURES / 'changwon_p13.html').read_text(encoding='utf-8')
    html = html.replace('<a href=', '<span data-href=').replace('</a>', '</span>')
    batch, _ = read_page(monkeypatch, 'changwon_eminwon', html)
    assert not batch.rows and batch.skipped == 4
