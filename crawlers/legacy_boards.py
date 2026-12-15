"""대구TP·과기정통부 사업공고와 산업인력공단 공지의 목록 전용 필드."""
from datetime import date, datetime
from email.utils import parsedate_to_datetime
import re
from urllib.parse import parse_qs, urlsplit


_DGTP_BOARD = 'BBSMSTR_000000000003'
_MSIT_MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
_MSIT_ASSIGNMENT = re.compile(
    r"""^\s*\$\(\s*['"]#td_['"]\s*\+\s*['"]REG_DT['"]\s*\+\s*['"]_(\d+)['"]\s*\)"""
    r"""\.html\(\s*['"]([^'"\n]+)['"]\s*\)""", re.MULTILINE)


def identify(url):
    path, _, query = (url or '').partition('?')
    if path == 'https://dgtp.or.kr/bbs/BoardControll.do' and parse_qs(query).get('bbsId') == [_DGTP_BOARD]:
        return 'dgtp'
    if path == 'https://www.msit.go.kr/bbs/list.do' and parse_qs(query).get('mId') == ['311']:
        return 'msit'
    if path == 'https://www.hrdkorea.or.kr/3/1/1':
        return 'hrdkorea'
    return None


def dgtp_detail(anchor):
    # fn_egov_inqire_notice(nttId, bbsId, frstRegisterId) 중 첫 두 값이 상세 양식에 쓰인다.
    action = anchor.get('onclick', '') if anchor else ''
    match = re.search(r"""fn_egov_inqire_notice\(\s*['"](\d+)['"]\s*,\s*['"]([^'"]+)['"]""", action)
    if match and match[2] == _DGTP_BOARD:
        return f'https://dgtp.or.kr/bbs/BoardControllView.do?bbsId={_DGTP_BOARD}&nttId={match[1]}'
    return ''


def hrd_title(cell):
    # 실제 제목에 포함된 N은 유지하고, 새 글 표시가 명시된 별도 요소만 뺀다.
    for marker in cell.select('.new, .ico_new, .icon_new, [title="새글"], [title="새 글"]'):
        if marker.get_text(strip=True) == 'N':
            marker.decompose()
    return cell.get_text(strip=True)


def hrd_date(text):
    """공단 목록과 상세는 숫자 날짜 또는 영문 요일·한국 시간 형식을 사용한다."""
    try:
        stamp = (parsedate_to_datetime(text) if ' KST ' in text
                 else datetime.strptime(text, '%Y-%m-%d'))
        return stamp.date().isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


def msit_detail(href, template_link):
    # 기존 설정의 URL에서는 bbsSeqNo가 빠져 404가 된다. 목록이 제공하는 게시판 번호를 유지한다.
    for source in (href, template_link):
        link = urlsplit(source)
        query = parse_qs(link.query)
        if (link.path != '/bbs/view.do' or link.hostname not in (None, 'www.msit.go.kr')
                or query.get('mId') != ['311'] or query.get('sCode') != ['user']):
            continue
        numbers = query.get('nttSeqNo', [])
        if query.get('bbsSeqNo', ['100']) == ['100'] and len(numbers) == 1 and numbers[0].isdecimal():
            return ('https://www.msit.go.kr/bbs/view.do?sCode=user&mId=311&mPid=121'
                    f'&bbsSeqNo=100&nttSeqNo={numbers[0]}')
    return ''


def _msit_date(value):
    # 웹서버 언어에 따라 '2026. 12. 4' 또는 'Dec 4, 2026'으로 온다.
    numeric = re.fullmatch(r'(\d{4})[.-]\s*(\d{1,2})[.-]\s*(\d{1,2})\.?', value.strip())
    english = re.fullmatch(r'([A-Z][a-z]{2})\s+(\d{1,2}),\s*(\d{4})', value.strip())
    try:
        if numeric:
            return date(*map(int, numeric.groups())).isoformat()
        if english:
            return date(int(english[3]), _MSIT_MONTHS.index(english[1]) + 1, int(english[2])).isoformat()
    except ValueError:
        return ''
    return ''


def msit_dates(soup):
    """화면에 표시된 등록일을 우선한다. 비어 있으면 해당 셀의 게시 시작일만 읽는다."""
    dates = {cell['id']: _msit_date(cell.get_text(strip=True))
             for cell in soup.select('[id^="td_REG_DT_"]')}
    if not all(dates.values()):
        for script in soup.find_all('script'):
            source = script.string or ''
            if 'REG_DT' not in source:
                continue
            # 원문에는 내부 등록일을 쓴 옛 코드도 주석 처리되어 있다.
            source = re.sub(r'/\*.*?\*/', '', source, flags=re.DOTALL)
            for index, value in _MSIT_ASSIGNMENT.findall(source):
                key = 'td_REG_DT_' + index
                if key in dates and not dates[key]:
                    dates[key] = _msit_date(value)
    return dates
