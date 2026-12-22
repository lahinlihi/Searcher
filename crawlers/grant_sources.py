"""기업지원·창업·연구개발·보조금 및 지역 진흥기관의 공개 공고."""
from datetime import date, datetime
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from .notice_feed import Feed, Notice, Page


def _html(crawler, **params):
    return BeautifulSoup(crawler.fetch(params=params).content.decode('utf-8'), 'html.parser')


def _text(node):
    return ' '.join(node.get_text(' ', strip=True).split())


def _query(url, key):
    return parse_qs(urlsplit(url).query)[key][0]


def _date(text):
    return datetime.strptime(text, '%Y-%m-%d')


def _application_status(value):
    """원문 접수 상태를 공고 구분(취소·변경 등)이나 마감일과 별도로 보존한다."""
    if not value:
        return None
    label = value.strip() if isinstance(value, str) else _text(value)
    if not label or label == '공지' or re.fullmatch(r'D[-+]\d+', label):
        return None
    return {'application_status': label}


def _notice(uid, title, url, posted, agency='', end='', extra=None):
    # 상시·예산 소진·사업별 상이인 경우 시한을 추정하지 않는다.
    end = end.split('~')[-1].strip()
    deadline = None
    if re.fullmatch(r'\d{4}-\d\d-\d\d', end):
        deadline = _date(end).replace(hour=23, minute=59, second=59)
        extra = {**(extra or {}), 'deadline_date_only': True}
    elif re.fullmatch(r'\d{4}-\d\d-\d\d \d{1,2}:\d\d', end):
        deadline = datetime.strptime(end, '%Y-%m-%d %H:%M')
    elif re.fullmatch(r'\d{4}-\d\d-\d\d \d{1,2}시', end):
        deadline = datetime.strptime(end, '%Y-%m-%d %H시')
    return Notice(uid, title, url, posted, agency, deadline, extra)


def _page(records, parse, last):
    rows, skipped = [], 0
    for record in records:
        try:
            rows.append(parse(record))
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            skipped += 1
    return Page(rows, last=last, skipped=skipped)


def _bizinfo(crawler, page):
    soup = _html(crawler, cpage=page, rows=15)

    def parse(row):
        cells = row.find_all('td', recursive=False)
        link = cells[2].find('a')
        uid = _query(link['href'], 'pblancId')
        if not re.fullmatch(r'PBLN_\d+', uid):
            raise ValueError('기업마당 공고번호 오류')
        # 중소벤처24가 제공하는 원문과 동일하게 검색·페이지 매개변수를 제외한다.
        url = urljoin(crawler.base_url, f'selectSIIA200Detail.do?pblancId={uid}')
        owner, agency = _text(cells[4]), _text(cells[5])
        if agency in ('', '-', '직접수행', '기초자치단체', '기타'):
            agency = owner
        return _notice(uid, _text(link), url, _date(_text(cells[6])), agency, _text(cells[3]),
                       {'pblancId': uid, '소관부처': owner, '지원분야': _text(cells[1])})

    return _page(soup.select('tbody tr'), parse,
                 not soup.select_one(f'.page_wrap a[href*="cpage={page + 1}"]'))


def _kstartup(crawler, page):
    soup = _html(crawler, page=page, ordFld='regist')

    def parse(card):
        link = card.select_one('.middle a')
        uid = re.search(r'go_view\((\d+)\)', link['href'])[1]
        url = f'{crawler.base_url}?schM=view&pbancSn={uid}'
        labels = [_text(node) for node in card.select('.bottom .list')]
        dates = {label: value for label, value in
                 (field.split() for field in labels if re.fullmatch(r'(등록|마감)일자 \d{4}-\d\d-\d\d', field))}
        agency = labels[1] if len(labels) > 1 and '일자 ' not in labels[1] else ''
        return _notice(uid, _text(link.select_one('.tit')), url, _date(dates['등록일자']),
                       agency, dates.get('마감일자', ''))

    return _page(soup.select('#bizPbancList > ul > li'), parse,
                 not soup.select_one(f'.paginate a[onclick*="fn_egov_link_page({page + 1})"]'))


def _iris(crawler, page):
    # 과제별 신청 목록은 접수기간만 노출한다. 공고 단위 목록에서 공고일자를 읽는다.
    soup = _html(crawler, ancmPrg='ancmIng', pageIndex=page)
    pages = _text(soup.select_one('.current_page')).split('/')[-1]

    def parse(item):
        link = item.select_one('.title a')
        uid = re.search(r"f_bsnsAncmBtinSituListForm_view\('(\d+)'", link['onclick'])[1]
        url = urljoin(crawler.base_url, f'retrieveBsnsAncmView.do?ancmId={uid}&ancmPrg=ancmIng')
        agency = _text(item.select_one('.inst_title')).split('>')[-1].strip()
        posted = _date(_text(item.select_one('.ancmDe')).split()[-1])
        return Notice(uid, _text(link), url, posted, agency, extra=_application_status(item.select_one('.d_day')))

    return _page(soup.select('.biz_announce .dbody > li'), parse, page >= int(pages))


