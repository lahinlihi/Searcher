"""시·군·구 새올 전자민원 공개 고시공고."""
from datetime import date, datetime
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from .notice_feed import Feed, Notice, Page


_SIZE = 50
_ACTION = '/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do'
_CONTEXT = {'context': 'NTIS', 'jndinm': 'OfrNotAncmtEJB'}
# 공개 목록 양식의 숨은 필드다. 일부 시·군에서는 누락 시 상세가 404로 응답한다.
_PUBLIC = {'homepage_pbs_yn': 'Y', 'subCheck': 'Y', 'not_ancmt_se_code': '01,02,03,04,05'}
_DETAIL = re.compile(r"""searchDetail\(\s*['"]([0-9]+)['"]\s*\)""")


def _text(cell):
    return ' '.join(cell.get_text(' ', strip=True).split())


def _listing(page):
    params = {
        **_CONTEXT, **_PUBLIC, 'Key': 'B_Subject', 'method': 'selectListOfrNotAncmt',
        'methodnm': 'selectListOfrNotAncmtHomepage', 'ofr_pageSize': _SIZE, 'pageIndex': page,
    }
    return urlencode(sorted(params.items()))


def _parse(cells, endpoint, title_col):
    cell = cells[title_col]
    anchor = cell.find('a')
    action = cell.get('onclick') or (anchor and (anchor.get('onclick') or anchor.get('href')))
    match = _DETAIL.search(action or '')
    title = _text(cell)
    if not match or not title:
        raise ValueError('공고 관리번호 또는 제목 누락')
    uid = match[1]
    query = urlencode({
        **_CONTEXT, 'method': 'selectOfrNotAncmt', 'methodnm': 'selectOfrNotAncmtRegst',
        'not_ancmt_mgt_no': uid, **_PUBLIC,
    })
    extra = {}
    if title_col == 2:
        extra['notice_number'] = _text(cells[1])
    if title.endswith(('...', '…')):
        extra['title_truncated'] = True
    # 등록일 다음 열은 게재기간이므로 신청 마감으로 해석하지 않는다.
    posted = datetime.fromisoformat(_text(cells[title_col + 2]))
    return Notice(uid, title, f'{endpoint}?{query}', posted, _text(cells[title_col + 1]), extra=extra or None)


def _empty_hwasun(response):
    """화순의 비어 있는 응답 또는 빈 목록 양식만 통신 재시도 예산 안에서 재확인한다."""
    if response.history or response.url != FEEDS['hwasun_eminwon'].url:
        return False
    if not response.content.strip():
        return True
    if b'searchDetail(' in response.content:
        return False
    soup = BeautifulSoup(response.content, 'html.parser', from_encoding='utf-8')
    if soup.select_one('script, iframe, meta[http-equiv], [onload]'):
        return False
    form = soup.select_one('form[name=form1]')
    return bool(form and form.select_one('input[name=pageIndex][value="1"]')
                and form.select_one('input[name=ofr_pageSize]') and not form.select_one('td')
                and not soup.get_text(strip=True))


def _fetch(crawler, page):
    base = urlsplit(crawler.base_url)
    endpoint = base._replace(query='').geturl()
    options = {'timeout': (5, 25)} if base.hostname == 'eminwon.yongin.go.kr' else {}
    if page == 1 and base.hostname == 'eminwon.hwasun.go.kr':
        options['retry_empty'] = _empty_hwasun
    response = crawler.fetch(f'{endpoint}?{_listing(page)}', **options)
    soup = BeautifulSoup(response.content, 'html.parser', from_encoding='utf-8')
    current = soup.select_one('input[name=pageIndex]')
    if current and int(current['value']) != page:
        raise ValueError('새올 요청 페이지와 응답 페이지 불일치')
    # 부산 서구는 고시공고번호 열을 생략한다.
    title_col = 1 if base.hostname == 'eminwon.bsseogu.go.kr' else 2
    rows, skipped = [], 0
    for tr in soup.find_all('tr'):
        cells = tr.find_all('td', recursive=False)
        # 오래된 서식은 별도 thead/tbody 없이 검색창과 쪽 번호도 표로 표시한다.
        if len(cells) < 3 or not _text(cells[0]).replace(',', '').isdecimal():
            continue
        try:
            rows.append(_parse(cells, endpoint, title_col))
        except (ValueError, IndexError):
            skipped += 1
    if not rows and not skipped:
        return Page([], last=True, empty_reason=(
            f'응답 {len(response.content)}바이트, 쪽 번호 필드 {"있음" if current else "없음"}'))
    return Page(rows, last=len(rows) + skipped < _SIZE, skipped=skipped)


