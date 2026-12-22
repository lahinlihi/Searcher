"""시·도청 고시·공고 및 세종시 입찰 목록."""
from datetime import date, datetime
from html import unescape
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from .notice_feed import Feed, Notice, Page


def _page(rows, parse, last):
    notices = []
    undated = 0
    for row in rows:
        try:
            item = parse(row)
            if item is None:
                undated += 1
                continue
            if not re.fullmatch(r'(?:[A-Z]_)?[0-9]+', item.uid) or not item.title.strip():
                raise ValueError('공고 식별번호 또는 제목 누락')
            notices.append(item)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            continue
    if undated == len(rows):  # 날짜 열 전체가 비면 서식 변경일 수 있다.
        undated = 0
    return Page(notices, last=last, skipped=len(rows) - len(notices) - undated, undated=undated)


def _table(response, selector, parse, size=10):
    soup = BeautifulSoup(response.content, 'html.parser', from_encoding='utf-8')
    rows = soup.select(f'{selector} tbody tr')
    return _page(rows, parse, len(rows) < size)


def _text(node):
    return ' '.join(node.get_text(' ', strip=True).split())


def _linked_table(selector, *, title_col, date_col, uid_key, detail_keys, page_key='pageIndex'):
    """제목 바로 앞은 공고번호, 날짜 바로 앞은 부서인 시·도 표. 열 번호는 0부터 센다."""
    def fetch(crawler, page):
        def parse(row):
            cells = row.find_all('td')
            anchor = cells[title_col].find('a')
            link = urlsplit(urljoin(crawler.base_url, anchor['href']))
            if link.scheme != 'https' or link.netloc != urlsplit(crawler.base_url).netloc:
                raise ValueError('공식 원문 링크 아님')
            # 목록의 검색어, 날짜 필터, 페이지 번호는 상세 링크에서 제외한다.
            query = parse_qs(link.query)
            detail = {key: query[key][0] for key in detail_keys}
            url = link._replace(query=urlencode(detail), fragment='').geturl()
            extra = {'notice_number': _text(cells[title_col - 1])}
            title = _text(anchor)
            period = _text(cells[date_col])
            uid = detail[uid_key]
            # 세종은 원문에도 게재기간이 없는 공고가 있다. 번호·제목·원문은 여전히 필수다.
            if (uid_key == 'not_ancmt_mgt_no' and not period and title
                    and re.fullmatch(r'[0-9]+', uid) and link.path.endswith('/view.do')):
                return None
            posted, _, end = period.partition('~')
            if end.strip():
                # 세종은 게재기간을 표시한다. 입찰·신청 마감일은 별도로 확인해야 한다.
                extra['notice_end_date'] = end.strip()
            if 'gosigbn' in detail:
                uid = f"{detail['gosigbn']}_{uid}"
            return Notice(uid, title, url,
                          datetime.fromisoformat(posted.strip().replace('.', '-')),
                          _text(cells[date_col - 1]), extra=extra)

        return _table(crawler.fetch(params={page_key: page}), selector, parse)

    return fetch


def _gangwon(crawler, page):
    def parse(row):
        cells = row.find_all('td')
        anchor = cells[1].find('a')
        uid = re.search(r'goPage\((\d+)\)', anchor['onclick'])[1]
        return Notice(uid, _text(anchor), f'{crawler.base_url}?articleSeq={uid}',
                      datetime.fromisoformat(_text(cells[3])), _text(cells[2]))

    return _table(crawler.fetch(params={'pageIndex': page}), 'table.skinTb-data-resList', parse, size=15)


_CITYNET = 'https://sido.jeonnam.go.kr/citynet/jsp/sap/SAPGosiBizProcess.do'


def _jeonnam_gwangju(crawler, page):
    # 두 종전 사이트는 2026-06-30에 종료. 통합 누리집 jngj24의 공개 iframe을 읽는다.
    def parse(row):
        uid, kind = re.search(r"viewData\('(\d+)',\s*'([A-Z])'\)", row['onclick']).groups()
        cells = [_text(td) for td in row.find_all('td')]
        url = f'{_CITYNET}?command=searchDetail&flag=gosiGL&svp=Y&sido=&sno={uid}&gosiGbn={kind}'
        return Notice(f'{kind}_{uid}', cells[1], url, datetime.fromisoformat(cells[3]), cells[2],
                      extra={'notice_number': cells[0]})

    response = crawler.fetch(_CITYNET, params={
        'command': 'searchList', 'flag': 'gosiGL', 'svp': 'Y', 'conIfmStdt': '20260701',
        'conIfmEnddt': date.today().strftime('%Y%m%d'), 'currPageNo': page,
    })
    return _table(response, 'table.toolBoardList', parse)