def _bojo(crawler, page):
    # 공모사업찾기의 'e나라도움', 올해 사업, 최신 공고순 조건. 보탬e와 기관자체는 별도이다.
    response = crawler.fetch(urljoin(crawler.base_url, 'retrieveTaskReqstList.do'), params={
        'curPage': page, 'perPage': 50, 'searchBsnsYear': date.today().year,
        'searchPblancSeCode': 'A', 'sortOdr1': 1,
    })
    data = response.json()['ntbdList']
    if not isinstance(data, list) or (data and int(data[0]['pageNo']) != page):
        raise ValueError('보조금통합포털 페이지 오류')

    def parse(item):
        if item['pblancSeCode'] != 'A':
            raise ValueError('접수처 불일치')
        uid = item['nttId']
        query = urlencode({'pid': 'POPUP', 'popShareUrl': '/ia/getIA005100Popup.do?',
                           'nttId': uid, 'title': '공모정보'})
        posted = datetime.strptime(item['pblancBeginDt'], '%Y%m%d')
        end = item.get('rceptEndDt')
        deadline = datetime.strptime(end, '%Y%m%d').strftime('%Y-%m-%d') if end else ''
        if deadline and item.get('rceptEndTm'):
            deadline += ' ' + item['rceptEndTm']
        return _notice(uid, item['sjCn'], urljoin(crawler.base_url, '/bojo.do?' + query),
                       posted, item.get('pssrpInsttNm') or item.get('totalNm'), deadline,
                       _application_status(item.get('pssrpSttusNm')))

    return _page(data, parse, not data or page * 50 >= int(data[0]['totCnt']))


def _ktpa(crawler, page):
    soup = _html(crawler, pageNo=page)
    last_link = soup.select('.pagination a[onclick]')[-1]
    last = int(re.search(r"pageSubmit\('(\d+)'\)", last_link['onclick'])[1])

    def parse(row):
        cells = row.find_all('td', recursive=False)
        link = row.select_one('.view a')
        if 'linkBoard' in crawler.base_url:
            # 전국 19개 TP 통합 목록은 게시판 자체 번호와 기관별 원문 주소를 따로 제공한다.
            uid = re.search(r"updateRdcnt\('(\d+)'\)", link['onclick'])[1]
            url = re.sub(r'^http://www\.gntp\.or\.kr/biz/applyInfo/(\d+)$',
                         r'https://www.gntp.or.kr/biz/applyInfoN/\1', link['href'].strip())
            agency = _text(cells[1]) + '테크노파크'
            return Notice(uid, _text(link), url, _date(_text(cells[3])), agency)
        uid = re.search(r"goDetail\('(\d+)'", link['href'])[1]
        url = crawler.base_url.replace('list.do', f'{uid}/detail.do')
        return _notice(uid, _text(link), url, _date(_text(cells[5])), _text(cells[4]), _text(cells[2]),
                       _application_status(cells[3].select_one('.state')))

    return _page(soup.select('tbody tr'), parse, page >= last)


def _pohang(crawler, page):
    soup = _html(crawler, viewPage=page)

    def parse(row):
        link = row.select_one('td.subject a')
        uid = re.search(r'viewBoard\((\d+)\)', link['onclick'])[1]
        url = crawler.base_url.replace('index.do', 'view.do') + '&board_idx=' + uid
        posted = datetime.strptime(_text(row.select_one('td.date')), '%Y.%m.%d')
        return _notice(uid, _text(link.find('span')), url, posted, '포항테크노파크',
                       _text(row.select('td')[4]), _application_status(row.select_one('.tag-d')))

    return _page(soup.select('tbody tr'), parse,
                 not soup.select_one(f'#board_paging a[keyvalue="{page + 1}"]'))


