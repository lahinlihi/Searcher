"""시·도 공개 목록의 발췌 구조. HTTP 전송만 대체한다."""
from datetime import datetime
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from crawlers.notice_feed import NoticeCrawler
from crawlers.province_sources import FEEDS


FIXTURES = Path(__file__).parent / 'fixtures' / 'collectors_20261222'


def read_page(monkeypatch, key, body, page=2):
    feed = FEEDS[key]
    worker = NoticeCrawler(key, feed)
    sent = []

    def respond(request, **kwargs):
        sent.append(request)
        response = requests.Response()
        response.status_code = 200
        text = body if isinstance(body, str) else json.dumps(body)
        response._content = text.encode('utf-8')
        return response

    monkeypatch.setattr(worker.session, 'send', respond)
    batch = feed.fetch(worker, page)
    request, = sent
    return batch, request


@pytest.mark.parametrize('board,table,row,detail,page_param', [
    ('incheon_notice', '<div class="board-data-list"><table>',
     '<td>2026-26</td><td><a href="/IC010307/view?sno=61&gosigbn=A&curPage=2">'
     '<span class="subject">사업 모집</span></a></td><td>파일있음</td>'
     '<td>일자리과</td><td>2026-12-14</td><td>3</td>',
     'https://www.incheon.go.kr/IC010307/view?sno=61&gosigbn=A', 'curPage'),
    ('chungbuk_notice', '<table class="p-table simple">',
     '<td>공고</td><td>2026-26</td><td><a href="./selectGosiPblancView.do?key=422&no=61&pageUnit=10">'
     '사업 모집</a></td><td>일자리과</td><td><time>2026-12-14</time></td>',
     'https://www.chungbuk.go.kr/www/selectGosiPblancView.do?key=422&no=61', 'pageIndex'),
    ('chungnam_notice', '<div class="txt-board"><table>',
     '<td>공고</td><td>2026-26</td><td><a href="/cnportal/province/province/view.do?nttId=61&menuNo=500487">'
     '사업 모집</a></td><td><a href="https://minwon.chungnam.go.kr/">원문</a></td>'
     '<td>일자리과</td><td>2026-12-14</td><td>4</td>',
     'https://www.chungnam.go.kr/cnportal/province/province/view.do?nttId=61&menuNo=500487', 'pageIndex'),
    ('jeonbuk_notice', '<table class="bbs_table">',
     '<td>5</td><td>공고</td><td>2026-26</td><td><a href="/board/view.jeonbuk?boardId=BBS_0000129'
     '&menuCd=DOM_000000102002003001&startPage=2&dataSid=61">사업 모집</a></td>'
     '<td>일자리과</td><td>2026-12-14</td><td>3</td>',
     'https://www.jeonbuk.go.kr/board/view.jeonbuk?boardId=BBS_0000129&menuCd=DOM_000000102002003001&dataSid=61',
     'startPage'),
], ids=['incheon', 'chungbuk', 'chungnam', 'jeonbuk'])
def test_linked_table_uses_stable_detail_and_skips_bad_date(monkeypatch, board, table, row, detail, page_param):
    bad = row.replace('2026-12-14', '2026-13-22')
    html = f'{table}<tbody><tr>{row}</tr><tr>{bad}</tr></tbody></table>'
    batch, request = read_page(monkeypatch, board, html)
    assert parse_qs(urlsplit(request.url).query)[page_param] == ['2']
    assert batch.skipped == 1
    item, = batch.rows
    assert (item.url, item.title) == (detail, '사업 모집')
    assert item.agency == '일자리과' and item.posted == datetime(2026, 12, 14)
    assert item.extra['notice_number'] == '2026-26'


