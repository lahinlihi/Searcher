"""새올 게시판의 잘린 목록 제목을 같은 공고의 상세 표제로만 보완한다."""
import json
import re
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from crawlers import community_sources, town_sources
from crawlers.notice_feed import notice_status


_ELLIPSIS = ('...', '…')
_PORTALS = {
    'yangju': ('/www/selectEminwonView.do', 'not_ancmt_mgt_no', '양주시'),
    'hongcheon': ('/www/selectEminwonView.do', 'not_ancmt_mgt_no', '홍천군'),
    'gyeyang_eminwon': ('/open_content/main/eminwon/announce/eminwonDetail.do',
                        'seq', '인천광역시 계양구'),
}
_HEADINGS = {
    'yongin_eminwon': '.boardDefalutView h3.viewOtherWidth',
    'jejusi_eminwon': '.view-header .title > strong',
    'gyeyang_eminwon': '.board_view .tit > p.title',
}


def _data(raw):
    try:
        value = json.loads(raw or '{}')
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _source(row, location):
    parts = row['tender_number'].split(':')
    if len(parts) != 3 or parts[0] != 'FEED' or not parts[2].isdecimal():
        return None
    _, key, uid = parts
    feed = town_sources.FEEDS.get(key) or community_sources.FEEDS.get(key)
    if not feed or feed.name != row['source_site'] or location != row['url']:
        return None
    link = urlsplit(location)
    query = parse_qs(link.query, keep_blank_values=True)
    if key in _PORTALS:
        path, field, _ = _PORTALS[key]
    elif feed.fetch is town_sources._fetch and query.get('method') == ['selectOfrNotAncmt']:
        path, field = town_sources._ACTION, 'not_ancmt_mgt_no'
    else:
        return None
    if (link.scheme == 'https' and link.netloc == urlsplit(feed.url).netloc
            and link.path == path and query.get(field) == [uid]):
        return key
    return None


def _text(tag):
    return ' '.join(tag.get_text(' ', strip=True).split())


def _full(short, heading):
    if not short.endswith(_ELLIPSIS) or heading.endswith(_ELLIPSIS) or len(heading) > 500:
        return False
    prefix = ''.join(short.removesuffix('...').removesuffix('…').split())
    full = ''.join(heading.split())
    return 12 <= len(prefix) < len(full) and full.startswith(prefix) and '�' not in full


def candidate(row):
    return bool((row['title'] or '').endswith(_ELLIPSIS)
                and 'tender_number' in row.keys() and 'source_site' in row.keys()
                and row['status'] not in ('취소', '취소공고') and row['url']
                and row['tender_number'] and _source(row, row['url']))


def verified_title(row, location, html):
    """제목·번호·등록일의 지정된 칸이 하나로 확정될 때만 반환한다. 외부 요청 없음."""
    if not row['title'].endswith(_ELLIPSIS):
        return None
    key = _source(row, location)
    if not key:
        return None
    soup = BeautifulSoup(html, 'html.parser')
    fields = {}
    for cell in soup.select('th, td, dt, .skinTb-th'):
        if not cell.string:
            continue
        label = cell.string.strip()
        if label not in ('고시공고번호', '등록일', '등록일자', '제목'):
            continue
        name = '등록일' if label == '등록일자' else label
        value = cell.find_next_sibling()
        if name in fields or value is None or value.name not in ('td', 'dd', 'div'):
            return None
        if value.select_one('a, table, script'):
            return None
        fields[name] = _text(value)
    if fields.get('등록일') != str(row['announced_date'])[:10]:
        return None
    number = fields.get('고시공고번호', '')
    if key in _PORTALS:
        number = number.removeprefix(_PORTALS[key][2] + ' ')
    listed = _data(row['extra_data']).get('notice_number')
    if key == 'bsseogu_eminwon' and not listed:
        # 서구는 목록 번호 열이 없다. 상세 관리번호, 기관명, 게시일과 제목은 모두 필요하다.
        if not re.fullmatch(r'부산광역시 서구 .+ 제\d{4}-\d+호', number):
            return None
    elif not listed or listed != number:
        return None
    heading = fields.get('제목', '')
    if key in _HEADINGS:
        nodes = soup.select(_HEADINGS[key])
        if len(nodes) != 1 or (heading and heading != _text(nodes[0])):
            return None
        heading = _text(nodes[0])
    return heading if _full(row['title'], heading) else None


def with_title(row, title):
    """외부에서 대조한 경우도 기존 목록 표기를 남겨 재수집에서 같은 공고만 보호한다."""
    if not title or not _full(row['title'], title):
        return row
    data = _data(row['extra_data'])
    data.pop('title_truncated', None)
    data['verified_short_title'] = row['title']
    return dict(row, title=title, status=notice_status(title),
                extra_data=json.dumps(data, ensure_ascii=False))


def retain_title(ex, incoming, updates):
    """동일한 짧은 표제가 다시 들어올 때만 긴 표제를 유지한다. 정정·취소는 정상 반영한다."""
    short = incoming.get('title') or ''
    if not short.endswith(_ELLIPSIS) or not ex.extra_data or '"verified_short_title"' not in ex.extra_data:
        return
    prior = _data(ex.extra_data)
    fresh = _data(incoming.get('extra_data'))
    if (short != prior.get('verified_short_title') or not _full(short, ex.title)
            or incoming.get('url') != ex.url or incoming.get('source_site') != ex.source_site
            or incoming.get('tender_number') != ex.tender_number
            or incoming.get('announced_date') != ex.announced_date
            or incoming.get('status') != notice_status(short)
            or prior.get('notice_number') != fresh.get('notice_number')):
        return
    updates.pop('title', None)
    updates.pop('status', None)
    fresh.pop('title_truncated', None)
    fresh['verified_short_title'] = short
    updates['extra_data'] = json.dumps(fresh, ensure_ascii=False)