def _chungnam(crawler, page):
    soup = _html(crawler, pn=page)

    def parse(row):
        # 사이트에 닫히지 않은 tr이 있어 하위 tr의 날짜나 제목이 섞이지 않도록 한다.
        cells = row.find_all('td', recursive=False)
        link = cells[-6].find('a')
        url = urljoin(crawler.base_url, link['href'])
        if urlsplit(url).hostname == 'www.smart-factory.kr':
            uid = _query(url, 'pbancId') + '-' + _query(url, 'pbancSn')
        else:
            uid = _query(url, 'seq')
        return _notice(uid, _text(link), url, _date(_text(cells[-2])), '충남테크노파크',
                       _text(cells[-5].select_one('.cod1')),
                       _application_status(cells[-5].select_one('.list-ing, .list-end')))

    return _page(soup.select('tbody tr'), parse,
                 not soup.select_one(f'.pagination a[href*="pn={page + 1}"]'))


def _gangwon(crawler, page):
    soup = _html(crawler, cpage=page)

    def parse(row):
        link = row.select_one('td.tit a[href*="subcmd=view"]')
        uid = _query(link['href'], 'id')
        if not re.fullmatch(r'[0-9]+', uid):
            raise ValueError('강원 사업공고 번호 오류')
        url = f'{crawler.base_url}&cmd=apply&subcmd=view&id={uid}'
        # 등록일은 공개하지 않는다. 접수기간의 두 날짜만 읽고 잔여일 문구는 제외한다.
        start, end = (_text(day) for day in row.select('td.period .dt'))
        return _notice(uid, _text(link), url, _date(start), _text(row.select_one('td.dept')),
                       end, {'posted_from': 'application_start'})

    pages = soup.select('.nav_normal a[href*="cpage="]')
    last = not any(int(_query(link['href'], 'cpage')) > page for link in pages)
    return _page(soup.select('table.ox_tbl_list tbody tr'), parse, last)


def _gyeongbuk(crawler, page):
    soup = _html(crawler, board_page=page)

    def parse(row):
        link = row.select_one('a[href*="vid="]')
        uid = _query(link['href'], 'vid')
        return Notice(uid, _text(link), crawler.base_url + '&vid=' + uid,
                      _date(_text(row.find_all('td')[5])))

    return _page(soup.select('tbody tr[id^="mb_notice01_tr_"]'), parse,
                 not soup.select_one(f'a[href*="board_page={page + 1}"]'))


def _goyang(crawler, page):
    soup = _html(crawler, page=page)

    def parse(row):
        link = row.select_one('td.subject a')
        uid = _query(link['href'], 'no')
        title = _text(link).removeprefix('[일반]').lstrip()
        return Notice(uid, title, crawler.base_url + '?admin_mode=read&no=' + uid,
                      _date(_text(row.find_all('td')[2])))

    return _page(soup.select('tbody tr'), parse,
                 not soup.select_one(f'.paging a[href*="page={page + 1}"]'))


def _industry(crawler, page):
    """성남·부천의 입찰 게시판과 성남 사업공고 목록."""
    soup = _html(crawler, page=page)
    end = soup.select_one('a.sp_finish, a.sp_last')
    last = int(re.search(r'fn_egov_link_page\((\d+)', end['onclick'])[1]) if end else 1

    def parse(row):
        link = row.select_one('td.subject a, td.board_tit a')
        posted = _date(_text(row.select_one('td.data, td.board_write_date')))
        if 'snp=' in link.get('href', ''):
            uid = _query(link['href'], 'snp')
            url = crawler.base_url + '?schM=view&snp=' + uid
            return _notice(uid, _text(link), url, posted, '성남산업진흥원', _text(row.select_one('td.term')),
                           _application_status(row.select_one('td.state')))
        uid, board = re.search(r"fn_goView\('(\d+)'(?:,\s*'(\w+)')?\)", link['onclick']).groups()
        url = crawler.base_url + '?schM=view&id=' + uid
        if board:
            url += '&notice=' + board
            uid = f'{board}-{uid}'
        return Notice(uid, _text(link), url, posted, crawler.site_name.split()[0])

    return _page(soup.select('tbody tr:has(td.subject, td.board_tit)'), parse, page >= last)


def _yongin(crawler, page):
    soup = _html(crawler, pageid=page, mod='list')

    def parse(row):
        link = row.select_one('.kboard-list-title a')
        uid = _query(link['href'], 'uid')
        # 새글·댓글 수 뱃지는 span으로 별도 표시된다.
        title = ''.join(link.select_one('.kboard-default-cut-strings').find_all(string=True, recursive=False))
        posted = datetime.strptime(_text(row.select_one('.kboard-list-date')), '%Y.%m.%d')
        return Notice(uid, title.strip(), crawler.base_url + '?mod=document&uid=' + uid,
                      posted, '용인시산업진흥원')

    return _page(soup.select('tbody tr'), parse,
                 not soup.select_one(f'.kboard-pagination a[href*="pageid={page + 1}"]'))


