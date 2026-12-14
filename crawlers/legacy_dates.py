"""행 순서나 접수시작일로 공고일·입찰마감을 추정할 수 없는 게시판."""
from datetime import datetime
import re


def _read_date(text, *, deadline=False):
    """두 게시판의 20YY 날짜만 허용한다. 날짜만 나온 마감은 시각 미상으로 표시한다."""
    match = re.fullmatch(
        r'(?:20)?(\d{2})[.-](\d{2})[.-](\d{2})(?:\s+(\d{2}:\d{2}(?::\d{2})?))?', text.strip())
    if not match:
        return None
    year, month, day, clock = match.groups()
    if not clock:
        clock = '23:59:59' if deadline else '00:00:00'
    try:
        return datetime.fromisoformat(f'20{year}-{month}-{day}T{clock}')
    except ValueError:
        return None


def _seoul_contract(item):
    # 개찰은 입찰서 제출이 끝난 뒤 별도로 진행된다. 서울 목록에는 제출 마감이 없다.
    row = item.parent.find_next_sibling('tr')
    dates = {}
    for cell in row.select('td.daily') if row else ():
        label, _, value = cell.get_text(' ', strip=True).partition('|')
        dates[label.strip()] = _read_date(value)
    return dates.get('공고일자'), None, dates.get('개찰일시')


def _kocca(item):
    announced = item.select_one('td[data-label="공고일"]')
    period = item.select_one('td[data-label="접수기간"]')
    posted = _read_date(announced.get_text(strip=True)) if announced else None
    end = period.get_text(' ', strip=True).partition('~')[2] if period else ''
    return posted, _read_date(end, deadline=True), None


DATE_PARSERS = {
    'https://contract.seoul.go.kr/new1/views/pubBidInfo.do': _seoul_contract,
    'https://www.kocca.kr/kocca/pims/list.do': _kocca,
}