@pytest.mark.parametrize('key,kind,menu', [
    ('daejeon_notice', 'A', '1908'), ('daejeon_gosi', 'N', '1907'),
])
def test_daejeon_requires_type_for_detail(monkeypatch, key, kind, menu):
    html = f"""<table class="board_table_list"><tbody><tr>
        <td>2026-304</td><td><a href="/drh/drhGosiView.do?gosigbn={kind}&sno=57857&menuSeq={menu}&pageIndex=2">
        시설사업 인가</a></td><td>산림공원정책과</td><td>2026.12.14</td></tr></tbody></table>"""
    batch, request = read_page(monkeypatch, key, html)
    assert parse_qs(urlsplit(request.url).query) == {'gosigbn': [kind], 'menuSeq': [menu], 'pageIndex': ['2']}
    item, = batch.rows
    assert item.posted == datetime(2026, 12, 14)
    assert item.url == f'https://www.daejeon.go.kr/drh/drhGosiView.do?gosigbn={kind}&sno=57857&menuSeq={menu}'


@pytest.mark.parametrize('key,section', [
    ('sejong_notice', '030301/C1_1'), ('sejong_gosi', '030302/C1_2'), ('sejong_bid', '0302/C2'),
])
def test_sejong_posting_period_is_not_application_deadline(monkeypatch, key, section):
    path = f'/prog/publicNotice/kor/sub02_{section}'
    html = f"""<table class="table table-bordered text-center"><tbody><tr>
        <td>73079</td><td>세종특별자치시 공고 제2026-2491호</td><td>
        <a href="{path}/view.do?not_ancmt_mgt_no=73079&pageIndex=1">공원 유지관리 용역</a></td>
        <td>회계과</td><td>2026-12-14 ~ 2026-12-22</td></tr></tbody></table>"""
    batch, request = read_page(monkeypatch, key, html)
    assert request.url == f'https://www.sejong.go.kr{path}/list.do?pageIndex=2'
    item, = batch.rows
    assert item.url == f'https://www.sejong.go.kr{path}/view.do?not_ancmt_mgt_no=73079'
    assert item.posted == datetime(2026, 12, 14) and item.deadline is None
    assert item.extra['notice_end_date'] == '2026-12-22'


@pytest.mark.parametrize('key,uid', [('sejong_gosi', '73190'), ('sejong_notice', '73225')])
def test_sejong_omits_only_the_undated_notice(monkeypatch, key, uid):
    html = (FIXTURES / f'{key}_1.html').read_text(encoding='utf-8')
    batch, _ = read_page(monkeypatch, key, html)
    assert [item.uid for item in batch.rows] == [uid]
    assert batch.skipped == 0 and batch.undated == 1


def test_sejong_all_undated_is_a_parse_failure(monkeypatch):
    html = (FIXTURES / 'sejong_gosi_1.html').read_text(encoding='utf-8')
    batch, _ = read_page(monkeypatch, 'sejong_gosi', html.replace('2026-12-18 ~ 2027-01-02', ''))
    assert not batch.rows and batch.skipped == 2 and batch.undated == 0


@pytest.mark.parametrize('original,invalid', [
    ('<td></td>', '<td>미상</td>'),
    ('not_ancmt_mgt_no=73057', 'not_ancmt_mgt_no=bad'),
    ('주택건설(대지조성)사업자 행정처분 고시', ''),
    ('/view.do?not_ancmt_mgt_no=73057', '/view.do?other=73057'),
])
def test_sejong_bad_date_or_identity_still_skipped(monkeypatch, original, invalid):
    html = (FIXTURES / 'sejong_gosi_1.html').read_text(encoding='utf-8')
    batch, _ = read_page(monkeypatch, 'sejong_gosi', html.replace(original, invalid))
    assert len(batch.rows) == 1 and batch.skipped == 1 and batch.undated == 0


def test_gangwon_uses_article_sequence_instead_of_display_order(monkeypatch):
    html = """<table class="skinTb skinTb-data-resList"><tbody><tr><td>6697</td>
        <td><a href="#nolink" onclick="goPage(273715); return false;">
        마을기업 모집 <img alt="새 게시물"/></a></td>
        <td>소상공인과</td><td>2026-12-14</td><td>20</td></tr></tbody></table>"""
    batch, request = read_page(monkeypatch, 'gangwon_notice', html)
    assert request.url.endswith('?pageIndex=2')
    item, = batch.rows
    assert item.uid == '273715' and item.title == '마을기업 모집'
    assert item.url == 'https://state.gwd.go.kr/portal/bulletin/notification?articleSeq=273715'