def _daejeon(crawler, page):
    soup = _html(crawler, pageNum=page, schGubun='02')

    def parse(card):
        link = card.select_one('.lnk_pbnc_view')
        uid = link['data-id']
        url = crawler.base_url.replace('?', '/view?') + '&tsk_pbnc_id=' + uid
        labels = {_text(li.strong): _text(li.span) for li in card.select('.info li')}
        posted = _date(labels['공고기간'].split('~')[0].strip())
        return _notice(uid, _text(link), url, posted, '대전일자리경제진흥원', labels['접수기간'],
                       _application_status(card.select_one('.label_box span.label:not(.dday_box)')))

    return _page(soup.select('.board_list .b-cont'), parse,
                 not soup.select_one(f'a[href*="pageNum={page + 1}"]'))


def _gyeongnam(crawler, page):
    soup = _html(crawler, currentPage=page)

    def parse(row):
        link = row.select_one('td.cell_title a.lk_title')
        uid = re.search(r"BIZ\.view\('(\d+)'\)", link['href'])[1]
        url = crawler.base_url.replace('NR_list.do', 'NR_view.do') + '&bizAnnoSeq=' + uid
        return Notice(uid, _text(link), url, _date(_text(row.select_one('.cell_date'))),
                      extra=_application_status(row.select_one('.cell_ing')))

    return _page(soup.select('tbody tr'), parse,
                 not soup.select_one(f'a[href*="BIZ.move({page + 1})"]'))


FEEDS = {
    'bizinfo': Feed('기업마당', 'https://www.bizinfo.go.kr/sii/siia/selectSIIA200View.do', _bizinfo, 24),
    'kstartup': Feed('K-Startup', 'https://www.k-startup.go.kr/web/contents/bizpbanc-ongoing.do', _kstartup,
                     follow_active=True),
    'iris': Feed('IRIS', 'https://www.iris.go.kr/contents/retrieveBsnsAncmBtinSituListView.do',
                 _iris, ordered=False),
    'bojo': Feed('e나라도움', 'https://www.bojo.go.kr/da/getDA001200View.do', _bojo),
    'ktpa': Feed('전국 테크노파크 사업공고',
                 'https://www.technopark.or.kr/www/linkBoard/list.do?mid=1012&type=P', _ktpa),
    'ktpa_bid': Feed('한국테크노파크진흥회 입찰공고',
                     'https://www.technopark.or.kr/www/bbsPost/73/list.do?mid=1009', _ktpa),
    'ktpa_project': Feed('한국테크노파크진흥회 사업공고',
                         'https://www.technopark.or.kr/www/bbsPost/72/list.do?mid=1008', _ktpa),
    'ptp': Feed('포항테크노파크',
                'https://www.ptp.or.kr/main/board/index.do?menu_idx=116&manage_idx=15', _pohang),
    'ctp': Feed('충남테크노파크 사업공고', 'https://www.ctp.or.kr/business/data.do', _chungnam),
    'ctp_bid': Feed('충남테크노파크 입찰공고', 'https://www.ctp.or.kr/community/bid.do', _chungnam),
    'gwep': Feed('강원특별자치도경제진흥원', 'https://pms.gwep.or.kr/index.php?mp=1_1', _gangwon),
    'gepa': Feed('경상북도경제진흥원', 'https://www.gepa.kr/?page_id=51', _gyeongbuk),
    'gipa': Feed('고양산업진흥원', 'https://www.gipa.or.kr/community/01_1.php', _goyang),
    'giba': Feed('경남투자경제진흥원', 'https://www.giba.or.kr/fe/bizinfo/bizannounce/NR_list.do?bbsCd=11',
                 _gyeongnam),
    'djbea': Feed('대전일자리경제진흥원', 'https://www.djbea.or.kr/mps/bizTskPbnc?menuKey=TOfnnvp207',
                  _daejeon, ordered=False),
    'snip': Feed('성남산업진흥원 사업공고', 'https://www.snip.or.kr/SNIP/contents/Business1.do', _industry),
    'snip_bid': Feed('성남산업진흥원 입찰공고', 'https://www.snip.or.kr/SNIP/contents/notice12.do', _industry),
    'bizbc_bid': Feed('부천산업진흥원 입찰공고', 'https://www.bizbc.or.kr/kor/contents/BC0302000000.do', _industry),
    'ypa': Feed('용인시산업진흥원 사업공지', 'https://ypa.or.kr/information/businessnotice/', _yongin),
    'ypa_bid': Feed('용인시산업진흥원 입찰공고', 'https://ypa.or.kr/information/bidnotice/', _yongin),
}
