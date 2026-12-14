"""경북도 개편 전 고시공고의 고유번호가 새 상세에도 남아 있는 경우만 복원한다."""
from datetime import date
import re
import time
from urllib.parse import parse_qs, urlencode

from bs4 import BeautifulSoup

from notice_origin import as_html, read_public


_OLD = 'https://www.gb.go.kr/Main/page.do'
_BOARD = 'https://www.gb.go.kr/page/10109/67.do'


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


def _candidate(listing, title, day):
    totals = [''.join(tag.get_text().split()) for tag in listing.select('#boardListForm .search_form_wrap p')
              if '총' in tag.get_text()]
    results = listing.select('#boardListForm table.notice tbody tr')
    if totals != ['총게시글:1건'] or len(results) != 1:
        return None
    cells = results[0].find_all('td', recursive=False)
    if len(cells) != 6 or cells[-1].get_text(strip=True) != day:
        return None
    links = cells[1].select('a.board_title')
    if len(links) != 1:
        return None
    heading = links[0].select_one('p.except')
    view = re.fullmatch(r"boardList\.view\('([1-9][0-9]*)'\);", links[0].get('onclick', ''))
    department = cells[2].get_text(strip=True)
    if view and department and heading and heading.get_text(strip=True) == title:
        return view[1], department
    return None


def _verified_article(detail, number, old_number, title, department, day):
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
    if len(dates) != 1 or dates[0].split(' ')[0] != day or fields.get('부서명') != [department]:
        return None
    bodies = detail.select('div.board_view')
    if len(bodies) == 1:
        return bodies[0].get_text('\n', strip=True)
    return None


def gb_relocated(row, client):
    """회차당 1건만 호출한다. 판정 불충분 시 원주소를 유지하고 불일치로 남긴다."""
    result = {'match': False, 'text': '', 'files': []}
    old_number = _old_number(row)
    title = (row['title'] or '').strip()
    if not old_number or not title:
        return result
    try:
        day = date.fromisoformat(str(row['announced_date'])[:10]).isoformat()
    except ValueError:
        return result
    query = urlencode(dict(pageDtlOrdrNo=1, importUrl='/board/list.do', boardMngNo=71, pageIndex=1,
                           searchStrtDt=day, searchEndDt=day, searchCondition=1, searchKeyword=title))
    candidate = _candidate(_read(client, _BOARD + '?' + query), title, day)
    if not candidate:
        return result
    number, department = candidate
    url = f'{_BOARD}?pageDtlOrdrNo=1&importUrl=/board/view.do&boardMngNo=71&boardNo={number}'
    time.sleep(2.1)
    article = _verified_article(_read(client, url), number, old_number, title, department, day)
    if article:
        result.update(match=True, text=article[:65000], verified_url=url)
    return result