def test_merged_jeonnam_gwangju_current_iframe(monkeypatch):
    html = """<table class="toolBoardList"><tbody><tr onclick="viewData('48887','A')">
        <td>2026-3550</td><td>민간위탁 선정 공고</td><td>민주정신계승과</td>
        <td>2026-12-14</td><td>23</td></tr></tbody></table>"""
    batch, request = read_page(monkeypatch, 'jngj_notice', html)
    params = parse_qs(urlsplit(request.url).query)
    assert params['currPageNo'] == ['2'] and params['conIfmStdt'] == ['20260701']
    item, = batch.rows
    assert item.title == '민간위탁 선정 공고'
    assert item.url == ('https://sido.jeonnam.go.kr/citynet/jsp/sap/SAPGosiBizProcess.do'
                        '?command=searchDetail&flag=gosiGL&svp=Y&sido=&sno=48887&gosiGbn=A')


def test_gyeonggi_uses_ajax_offset_and_full_title(monkeypatch):
    body = {'total': 21, 'items': [
        {'B_IDX': '281647233', 'SUBJECT': '공고 &amp; 안내', 'WRITE_DATE2': '2026-12-14', 'WRITER': '소방행정과'},
    ]}
    batch, request = read_page(monkeypatch, 'gg_notice', body)
    assert request.method == 'POST' and request.url == 'https://www.gg.go.kr/ajax/board/getList.do'
    data = parse_qs(request.body)
    assert data['offset'] == ['20'] and data['limit'] == ['20'] and data['bsIdx'] == ['469']
    assert batch.last and batch.rows[0].title == '공고 & 안내'
    assert batch.rows[0].url == 'https://www.gg.go.kr/bbs/boardView.do?bIdx=281647233&bsIdx=469&menuId=1547'


def test_jeju_uses_official_detail_fragment_and_rejects_wrong_page(monkeypatch):
    body = {'query': {'page': 2, 'pages': 3}, 'gosis': [
        {'no': '68746', 'gb': 'A', 'gosiNo': '2026-3823', 'title': '문학관 모집', 'date': '2026-12-14',
         'dept': '문화정책과'},
    ]}
    batch, request = read_page(monkeypatch, 'jeju_notice', body)
    assert request.url == 'https://www.jeju.go.kr/tool/sido/api.jsp?act=index&page=2'
    assert not batch.last
    assert batch.rows[0].url == 'https://www.jeju.go.kr/news/news/law/jeju2.htm#A_68746'
    with pytest.raises(ValueError):
        read_page(monkeypatch, 'jeju_notice', body, page=3)


@pytest.mark.parametrize('key', ['jeju_notice', 'incheon_notice', 'jngj_notice'])
def test_citynet_does_not_merge_same_number_across_notice_types(monkeypatch, key):
    # 제주 공고 2026-3823과 고시 2026-307 모두 원문 번호가 68746이다.
    if key == 'jeju_notice':
        body = {'query': {'page': 2, 'pages': 2}, 'gosis': [
            {'no': '68746', 'gb': kind, 'gosiNo': number, 'title': title, 'date': '2026-12-14'}
            for kind, number, title in [('A', '2026-3823', '채용공고'), ('N', '2026-307', '반입금지 변경 고시')]
        ]}
    elif key == 'jngj_notice':
        body = '<table class="toolBoardList"><tbody>' + ''.join(
            f"""<tr onclick="viewData('68746','{kind}')"><td>26</td><td>사업 {kind}</td>
            <td>정책과</td><td>2026-12-14</td><td>1</td></tr>""" for kind in ('A', 'N')
        ) + '</tbody></table>'
    else:
        body = '<div class="board-data-list"><table><tbody>' + ''.join(
            f"""<tr><td>26</td><td><a href="/IC010307/view?sno=68746&gosigbn={kind}">사업 {kind}</a></td>
            <td></td><td>정책과</td><td>2026-12-14</td><td>1</td></tr>""" for kind in ('A', 'N')
        ) + '</tbody></table></div>'
    batch, _ = read_page(monkeypatch, key, body)
    assert len({row.uid for row in batch.rows}) == 2