def _expired_period(cell):
    period = re.fullmatch(r'(\d{8})\s*~\s*(\d{8})', _text(cell))
    if not period:
        return False
    start, end = (datetime.strptime(value, '%Y%m%d').date() for value in period.groups())
    return start <= end < date.today()


def _portal(selector='table.gosi', page_key='page', uid_key='notAncmtMgtNo'):
    """새올 공고를 자치단체 누리집에서 직접 제공하는 경우."""
    def fetch(crawler, page):
        if page == 1:
            crawler.unlinked_expired = 0
        response = crawler.fetch(params={page_key: page})
        soup = BeautifulSoup(response.content, 'html.parser', from_encoding='utf-8')
        records = soup.select(f'{selector} tbody tr')
        notices, skipped = [], 0
        for row in records:
            try:
                cells = row.find_all('td')
                anchor = cells[2].find('a')
                # 창원은 게재 종료 뒤 일부 제목만 남기고 원문 링크와 관리번호를 지운다.
                if anchor is None and page_key == 'cpage' and _expired_period(cells[5]):
                    crawler.unlinked_expired = getattr(crawler, 'unlinked_expired', 0) + 1
                    continue
                url = urljoin(crawler.base_url, anchor.get('data-action') or anchor['href'])
                link = urlsplit(url)
                query = parse_qs(link.query)
                uid = query[uid_key][0]
                if (link.scheme != 'https' or link.netloc != urlsplit(crawler.base_url).netloc
                        or not uid.isdecimal() or not _text(anchor)):
                    raise ValueError('공식 공고 원문 오류')
                query.pop(page_key, None)
                url = link._replace(query=urlencode(query, doseq=True)).geturl()
                # 구미는 첨부 열이 추가된다. 창원은 담당부서 아래에 전화번호도 표시한다.
                department = row.select_one('td.list_dept') or cells[3]
                agency = _text(department).split(' (')[0]
                posted = datetime.fromisoformat(_text(row.select_one('td.list_date') or cells[4]))
                notices.append(Notice(uid, _text(anchor), url, posted, agency,
                                      extra={'notice_number': _text(cells[1])}))
            except (AttributeError, KeyError, IndexError, TypeError, ValueError):
                skipped += 1
        return Page(notices, last=len(records) < 10, skipped=skipped)

    return fetch


# 개별 상세 제목과 목록 2쪽을 대조한 공개 호스트만 등록한다.
FEEDS = {
    f'{host}_eminwon': Feed(name, f'https://eminwon.{host}.go.kr{_ACTION}?{_listing(1)}', _fetch)
    for host, name in (
        ('ydp', '서울 영등포구'), ('mapo', '서울 마포구'), ('jungnang', '서울 중랑구'), ('seocho', '서울 서초구'),
        ('bsseogu', '부산 서구'), ('gijang', '부산 기장군'), ('donggu', '대전 동구'),
        ('yongin', '용인시'), ('ihc', '화천군'), ('jeongseon', '정선군'), ('jincheon', '진천군'),
        ('brcn', '보령시'), ('imsil', '임실군'), ('wanju', '완주군'), ('hwasun', '화순군'), ('jejusi', '제주시'),
    )
}

FEEDS.update({
    'changwon_eminwon': Feed('창원시', 'https://www.changwon.go.kr/cwportal/10310/10438/10439.web',
                             _portal('table.t3', 'cpage', 'not_ancmt_mgt_no'), 24),
    'gyeyang_eminwon': Feed('인천 계양구',
                            'https://www.gyeyang.go.kr/open_content/main/eminwon/announce/eminwonList.do',
                            _portal('table.board_list', 'pgno', 'seq'), 12),
    'gumi_eminwon': Feed('구미시', 'https://www.gumi.go.kr/portal/saeol/gosi/list.do?mid=0401040000',
                         _portal(), 16),
    'andong_eminwon': Feed('안동시', 'https://www.andong.go.kr/portal/saeol/gosi/list.do?mId=0401020100',
                           _portal(), 16),
    'osan_eminwon': Feed('오산시', 'https://www.osan.go.kr/portal/saeol/gosi/list.do?mId=0302010000',
                         _portal(), 12),
    'gccity_eminwon': Feed('과천시', 'https://www.gccity.go.kr/portal/saeol/gosi/list.do?mId=0301040000',
                           _portal(), 12),
})