def _gyeonggi(crawler, page):
    def parse(row):
        uid = str(row['B_IDX'])
        url = f'https://www.gg.go.kr/bbs/boardView.do?bIdx={uid}&bsIdx=469&menuId=1547'
        return Notice(uid, unescape(row['SUBJECT']), url, datetime.fromisoformat(row['WRITE_DATE2']),
                      row.get('WRITER') or '')

    size = 20
    data = crawler.fetch('https://www.gg.go.kr/ajax/board/getList.do', method='POST',
                         headers={'Referer': crawler.base_url, 'X-Requested-With': 'XMLHttpRequest'},
                         data={'bsIdx': 469, 'menuId': 1547, 'isManager': 'false', 'isCharge': 'false',
                               'offset': (page - 1) * size, 'limit': size}).json()
    return _page(data['items'], parse, page * size >= int(data['total']))


def _jeju(crawler, page):
    def parse(row):
        uid, kind = str(row['no']), row['gb']
        if kind not in ('A', 'N', 'P', 'E'):
            raise ValueError('고시 구분 오류')
        # 고시와 공고의 숫자가 겹친다. 공식 상세 창의 해시 전체를 식별자로 사용한다.
        return Notice(f'{kind}_{uid}', row['title'], f'{crawler.base_url}#{kind}_{uid}',
                      datetime.fromisoformat(row['date']), row.get('dept') or '',
                      extra={'notice_number': row['gosiNo']})

    data = crawler.fetch('https://www.jeju.go.kr/tool/sido/api.jsp', params={'act': 'index', 'page': page}).json()
    query = data['query']
    if data.get('error') or int(query['page']) != page or page > int(query['pages']):
        raise ValueError('제주 고시공고 페이지 불일치')
    return _page(data['gosis'], parse, page == int(query['pages']))


# 대전은 gosigbn이 없으면 고시·공고가 뒤섞이고 상세가 HTTP 200 오류 화면이 된다.
_DAEJEON = 'https://www.daejeon.go.kr/drh/drhGosiList.do'
_daejeon = _linked_table('table.board_table_list', title_col=1, date_col=3, uid_key='sno',
                         detail_keys=('gosigbn', 'sno', 'menuSeq'))
_SEJONG = 'https://www.sejong.go.kr/prog/publicNotice/kor/sub02_'
_sejong = _linked_table('table.table-bordered', title_col=2, date_col=4,
                        uid_key='not_ancmt_mgt_no', detail_keys=('not_ancmt_mgt_no',))

FEEDS = {
    'gg_notice': Feed('경기도', 'https://www.gg.go.kr/bbs/board.do?bsIdx=469&menuId=1547', _gyeonggi, 16),
    'incheon_notice': Feed('인천광역시', 'https://www.incheon.go.kr/IC010307/list',
                           _linked_table('.board-data-list table', title_col=1, date_col=4,
                                         uid_key='sno', detail_keys=('sno', 'gosigbn'), page_key='curPage'), 16),
    'daejeon_notice': Feed('대전광역시 공고', _DAEJEON + '?gosigbn=A&menuSeq=1908', _daejeon, 12),
    'daejeon_gosi': Feed('대전광역시 고시', _DAEJEON + '?gosigbn=N&menuSeq=1907', _daejeon, 12),
    'jngj_notice': Feed('전남광주통합특별시', 'https://www.jeonnam-gwangju.go.kr/contentsView.do?pageId=jngj24',
                        _jeonnam_gwangju, 20),
    'sejong_notice': Feed('세종특별자치시 일반공고', _SEJONG + '030301/C1_1/list.do', _sejong, 12),
    'sejong_gosi': Feed('세종특별자치시 고시', _SEJONG + '030302/C1_2/list.do', _sejong, 12),
    'sejong_bid': Feed('세종특별자치시 입찰공고', _SEJONG + '0302/C2/list.do', _sejong, 12),
    'gangwon_notice': Feed('강원특별자치도', 'https://state.gwd.go.kr/portal/bulletin/notification', _gangwon, 12),
    'chungbuk_notice': Feed('충청북도', 'https://www.chungbuk.go.kr/www/selectGosiPblancList.do?key=422',
                            _linked_table('table.p-table', title_col=2, date_col=4,
                                          uid_key='no', detail_keys=('key', 'no')), 12),
    'chungnam_notice': Feed('충청남도', 'https://www.chungnam.go.kr/cnportal/province/province/list.do?menuNo=500487',
                            _linked_table('.txt-board table', title_col=2, date_col=5,
                                          uid_key='nttId', detail_keys=('nttId', 'menuNo')), 16),
    'jeonbuk_notice': Feed('전북특별자치도',
                           'https://www.jeonbuk.go.kr/board/list.jeonbuk?boardId=BBS_0000129'
                           '&menuCd=DOM_000000102002003001&paging=ok',
                           _linked_table('table.bbs_table', title_col=3, date_col=5, uid_key='dataSid',
                                         detail_keys=('boardId', 'menuCd', 'dataSid'), page_key='startPage'), 12),
    'jeju_notice': Feed('제주특별자치도', 'https://www.jeju.go.kr/news/news/law/jeju2.htm', _jeju, 16),
}
