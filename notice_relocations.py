"""경북도와 경북TP 원문에서 공식 게시물 번호가 검증된 내용만 복원한다."""
from base64 import b64decode
from datetime import date, datetime
from html import escape, unescape
import re
from struct import unpack
import time
from urllib.parse import parse_qs, urlencode

from bs4 import BeautifulSoup

from notice_origin import as_html, read_public


_OLD = 'https://www.gb.go.kr/Main/page.do'
_BOARD = 'https://www.gb.go.kr/page/10109/67.do'
_TP_BOARD = 'BBSMSTR_000000000021'
_TP_URL = re.compile(r'https://www\.gbtp\.or\.kr/user/boardDetail\.do\?bbsId='
                     + _TP_BOARD + r'&nttNo=([1-9][0-9]*)&rnum=[1-9][0-9]*')
_POSTER = re.compile(rb'<img ([^<>]{0,2048})src="data:image/bmp;base64,(Qk[A-Za-z0-9+/]{70})')
_TP_CONFLICT = re.compile(r'취소|정정|변경|연장|수정공고|재공고|접수마감|신청마감')


def _oversized_bmp(poster):
    # 픽셀은 읽지 않는다. 두 실물에서 확인한 비압축 BMP의 54바이트 헤더만 대조한다.
    header = b64decode(poster[2], validate=True)
    signature, size, offset, dib, width, height, planes, bits, compression = unpack(
        '<2sI4xIIiiHHI', header[:34])
    if ((signature, offset, dib, planes, compression) != (b'BM', 54, 40, 1, 0)
            or bits not in (24, 32) or width <= 0 or height <= 0):
        return False
    stride = ((width * bits + 31) // 32) * 4
    if size != offset + stride * height:
        return False
    if b'data-file-size=' in poster[1] and re.findall(rb'data-file-size="(\d+)"', poster[1]) != [str(size).encode()]:
        return False
    return poster.start(2) + 4 * ((size + 2) // 3) > 6_000_000


def _tp_fields(prefix, soup, *, extension=False):
    # HTML 파서가 중간에 끊긴 표의 닫는 태그를 자동 생성할 수 있어 원문도 대조한다.
    raw = re.findall(r'<td id="dateTerm">([^<]*<span id="week"></span>[^<]*'
                     r'<span id="week2"></span>[^<]*)</td>\s*</tr>', prefix)
    if len(raw) != 1:
        return None
    tables = soup.select('table.tablelist.tableview')
    if len(tables) != 1 or not tables[0].select_one('td.viewcon figure'):
        return None
    fields = {}
    for label in tables[0].select('th'):
        key = label.get_text(strip=True)
        cell = label.find_next_sibling()
        if key in fields or not cell or cell.name != 'td':
            return None
        fields[key] = cell
    required = ('공고번호', '공고명', '공고일', '접수기간/상태')
    if (not all(k in fields for k in (*required, '내용')) or len(fields) != len(tables[0].select('td'))
            or any('상태' in k and k != '접수기간/상태' for k in fields)
            or 'viewcon' not in fields['내용'].get('class', [])):
        return None
    # 실제 포스터 앞에는 줄바꿈과 이미지의 빈 감싸개만 있다. 본문이 이미 시작됐거나
    # 정정 문구가 보이면 표만으로 마감일을 판단하지 않는다.
    body = fields['내용']
    if (body.get_text(strip=True) or any(x.name not in ('br', 'div', 'figure') for x in body.find_all())
            or len(body.select('figure')) != 1):
        return None
    # 이중 표시는 확인 대기 중인 연장공고의 제목과 PDF 파일명에만 허용한다.
    markers = _TP_CONFLICT.findall(''.join(soup.get_text().split()))
    if markers != (['연장', '연장'] if extension else []):
        return None
    term = fields['접수기간/상태']
    if (term.get('id') != 'dateTerm' or len(soup.select('#dateTerm')) != 1
            or [x.get('id') for x in term.select('span:empty')] != ['week', 'week2']):
        return None
    return {k: ' '.join(fields[k].get_text().split()) for k in required}


def _tp_period(soup, number, day, value):
    stamp = r'\d{4}-\d\d-\d\d\(\) \d\d:\d\d'
    if not re.fullmatch(f'{stamp} ~ {stamp}', value):
        return None
    period = value.replace('()', '')
    try:
        start, finish = map(datetime.fromisoformat, period.split(' ~ '))
    except ValueError:
        return None
    if start >= finish or not 0 <= (finish.date() - day).days <= 366:
        return None
    dates = f'{start.date()}~{finish.date()}'
    for key, value in [('nttNo', number), ('bbsId', _TP_BOARD), ('dateTerm2', dates)]:
        inputs = soup.select(f'input[name="{key}"]')
        if (len(inputs) != 1 or inputs[0].get('type') != 'hidden' or inputs[0].get('value') != value
                or not inputs[0].find_parent('form', attrs={'name': 'frm'})):
            return None
    return period


def _tp_poster_table(row, data, *, extension=False):
    """큰 BMP 앞에서 끝난 공식 표의 필수 항목만 돌려준다. 본문과 첨부는 미확인이다."""
    target = _TP_URL.fullmatch(row['url'] or '')
    if not target or row['source_site'] != '경북테크노파크' or row['status'] != '일반':
        return None
    poster = _POSTER.search(data, 0, 768 * 1024)
    if not poster or not _oversized_bmp(poster):
        return None
    try:
        prefix = data[:poster.start()].decode('utf8')
        attributes = unescape(poster[0].decode('utf8'))
        day = date.fromisoformat(str(row['announced_date'])[:10])
    except (UnicodeDecodeError, ValueError):
        return None
    if _TP_CONFLICT.search(''.join(attributes.split())):
        return None
    soup = BeautifulSoup(prefix, 'html.parser')
    values = _tp_fields(prefix, soup, extension=extension)
    if (not values or not values['공고명'] or values['공고명'] != ' '.join((row['title'] or '').split())
            or not re.fullmatch(r'20[0-9]{2}-[0-9]{1,6}', values['공고번호'])
            or values['공고일'] != day.isoformat()):
        return None
    values['접수기간/상태'] = _tp_period(soup, target[1], day, values['접수기간/상태'])
    if not values['접수기간/상태']:
        return None
    return target[1], values, prefix, soup


def gbtp_extension_candidate(row, data):
    """보관한 연장공고의 첨부 대조 후보만 만든다. 자동 판정이나 저장 경로에 연결하지 않는다."""
    table = _tp_poster_table(row, data, extension=True)
    if not table:
        return None
    posting_id, fields, prefix, soup = table
    if not fields['공고명'].endswith('(연장)'):
        return None
    # 기관 화면의 파일 주소와 일련번호를 확인한다. 스크립트를 실행하거나 주소를 추측하지 않는다.
    body = re.findall(r'function\s+fn_egov_downFile\s*\(atchFileId,\s*fileSn\)\s*\{([^{}]+)\}', prefix)
    expected = 'window.open("/cmm/fms/FileDown.do?atchFileId="+atchFileId+"&fileSn="+fileSn+"");'
    if len(body) != 1 or ''.join(body[0].split()) != expected:
        return None
    if len(re.findall(r'<th>\s*첨부파일\s*</th>\s*<td[^>]*>(?:(?!<td|</td).)*</td>\s*</tr>', prefix, re.S)) != 1:
        return None
    labels = [x for x in soup.select('table.tableview th') if x.get_text(strip=True) == '첨부파일']
    if len(labels) != 1:
        return None
    buttons = labels[0].find_next_sibling('td').select('a')
    if not 1 <= len(buttons) <= 12:
        return None
    file_id = None
    for index, link in enumerate(buttons):
        call = re.fullmatch(r"javascript:fn_egov_downFile\('(FILE_[0-9]{15})','([0-9]{1,2})'\)",
                            link.get('onclick', ''))
        if (not call or link.get('href') != 'javascript:;' or link.get('class') != ['view_file_download']
                or call[2] != str(index) or (file_id and file_id != call[1])):
            return None
        label = link.get_text(strip=True)
        if index == 0:
            file_id, filename = call[1], label
            if not re.fullmatch(r'\[공고\]\s*[^/\\\x00-\x1f]{4,135}\(연장\)\.pdf', filename):
                return None
        elif not label.startswith('[붙임'):
            return None
    return dict(posting_id=posting_id, number=fields['공고번호'], title=fields['공고명'],
                posted=fields['공고일'], receipt_text=fields['접수기간/상태'], pdf_label=filename,
                public_pdf_url='https://www.gbtp.or.kr/cmm/fms/FileDown.do?atchFileId=' + file_id + '&fileSn=0')


def gbtp_header(row, data):
    """연장·수정이 없는 기존 접수표만 자동 확인한다."""
    table = _tp_poster_table(row, data)
    if not table:
        return None
    posting_id, values, _, _ = table
    # 입력 원본에는 세션 값과 연락처도 있어 검증된 표의 네 항목만 새로 구성한다.
    hidden = (f'<input type="hidden" name="nttNo" value="{posting_id}">'
              f'<input type="hidden" name="bbsId" value="{_TP_BOARD}">')
    rows = []
    for key, value in values.items():
        attr = ' id="dateTerm"' if key == '접수기간/상태' else ''
        extra = hidden if key == '공고번호' else ''
        rows.append(f'<tr><th>{key}</th><td{attr}>{escape(value)}{extra}</td></tr>')
    return ('<table data-highsearch-gbtp="header-only"><tbody>' + ''.join(rows) + '</tbody></table>').encode()


def _old_number(row):
    base, _, query = (row['url'] or '').partition('?')
    if base != _OLD or row['source_site'] != '경상북도' or '#' in query:
        return None
    params = parse_qs(query, keep_blank_values=True)
    numbers = params.get('B_NUM', [])
    if (params.get('mnu_uid') == ['6789'] and params.get('BD_CODE') == ['gosi_notice']
            and params.get('cmd') == ['2'] and len(numbers) == 1
            and re.fullmatch(r'[1-9][0-9]*', numbers[0])):
        return numbers[0]
    return None


def is_old_gb(row):
    return bool(_old_number(row))


def is_new_gb_url(url):
    return bool(re.fullmatch(re.escape(_BOARD) + r'\?pageDtlOrdrNo=1&importUrl=/board/view\.do'
                             r'&boardMngNo=71&boardNo=[1-9][0-9]*', url))


def _read(client, url):
    # 목록의 링크를 따라가지 않고 게시판·호스트를 고정한다.
    data = read_public(url, client, allow_redirects=False)
    return BeautifulSoup(as_html(data), 'html.parser')


def _candidate(listing, title, day, department='', number=None):
    totals = [''.join(tag.get_text().split()) for tag in listing.select('#boardListForm .search_form_wrap p')
              if '총' in tag.get_text()]
    results = listing.select('#boardListForm table.notice tbody tr')
    if not results or totals != [f'총게시글:{len(results)}건']:
        return None
    if number is not None:
        # 직접 확인한 공식 목록의 완전한 쪽에서만 지정된 게시물 한 건을 대조한다.
        action = f"boardList.view('{number}');"
        results = [tr for tr in results if tr.find('a', class_='board_title', onclick=action)]
    if len(results) != 1:
        return None
    cells = results[0].find_all('td', recursive=False)
    if len(cells) != 6 or cells[-1].get_text(strip=True) != day:
        return None
    links = cells[1].select('a.board_title')
    if len(links) != 1:
        return None
    heading = links[0].select_one('p.except')
    view = re.fullmatch(r"boardList\.view\('([1-9][0-9]*)'\);", links[0].get('onclick', ''))
    posted_by = cells[2].get_text(strip=True)
    if not view or (number and view[1] != number) or not posted_by or not heading:
        return None
    full = heading.get_text(strip=True)
    if title.endswith('...'):
        prefix = title[:-3].rstrip()
        if len(prefix) < 20 or posted_by != department or not full.startswith(prefix) or full.endswith('...'):
            return None
    elif ' '.join(full.split()) != ' '.join(title.split()):
        return None
    return view[1], posted_by, full


def _verified_article(detail, number, old_number, title, department, day, prior_department=''):
    for name, value in [('boardNo', number), ('boardMngNo', '71')]:
        if {item.get('value') for item in detail.select(f'input[name={name}]')} != {value}:
            return None
    # 개편 당시 이관된 첨부파일 묶음에는 개편 전 고시공고 게시물 번호가 보존되어 있다.
    if [item.get('data-vl') for item in detail.select('div.fileWrap.fileId')] != ['gosi_notice' + old_number]:
        return None
    if [item.get_text(strip=True) for item in detail.select('.table_shape_tit > p')] != [title]:
        return None
    fields = {}
    for label in detail.select('ul.board_view .th_shape'):
        field = label.get_text(strip=True)
        value = label.find_next_sibling('div', class_='td_shape')
        if value and field in ('등록일시', '부서명'):
            fields.setdefault(field, []).append(value.get_text(strip=True))
    dates = fields.get('등록일시', [])
    if len(dates) != 1 or dates[0].split(' ')[0] != day:
        return None
    # 개편 목록에서 상급기관을 생략한 경우에도 원본 저장 부서 전체와 상세가 같아야 한다.
    departments = fields.get('부서명')
    if departments != [department] and not (prior_department and departments == [prior_department]
                                             and prior_department.endswith(' ' + department)):
        return None
    bodies = detail.select('div.board_view')
    if len(bodies) == 1:
        return bodies[0].get_text('\n', strip=True)
    return None


def _lookup(row):
    if not _old_number(row):
        return None
    title = (row['title'] or '').strip()
    if not title:
        return None
    department = ''
    if title.endswith('...'):
        department = row['agency'] if 'agency' in row.keys() else ''
        if not department or len(title[:-3].rstrip()) < 20:
            return None
    try:
        day = date.fromisoformat(str(row['announced_date'])[:10]).isoformat()
    except ValueError:
        return None
    return title, day, department


def _verified_page(row, url, candidate, day, detail):
    number, department, title = candidate
    prior = row['agency'] if 'agency' in row.keys() else ''
    article = _verified_article(detail, number, _old_number(row), title, department, day, prior)
    if not article:
        return {'match': False, 'text': '', 'files': []}
    return {'match': True, 'text': article[:65000], 'files': [], 'verified_url': url}


def verify_gb_candidate(row, url, listing_html, detail_html):
    """보관한 당일 전체 목록과 이미 읽은 상세를 대조한다. 추가 접속은 하지 않는다."""
    params = _lookup(row)
    if params and is_new_gb_url(url):
        number = parse_qs(url.partition('?')[2])['boardNo'][0]
        candidate = _candidate(BeautifulSoup(listing_html, 'html.parser'), *params, number=number)
        if candidate:
            return _verified_page(row, url, candidate, params[1], BeautifulSoup(detail_html, 'html.parser'))
    return {'match': False, 'text': '', 'files': []}


def gb_relocated(row, client):
    """회차당 1건만 호출한다. 판정 불충분 시 원주소를 유지하고 불일치로 남긴다."""
    result = {'match': False, 'text': '', 'files': []}
    params = _lookup(row)
    if not params:
        return result
    title, day, department = params
    keyword = title.removesuffix('...').rstrip()
    query = urlencode(dict(pageDtlOrdrNo=1, importUrl='/board/list.do', boardMngNo=71, pageIndex=1,
                           searchStrtDt=day, searchEndDt=day, searchCondition=1, searchKeyword=keyword))
    candidate = _candidate(_read(client, _BOARD + '?' + query), title, day, department)
    if not candidate:
        return result
    url = f'{_BOARD}?pageDtlOrdrNo=1&importUrl=/board/view.do&boardMngNo=71&boardNo={candidate[0]}'
    time.sleep(2.1)
    return _verified_page(row, url, candidate, day, _read(client, url))
