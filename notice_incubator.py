"""중랑구 창업지원센터 입주 공고의 번호가 비어 있는 첨부 표지를 대조한다."""
from datetime import date
import json
import re
from urllib.parse import parse_qs, urlsplit

from notice_documents import review_evidence

_SCALE = re.compile(
    r'모집규모:([1-9]\d{0,3})개사[\[(]독립형\(([1-9]\d?)인\)([1-9]\d{0,3})개사,'
    r'공유형\(([1-9]\d?)인\)([1-9]\d{0,3})개사[\])]')
_WINDOW = re.compile(r"(?:공고|접수|신청|제출)(?:기간|기한|마감(?:일시?)?)[:.]?(?=[’'\d])")
_NUMBER = re.compile(r'(?:공고|고시)(?:번호)?:?제?\d+(?:[-–−－]\d+호?|호)|제?20\d\d[-–−－]\d+호')


def _compact(value):
    return ''.join(value.split()).replace('∼', '~')


def _same_period(posted, move_in, page, doc):
    """게시 기간만으로 마감을 추정하지 않는다. 첨부의 명시적인 접수 마감이 필요하다."""
    evidence, ambiguous = review_evidence(doc)
    end = evidence.get('deadline')
    if ambiguous or not end or evidence['date_only']:
        return False
    if end.year != posted.year or not posted <= end.date() < move_in:
        return False
    body = _compact(doc)
    if _WINDOW.findall(page + body) != ['공고기간:', '접수기간:']:
        return False

    def day(d):
        return rf'0?{d.month}\.0?{d.day}\.\({"월화수목금토일"[d.weekday()]}\)'

    start = rf'{posted.year}\.{day(posted)}~'
    period = rf'공고기간:{start}{day(end)}\({(end.date() - posted).days + 1}일간\)'
    receipt = rf'접수기간:{start}{end.year}\.{day(end)}{end:%H:%M}접수마감'
    return bool(re.search(period, page) and re.search(receipt, body))


def match_incubator(row, page_text, doc, filename):
    """번호 대신 원문·서명일·입주 시기·모집 규모·접수 기간이 모두 일치할 때만 연결한다."""
    if 'source_site' not in row.keys() or row['source_site'] not in ('중랑구', '서울 중랑구'):
        return None
    if not page_text or not doc or not filename:
        return None
    if not re.fullmatch(r'입주기업모집공고문\.hwpx?', _compact(filename)):
        return None
    files = page_text.partition('첨부파일')[2].splitlines()
    if [line.strip() for line in files].count(filename) != 1:
        return None

    try:
        url = urlsplit(row['url'] or '')
        post = re.fullmatch(r'FEED:jungnang_eminwon:(\d+)', row['tender_number'] or '')
        posted = date.fromisoformat(str(row['announced_date'])[:10])
        number = _compact(json.loads(row['extra_data'])['notice_number'])
        title = _compact(row['title'])
    except (TypeError, ValueError, KeyError, IndexError, AttributeError):
        return None
    if (not post or url.hostname != 'eminwon.jungnang.go.kr'
            or parse_qs(url.query, keep_blank_values=True).get('not_ancmt_mgt_no') != [post[1]]):
        return None
    if not re.fullmatch(rf'서울특별시중랑구공고제{posted.year}-\d{{1,6}}호', number):
        return None
    term = re.fullmatch(r'(20\d\d)년([상하]반기)(중랑창업지원센터)입주기업모집공고', title)
    page, body = _compact(page_text), _compact(doc)
    fields = f'고시공고번호{number}등록일{posted}제목{title}담당부서'
    if not term or fields not in page or f'공고명:{title[:-2]}나.모집규모' not in page:
        return None
    if _NUMBER.findall(page + body) != [number.removeprefix('서울특별시중랑구')]:
        return None
    heading = f'서울특별시중랑구공고제호{term[3]}신규입주기업모집공고중랑구에서운영하는{term[3]}'
    signature = f'{posted.year}년{posted.month}월{posted.day}일중랑구청장'
    if not body.startswith(heading) or signature not in body[:240]:
        return None

    # 표지에 생략된 연도와 반기는 입주 개시일로 확인한다.
    dates = re.findall(r"[’'](\d\d)\.(\d{1,2})\.(\d{1,2})\.부터센터입주", body)
    if len(dates) != 1:
        return None
    try:
        year, month, day = map(int, dates[0])
        move_in = date(2000 + year, month, day)
    except ValueError:
        return None
    if move_in.year != int(term[1]) or (move_in.month <= 6) != (term[2] == '상반기'):
        return None

    units = _SCALE.findall(page)
    if len(units) != 1 or units != _SCALE.findall(body):
        return None
    total, _, separate, _, shared = map(int, units[0])
    if total == separate + shared and _same_period(posted, move_in, page, doc):
        return True
    return None
