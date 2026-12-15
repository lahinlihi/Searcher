"""공고문에 명시된 접수 기한·금액·참가 조건만 근거와 함께 돌려준다."""
from datetime import date, datetime, time
from decimal import Decimal
from html import unescape
from io import BytesIO
from pathlib import Path
import os
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from typing import NamedTuple
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

_MAX_BYTES = 8 << 20
_MAX_TEXT = 120_000
_MAX_DECODED = 16 << 20
_TRANSLATE = str.maketrans('（）～：．／’‘∼〜−', "()~:./''~~-")
_NUMBER_FIELD = re.compile(r'(?m)^[ \t]*(?:고시공고번호|고시번호|공고번호|관리번호)[ \t:：]*(?:\r?\n)?([^\r\n]{1,90})\r?$')
_SPLIT_NUMBER = re.compile(r'(?m)^고시/공고[ \t]*번호[ \t]*\r?\n(20[0-9]{2}-[0-9]{1,6})\r?\n구분\r?\n(공고|고시)\r?$')
_MUNICIPAL_NUMBER = re.compile(
    r'(?P<issuer>[가-힣][가-힣0-9]{1,35}(?:시|도|군|구|동|면|읍|청|과|소|센터))'
    r'(?P<code>(?:공고|고시)제20[0-9]{2}-[0-9]{1,6}호)')
_NUMBER_DASH = str.maketrans('‐‑–—−－', '------')
_FORM_HEADER = re.compile(r'^(?:■[가-힣0-9·ㆍ]{1,45}시행규칙)?[【\[]별지제\d{1,3}호서식[】\]]?')
_CORPORATE_NUMBER = re.compile(r'[가-힣]{2,24}공사공고제20[0-9]{2}년-(?:공사|용역|물품)-[0-9]{1,6}호')
# 바이너리 HWP의 secd, cold, pgnp, nwno, head, gso 제어 코드가 UTF-16 글자로 남은 경우다.
_HWP_CONTROLS = re.compile(r'^捤獥[ \t]*汤捯(?:[ \t]*(?:湰灧|湯湷|慤桥|漠杳)){0,2}[ \t]*')
_QUOTE_INTRO = re.compile(
    r'^(?:일반용역|용역|물품|공사)(전자수의견적제출안내(?:\(긴급\))?)'
    r'(?:공고문상명시된금액은20[0-9]{2}년도예산안[^호]{1,270}계약의효력이발생함을알려드립니다\.)?')
_BID_HEAD = re.compile(r'([가-힣]{3,30})입찰공고제(20[0-9]{2}-[0-9]{1,6})호소액수의견적제출안내공고')
_LOT_TITLE = re.compile(r'건설공사(안전점검수행기관지정공고)\[(.{8,130}\(([1-9][0-9]{0,2}공구)\))\]')
_SERVICE_TITLE = re.compile(r'(?:용역\(소액수의\)견적제출안내공고|소액수의전자견적제출안내공고)\[(20[0-9]{2}년.{8,130})\]')
_QUOTE_TITLE = re.compile(r'수의계약안내공고\[(20[0-9]{2}년.{8,130})\]')
_BUDGET_TITLE = re.compile(r'(20[0-9]{2})년(.{8,100}지원사업)참가기업모집공고\(~예산소진시까지\)')
_LABEL = re.compile(
    r'\A입찰종료일(?=: )|'
    r'(?P<posted_table>공고일\s+입찰등록\(투찰\)\s+개찰일시\s+개시일시\s+마감일시)|'
    r'(?P<table_kind>견적서|입찰서)\s*접수\s*개시(?:일시?)?\s+'
    r'(?P=table_kind)\s*접수\s*마감(?:일시)?\s+개찰일시\s+(?:개찰장소|비\s*고\s*\(개찰장소\))|'
    r'입찰\s*기간|'
    r'접수\s*(?:일정|\(공고\)기간)|공고\s*\(접수\)기간|신청접수\s*○\s*기간|'
    r'연장\s*기간|'
    r'공개\s*모집합니다\.\s*1\.\s*기\s*간|'
    r'제안서\s*접수를?\s*안내하오니\s*기한\s*내\s*제출하여\s*주시기\s*바랍니다\.\s*1\.\s*기간|'
    r'입찰서\s*(?:접수|제출)\s*및\s*보증금\s*납부(?:기간|일시)|'
    r'(?:(?:입찰서|견적서|제안서|신청서|원서)\s*(?:제\s*출|접\s*수)'
    r'|신\s*청|접\s*수|모\s*집|공\s*모|응\s*모|제\s*출|투\s*찰)'
    r'\s*(?:마\s*감(?:\s*(?:일시|일자|기한|시각|일))?|기\s*한|기\s*간|종료일시|일시|일자|일)?')
# 이의신청, 의견접수 등 행정 절차나 사전 등록이 신청 마감으로 들어가지 않도록 한다.
_OTHER = re.compile(
    r'(?:이의|의견|항의|소명|공람|열람|행정심판|불복|민원|보상|상담|입찰참가|설명회|질의|문의|개찰|제출서류보완'
    r'|낙찰자|동의|보증금|불법|신고|사전등록|자격등록|참가신청|참가등록|공동수급|협정|보증서|정산|결과|착수|계약체결|완료보고|납품)'
    r'(?:을|를|서|신청|신청서|제출|접수|기간|및|등록|방법|자격|참가|사전|자료|용|보고서|기한|사항|의견|등){0,4}[:·/()]*$')
_BEFORE_DATE = re.compile(
    r'[\s.:|)\-·]*'
    r'(?:ㅇ\s+(?=20\d\d[./-]))?'
    r'(?:(?:및\s*접수(?:기간)?|/상태|전자입찰|전자시담|공고일(?:로)?부터|공고일|공고시부터|게시일로부터|'
    r'신청일로부터|공고일\s*이후|접수중|온라인|현장접수|방문접수|공고\s*게시일)[\s.:|]*){0,2}'
    r'(?P<until>~\s*)?')
_DAY = re.compile(
    r"(?:'?(?P<y>20\d\d|\d\d)\s*[년./-]\s*(?=\d{1,2}\s*[월./-]\s*\d{1,2}(?![\d:])))?"
    r'(?:(?P<m>\d{1,2})\s*[월./-]\s*)?(?P<d>\d{1,2})(?!\d)\s*'
    r'(?P<end>일|\.)?(?:\s*\(\s*(?P<weekday>[월화수목금토일])(?:요일)?\s*\))?')
_CLOCK = re.compile(
    r'\s*(?:[*,\[(]\s*)?(?P<ampm>오전|오후)?\s*(?P<h>\d{1,2})\s*'
    r'(?::\s*(?P<m>\d\d)(?::(?P<s>\d\d))?|시(?:\s*(?P<km>\d{1,2})분)?)'
    r'(?!\d)')
_RANGE = re.compile(r"\s*(?:부터\s*~?|~|→|–|—|-(?=[ \t]*['\d]))\s*")
_DAYS_BEFORE_CLOCK = re.compile(r'\s*/\s*(\d{1,3})일간(?=\s+\d{1,2}(?:시|:))')
_RECEIPT_WINDOW = re.compile(r'(?:입찰서|견적서|제안서|신청서|원서)?(?:접수|제출|신청)(?:기간|일시)')
_OFFICE_ARRIVAL = re.compile(
    r'\s*※\s*평일\s*근무시간\s*\(\s*(\d{1,2})시\s*~\s*(\d{1,2})시\s*\)에\s*한함,'
    r'\s*(\d{1,2})시\s*도착분까지\s*유효(?![가-힣])')
_OPENING = re.compile(r'\s+(?:[가-힣0-9]+\.\s*)?개찰일시(?:\s*및\s*장소)?\s*:\s*')
_CONDITIONAL = re.compile(r'(?:모집|접수|신청)\s*기간\s*[:|]?[^\n]{0,48}?(?:완료|예산\s*소진|충원|정원\s*마감)\s*시\s*까지')
_OPEN_END = re.compile(r'^\s*(?:부터|개시|시작|[~→]|(?:\(?\s*)?예정|이후|연장\s*예정|[0-9]{1,2}\s*[:시])')


class _ScheduleConflict(ValueError):
    """요일이나 시각이 맞지 않으면 다른 출처만으로도 기한을 확정하지 않는다."""


class _Stamp(NamedTuple):
    value: datetime
    end: int
    date_only: bool = False
    clock_range: bool = False


def _at_clock(day, clock):
    hour = int(clock['h'])
    if clock['ampm']:
        if not 1 <= hour <= 12:
            raise ValueError('오전·오후 시간 오류')
        hour = hour % 12 + (12 if clock['ampm'] == '오후' else 0)
    return datetime(day.year, day.month, day.day, hour, int(clock['m'] or clock['km'] or 0),
                    int(clock['s'] or 0))


def _stamp(fragment, start=None):
    if start:
        # '12.17. 4. 접수방법'에서 다음 항목의 번호 4를 날짜에 포함하지 않는다.
        short = re.match(r'\d{1,2}\s*\.\s*\d{1,2}\s*\.(?=\s+\d{1,2}\.\s+[가-힣])', fragment)
        if short:
            fragment = short[0]
    match = _DAY.match(fragment)
    if not match:
        return None
    y, m, d = match['y'], match['m'], match['d']
    # 같은 기간에서 먼저 쓴 연·월만 이어 받는다. 현재 연도·공고일은 추정 근거로 쓰지 않는다.
    short_day = match['end'] == '일' or (match['end'] == '.' and match['weekday'])
    if (not start and (not y or not m)) or (not m and not short_day):
        return None
    year = (int(y) + (2000 if len(y) == 2 else 0)) if y else start.year
    month = int(m) if m else start.month
    day = date(year, month, int(d))
    if match['weekday'] and match['weekday'] != '월화수목금토일'[day.weekday()]:
        raise _ScheduleConflict
    end = match.end()
    # 영업일 수를 따로 적은 공고도 있어 날짜 뒤에 시각이 붙은 경우에만 넘어간다.
    duration = _DAYS_BEFORE_CLOCK.match(fragment, end)
    if duration and start:
        if int(duration[1]) != (day - start.date()).days + 1:
            return None
        end = duration.end()
    clock = _CLOCK.match(fragment, end)
    if not clock:
        return _Stamp(datetime.combine(day, time(23, 59, 59)), end, date_only=True)
    # 마지막 날의 근무시간이 '09:00~18:00'으로 기재되는 형식도 있다.
    value = _at_clock(day, clock)
    interval = _RANGE.match(fragment, clock.end())
    closing = interval and _CLOCK.match(fragment, interval.end())
    if closing:
        close = _at_clock(day, closing)
        if close <= value:
            return None
        return _Stamp(close, closing.end(), clock_range=True)
    return _Stamp(value, clock.end())


def _bid_table(text, match):
    """공고일 열이 있으면 날짜만 먼저 읽고, 이어지는 접수개시·마감·개찰 시각을 대조한다."""
    values = []
    pos = match.end()
    with_publication = bool(match['posted_table'])
    for index in range(4 if with_publication else 3):
        space = re.match(r'\s+(?=20\d\d[./-])', text[pos:pos + 20])
        if not space:
            return None
        pos += space.end()
        parsed = _stamp(text[pos:pos + 60])
        if not parsed or parsed.date_only != (with_publication and index == 0) or parsed.clock_range:
            return None
        values.append(parsed.value)
        pos += parsed.end
    if re.match(r'\s+20\d\d[./-]', text[pos:pos + 20]):
        return None
    start, closing, opening = values[-3:]
    if with_publication and values[0].date() > start.date():
        return None
    if start < closing < opening:
        return closing, False, text[match.start():pos][:180]
    return None


def _deadline(text, match):
    label = ''.join(match[0].split())
    before = ''.join(text[max(0, match.start() - 25):match.start()].split())
    if re.search(r'(?:당초|종전|변경전|연장전|정정전|기존|변동자추가|미제출증빙서류)[():·\-]*$', before):
        return None
    if label == '연장기간' and not re.search(
            r'(?:접수|모집|신청|응모|공모)(?:기간)?[❍○:·\-]*$', before):
        return None
    if _OTHER.search(before):
        return None
    if label.startswith('신청') and before.endswith('입찰'):
        # 한국전력 등은 입찰 참가 등록과 가격 투찰 일정을 별도로 공시한다.
        return None
    table = match['table_kind'] or match['posted_table']
    if (table or label.startswith('투찰') or label == '입찰기간') and re.search(
            r'(?:모의|사전|연습|재)$', before):
        return None
    if table:
        return _bid_table(text, match)
    if label.startswith('제출'):
        context = ''.join(text[max(0, match.start() - 120):match.start()].split())
        if re.search(r'실적확인|실적증명|증빙자료|협정서|보험증권|낙찰자의?제출|투찰전|제출후투찰', context):
            return None
    fragment = text[match.end():match.end() + 150]
    pre = _BEFORE_DATE.match(fragment)
    fragment = fragment[pre.end():]
    first = _stamp(fragment)
    if first is None:
        return None
    stamp, end, day_only, clock_range = first
    if (day_only and not pre['until'] and label == '접수기간'
            and (arrival := _OFFICE_ARRIVAL.match(fragment, end))):
        opened, closed, cutoff = map(int, arrival.groups())
        if stamp.weekday() >= 5 or not opened < closed == cutoff < 24:
            raise _ScheduleConflict
        stamp = datetime.combine(stamp.date(), time(cutoff))
        day_only, end, clock_range = False, arrival.end(), True
    sep = _RANGE.match(fragment, end)
    offset = sep.end() if sep else end
    # 나라장터 표에서 입찰서 제출 시작·종료일은 구분 기호 없이 두 칸으로 이어진다.
    # 창원시 PDF에서는 같은 표의 개시·마감 열 제목이 두 시각 아래로 이동한다.
    quote_table = label == '견적서접수' and before.endswith('견적서접수') and not day_only
    adjacent = (label in ('입찰서제출', '견적서제출') or quote_table) and re.match(r'\s*20\d\d[./-]', fragment[end:])
    if adjacent:
        offset += len(fragment[end:]) - len(fragment[end:].lstrip())
    if sep or adjacent:
        second = _stamp(fragment[offset:], stamp)
        if not second:
            return None
        last, consumed, day_only, _ = second
        if last.date() < stamp.date() or (not first.date_only and last < stamp):
            return None
        if label == '입찰기간':
            if first.date_only or day_only or last <= stamp:
                return None
            opening = _OPENING.match(fragment, offset + consumed)
            if opening:
                opened = _stamp(fragment[opening.end():])
                if not opened or opened.date_only or opened.value <= last:
                    return None
        stamp, end = last, consumed + offset
        if quote_table and adjacent:
            columns = re.match(r'\s*개시일시[ \t]+마감일시(?=\s|$)', fragment[end:])
            if not columns or day_only:
                return None
            end += columns.end()
    elif label == '입찰기간':
        return None
    elif clock_range and _RECEIPT_WINDOW.fullmatch(label):
        context = ''.join(text[max(0, match.start() - 80):match.start()].split())
        if '질의답변' in context or re.match(r'\s*\(?\s*선착순', fragment[end:]):
            return None
    elif not (pre['until'] or re.search(r'마감|기한|종료일시|제안서접수일|입찰종료일', label)
              or re.match(r'\s*(?:까지|마감)', fragment[end:])):
        return None
    if label.startswith('공개모집합니다') and not re.match(
            r'\s*(?:\((?:토,\s*일,\s*공휴일\s*제외|근무시간\s*중에\s*한정함)\)\s*)?2\.\s*접수장소', fragment[end:]):
        return None
    if _OPEN_END.match(fragment[end:]):
        return None
    quote = text[match.start():match.end() + pre.end() + end].strip()
    return stamp, day_only, quote[:180]


_AMOUNT = re.compile(
    r'(?:총\s*)?(?:사\s*업\s*예\s*산|예\s*산\s*액?|사\s*업\s*비|사\s*업\s*금\s*액|용\s*역\s*금\s*액|'
    r'용역비|기초금액|추정금액|배정예산)(?:\s*\(부가(?:가치)?세\s*포함\))?'
    r'[\s:|)]*(?:일?금\s*)?(?:₩\s*)?'
    r'(?P<number>(?:\d{1,3}(?:,\d{3}){1,5}|\d{1,15})(?:\.\d{1,6})?)'
    r'\s*(?P<unit>백만|천만|천|만|억)?\s*원')
_UNITS = {None: 1, '천': 1_000, '만': 10_000, '백만': 1_000_000, '천만': 10_000_000, '억': 100_000_000}
_ELIGIBLE = re.compile(
    r'(?:입찰\s*참가\s*자격|참여\s*자격|참가\s*자격|자격\s*요건|신청\s*자격|지원\s*자격|'
    r'지원\s*대상|모집\s*대상|신청\s*대상|응시\s*자격)(?:\s*요건)?'
    r'(?:[ \t]*[:|][ \n\t]*|[ \t]*\n[ \n\t]*)([^\n]{5,250})')
_CUT = re.compile(r'\s+(?:[○●□■※◆▶]|문의|연락처|담당자|[나-하]\.\s+|작성일|등록일|조회수|접수\s*(?:기간|방법)|신청\s*(?:기간|방법)|지원내용|\d{1,2}\.\s+[가-힣])')


_NON_QUALIFICATION = re.compile(
    r'^\d{1,2}[.)]\s*수행기관\s*자격\s*$|'
    r'(?:공통\s*(?:사항|요건)(?:\s*\(기준일[^)]{1,45}\))?|채용자격기준|공고\s*제\s*20\d\d\s*-\s*\d+호)\s*$|'
    r'기초금액|추정금액|관급자재|자격사항|도급자설치|참조|참고|붙임|별첨|첨부|문의|연락처|'
    r'모집인원|개찰|전산장애|○○|임기\s*:|@|\d{2,3}[- ]\d{3,4}[- ]\d{4}|'
    r'^(?:[가-하]\.)?\W*(?:아래|다음)(?:의)?\s*(?:입찰|자격|사항|요건|조건|각\s*호)'
)


def _normalize(text):
    if not isinstance(text, str):
        return ''
    return re.sub(r'[^\S\n]+', ' ', text[:_MAX_TEXT].replace('\0', '').translate(_TRANSLATE))


def _deadline_decision(text, posted):
    posted = posted.date() if isinstance(posted, datetime) else posted
    deadlines = {}
    for match in _LABEL.finditer(text):
        try:
            candidate = _deadline(text, match)
        except _ScheduleConflict:
            return {}, True
        except ValueError:
            continue
        if candidate:
            when, day_only, proof = candidate
            if not isinstance(posted, date) or when.date() >= posted:
                deadlines[(when, day_only)] = ' '.join(proof.split())
    precise = [key for key in deadlines if not key[1]]
    if len({stamp.date() for stamp, _ in deadlines}) > 1 or len(precise) > 1 or _CONDITIONAL.search(text):
        return {}, True
    if not deadlines:
        return {}, False
    chosen = precise[0] if precise else next(iter(deadlines))
    return dict(deadline=chosen[0], date_only=chosen[1], deadline_evidence=deadlines[chosen]), False


def deadline_ambiguous(text, posted=None):
    """서로 다른 마감일·시각 또는 조건부 마감이 있으면 다른 자료로 자동 확정하지 않는다."""
    return _deadline_decision(_normalize(text), posted)[1]


def corroborated_receipt(text, attachment):
    """같은 공고의 접수기간이 일치할 때만 본문 공모기간의 연도 오기를 분리한다."""
    when = attachment.get('deadline')
    if not when or attachment['date_only'] or not attachment['deadline_evidence'].startswith('접수기간'):
        return {}
    text = _normalize(text)
    # 시각이 없는 독립된 한 줄로, 다음 해를 썼지만 두 요일과 종료일이 접수 연도에 맞아야 한다.
    period = re.search(
        r'(?m)^[ -]*공모기간 *: *(20\d\d)\. *(\d{1,2})\. *(\d{1,2})\. *\(([월화수목금토일])\) *~ *'
        r'(\d{1,2})\. *(\d{1,2})\. *\(([월화수목금토일])\) *$', text)
    if not period or int(period[1]) != when.year + 1:
        return {}
    try:
        start = date(when.year, int(period[2]), int(period[3]))
    except ValueError:
        return {}
    if (start > when.date() or '월화수목금토일'[start.weekday()] != period[4]
            or (int(period[5]), int(period[6])) != (when.month, when.day)
            or '월화수목금토일'[when.weekday()] != period[7]):
        return {}
    body, conflict = _deadline_decision(text[:period.start()] + text[period.end():], None)
    if conflict or body.get('deadline') != when or body['date_only']:
        return {}

    # 시작일과 마감 시각도 모두 일치해야 한다. 날짜 뒤 마침표 및 시각 앞 쉼표는 무시한다.
    def window(evidence):
        return ''.join(evidence['deadline_evidence'].split()).replace('.(', '(').replace(',', '')

    return body if window(body) == window(attachment) else {}


def extract_evidence(text, posted=None):
    """읽은 원문에서 기한·예산이 하나로 좁혀질 때만 근거를 함께 반환한다."""
    return review_evidence(text, posted)[0]


def review_evidence(text, posted=None):
    """근거와 기한 충돌 여부를 한 번에 확인한다."""
    text = _normalize(text)
    result, ambiguous = _deadline_decision(text, posted)
    amounts = {}
    for match in _AMOUNT.finditer(text):
        before = text[max(0, match.start() - 12):match.start()].rstrip()
        if before.endswith(('전년도', '작년', '자부담', '보조')):
            continue
        after = text[match.end():match.end() + 110]
        # 단가·규격별 합계 또는 여러 기관의 예산이 나란히 있는 표는 총액의 근거가 아니다.
        if re.match(r'\s*(?:/|당|[~∼]|\([^)]{0,18}단가|(?:\([^)]{0,75}\)\s*)?[\d,]+\s*(?:천|만|백만|억)?원)', after):
            continue
        value = Decimal(match['number'].replace(',', '')) * _UNITS[match['unit']]
        if 0 < value < 10**16 and int(value) == value:
            amounts[int(value)] = ' '.join(match[0].split())[:140]
    if len(amounts) == 1:
        result['budget'], result['budget_evidence'] = next(iter(amounts.items()))
    # 직종별 표의 일부 행이나 항목 제목은 모든 직종에 적용되는 공통 자격이 아니다.
    if re.search(r'연번\s*직종\s*필수자격증\s*및\s*자격요건', text):
        return result, ambiguous
    eligible = {}
    for match in _ELIGIBLE.finditer(text):
        # 단순 줄바꿈은 PDF에서 양쪽 단의 문장이 뒤섞일 수 있어 짧은 항목 제목만 허용한다.
        if '\n' in match[0] and ':' not in match[0][:match.start(1) - match.start()]:
            prefix = text[max(0, match.start() - 40):match.start()].rsplit('\n', 1)[-1].strip()
            if len(prefix) > 14 or prefix.endswith(('따라', '자로', '대한', '경우', '및')):
                continue
        value = _CUT.split(match[1], maxsplit=1)[0].strip(' |')
        if len(value) >= 5 and not _NON_QUALIFICATION.search(value) and re.search('[가-힣]', value):
            # 구체적인 자격 요건을 회원구분·모집대상보다 우선한다.
            eligible.setdefault('자격' in match[0], value[:220])
    if eligible:
        result['eligibility'] = eligible[max(eligible)]
    return result, ambiguous


def has_overprinted_title(title, document):
    """PDF 표제의 모든 글자가 같은 횟수로 겹친 경우만 복원해 대조한다. 본문과 일시는 손대지 않는다."""
    if not title or not document or re.search(r'\[E\d{9}\]', title, re.I):
        return False

    def letters(value):
        return ''.join(char for char in value if char.isalnum()).casefold()

    expected = letters(title.strip().removeprefix('[기타]'))
    if len(expected) < 10 or len(re.findall('[가-힣]', expected)) < 6:
        return False
    lines = [s for s in document[:1600].splitlines() if s.strip()][:4]
    if lines and _MUNICIPAL_NUMBER.fullmatch(''.join(lines[0].split()).translate(_NUMBER_DASH)):
        lines.pop(0)
    heading = [letters(line) for line in lines]
    for copies in range(2, 17):
        decoded = []
        for line in heading:
            # 숫자까지 일정한 간격으로 검증한다. 단순 연속 중복 제거는 2022년 등을 훼손한다.
            single = line[::copies]
            if not line or len(line) % copies or ''.join(ch * copies for ch in single) != line:
                break
            decoded.append(single)
        if ''.join(decoded) in (expected, expected+'공고'):
            return True
    return False


def _compact(value):
    return ''.join(value.split()).translate(_NUMBER_DASH)


def _cover_text(document):
    text = _HWP_CONTROLS.sub('', document[:600].lstrip('\ufeff \t\r\n'))
    return _compact(text).translate(_TRANSLATE)


def document_mismatch(title, page_text, document, filename):
    """다른 파일이나 명시된 다른 번호가 확인될 때만 제목 대조보다 먼저 중단한다."""
    if not document or not page_text:
        return ''
    label = _compact(filename or '').translate(_TRANSLATE)
    page = _compact(page_text).translate(_TRANSLATE)
    actual = re.match(r'(.+?\.(?:hwpx?|pdf))(?=$|\(|\[|내려받기|다운로드)', label, re.I)
    if (actual and actual[1] not in page and ('첨부파일' in page or '다운로드' in page)
            and re.search(r'\.(?:hwpx?|pdf)\b', page_text, re.I)):
        return '선택한 파일명이 원문의 첨부 목록과 다름'
    header = _cover_text(document)
    blank = re.match(r'([가-힣]{2,24})공고(?:제)?20[0-9]{2}-호', header)
    if blank:
        if '재공고' in (title or '') and '재공고' not in label+header:
            return '첨부 표지 번호가 비었고 재공고 표기도 없음'
        # 원공고·재공고의 파일명과 기한이 같을 수 있다. 사업연도·정식 발급처도 없으면 보류한다.
        year = re.match(r'20\d\d년', _compact(title or ''))
        listed = _NUMBER_FIELD.findall(page_text)
        if (year and len(listed) == 1 and not header[blank.end():].startswith(year[0])
                and re.fullmatch(blank[1]+r'[시군구](?:공고|고시)제20\d\d-\d{1,6}호', _compact(listed[0]))):
            return '첨부 표지에 공고번호·사업연도·발급기관 전체 명칭이 없음'
    cover = re.match(r'[◉\[]?[가-힣]{2,36}(공고|고시)제(20[0-9]{2}-[0-9]{1,6})호', header)
    if cover and cover[1] == '공고':
        serials = set(re.findall(r'(?m)^공고번호\r?\n제(20[0-9]{2}-[0-9]{1,6})호\r?$', page_text))
        if len(serials) == 1 and _different_serial(next(iter(serials)), cover[2]):
            return '원문 번호와 첨부 표지 번호가 다름'
    return ''


def specification_matches(title, page_text, document, filename):
    """사전공개 대상 사업명과 제안요청서 표지를 대조한다. 입찰 기한의 근거가 아니다."""
    if not (title and page_text and document and filename):
        return False
    name = _compact(title)
    if not name.startswith('[사전규격공개]'):
        return False
    project = name.removeprefix('[사전규격공개]')
    page = _compact(page_text)
    label = _compact(filename)
    fields = re.findall(r'사업명[:：](.{6,130}?)(?:o|ㅇ|○)?공개기간', page)
    if (len(fields) != 1 or len(project) < 10 or '제안요청서' not in label or label not in page
            or '정식공고가아니' not in page or not any(_compact(line) == name for line in page_text.splitlines())):
        return False
    field = fields[0]
    if project not in (field, field+'사업', field+'제공사업'):
        return False
    cover = _cover_text(document)
    if ('제안요청서사업명'+field+'주관기관' in cover[:240]
            or '제안요청서위탁과제명'+field+'과제관리실무자' in cover[:240]):
        return True
    if project != field:
        return False
    if cover.startswith(('「'+project+'」제안요청서', project+'제안요청서')):
        return True
    # 감리·평가 용역은 괄호 안에 대상 사업만 두고 용역 종류를 표지 앞에 두기도 한다.
    listed = re.search(r'제안요청서\((.{8,130}?)\)(?=20\d\d[.년])', cover[:200])
    if not listed:
        return False
    if listed[1] == project:
        return True
    role = project.removeprefix(listed[1])
    return (role != project and role in {'위탁감리', '개인정보영향평가', '위탁감리및개인정보영향평가'}
            and cover[:listed.start()].endswith(role))


def _same_designation(name, page_text, document, filename):
    """목록의 ‘사업명에 대한 지정’과 표지의 ‘“사업명” 지정’만 연결한다."""
    project, _, action = name.rpartition('에대한')
    label = _compact(filename or '')
    if (len(project) < 8 or not re.fullmatch(r'[가-힣]{4,30}지정(?:재)?공고', action)
            or action+'문' not in label or label not in _compact(page_text)):
        return False
    cover = _cover_text(document)
    heading = _MUNICIPAL_NUMBER.match(cover)
    if not heading or not heading['code'].startswith('공고'):
        return False
    district = re.fullmatch(r'[가-힣]+(?:특별시|광역시|도)([가-힣]{1,8}구)', heading['issuer'])
    quoted = '“'+project+'”'+action
    if (not district or district[1] not in _compact(page_text) or district[1]+'청장' not in cover
            or not cover[heading.end():].startswith(quoted) or '공고명:'+quoted not in cover
            or _MUNICIPAL_NUMBER.search(cover, heading.end())
            or not any(_compact(line) == name for line in page_text.splitlines())):
        return False
    # 같은 현장이라도 재공고 시점에 점검비와 접수 기한이 모두 달라질 수 있다.
    amount = re.compile(r'계상금액[:：]([0-9,]+)원')
    expected = amount.findall(_compact(page_text))
    return (len(expected) == 1 and expected == amount.findall(_compact(document))
            and _same_posted_day(page_text, document))


def _same_signed_resource(number, name, page_text, document, filename):
    """번호와 구분이 분리된 관보에서 서명·게시일과 고유 사업명 또는 등록표를 대조한다."""
    pairs = _SPLIT_NUMBER.findall(page_text)
    if len(pairs) != 1 or not filename or not name:
        return False
    code, kind = pairs[0]
    if number and _compact(str(number)) != code:
        return False
    body = _compact(document).removeprefix('◉')
    heading = _MUNICIPAL_NUMBER.match(body)
    if (not heading or heading['code'] != kind+'제'+code+'호'
            or _MUNICIPAL_NUMBER.search(body[:500], heading.end())):
        return False
    label = _compact(filename)
    page = _compact(page_text)
    article, mark, _ = page.partition('제목'+name+'내용')[2].partition('게재일자')
    posted = re.findall(r'게재일자(20\d\d)-(\d\d)-(\d\d)', page)
    if not mark or not article or len(posted) != 1 or label not in page:
        return False
    year, month, day = map(int, posted[0])
    issuer = heading['issuer']
    signature = issuer+('지사' if issuer.endswith('도') else '장')
    published = f'{year}년{month}월{day}일'+signature
    if kind == '고시':
        # 본문 전체가 같거나, 표지·발급자·허가번호와 사업 대상까지 같은 경우만 인정한다.
        clean = article.removesuffix('붙임고시문1부.끝.')
        if body == clean.removeprefix('◉') and published in body and len(clean) >= 100:
            return True
        permit = re.fullmatch(r'고시문\[(20\d\d-\d+호),(.{3,44})\]\.hwpx?', label)
        if not permit or not name.endswith('['+permit[2]+']'):
            return False
        title = name.removesuffix('['+permit[2]+']')
        return (len(clean) >= 50 and body.startswith(heading[0]+title+clean+published)
                and '허가번호:제'+permit[1] in body and '성명:'+permit[2]+'대표' in body.replace('㈜','(주)'))
    if '기간제' in name and '채용' in name:
        return _same_hiring_post(name, label, article, body, heading, published, page_text, document)
    opening, signed, details = body.partition(signature)
    if not signed or len(opening) > 700:
        return False
    # 관보 결재일이 게시일에 앞서기도 한다. 서명 연월만 적힌 경우엔 공사명과 세부 현장까지 요구한다.
    project = re.search(r'허가공고(?:\[(.{6,100})\]|\((.{6,100})\))$', name)
    if project:
        subject = project[1] or project[2]
        stamped = re.search(r'(20\d\d)년(\d{1,2})월(\d{0,2})일$', opening)
        if not stamped:
            return False
        try:
            if stamped[3]:
                if date(*map(int, stamped.groups())) > date(year, month, day):
                    return False
            elif (int(stamped[1]), int(stamped[2])) != (year, month) or not re.search(r'\(.+\)$', subject):
                return False
        except ValueError:
            return False
        return (name == article and label.startswith('도로공사시행허가내용공고문.')
                and '도로공사시행허가내용공고' in opening
                and re.findall(r'공사의종류(.{6,100}?)사업시행자', details) == [subject])
    subject = re.search(r'공고\((.{4,80})\)$', name)
    return bool(subject and subject[1] in label and subject[1] in article and published in body
                and article.startswith('등록번호') and len(article) >= 40 and article == details)


def _same_hiring_post(name, label, article, body, heading, published, page_text, document):
    # 표지에서 직무만 생략된 경우, 원문 채용분야와 문서의 인원표 양쪽에서 같은 직무를 확인한다.
    job = re.fullmatch(r'(20\d\d년(?:제\d+회)?)([가-힣]{4,36})(기간제(?:노동|근로)자)\(([가-힣]{2,20})\)채용(재?공고)', name)
    if not job:
        return False
    period, office, role, duty, round_name = job.groups()
    issuer = heading['issuer']
    if (not re.search(r'근무기간(?:'+role+r'\()?'+duty+r'\)?[1-9]\d*명', body[:500])
            or not re.search(r'채용분야:[가-힣()]{0,20}'+duty+r'(?=[○\d])', article)):
        return False
    if round_name == '재공고':
        return (published in body and issuer.endswith(office) and '근무장소:'+issuer in article
                and label.startswith(issuer+role) and '재공고' in label
                and body.startswith(heading[0]+period+issuer+role+'채용공고')
                and _same_timed_deadline(page_text, document))
    return (label.rsplit('.', 1)[0] == name and office.startswith(issuer)
            and body.startswith(heading[0]+office+role+'채용공고'+period+office+duty+role)
            and issuer+'지사' in body[:260])


def _same_bid_subject(subject, document):
    # 견적서의 첫 항목 전체를 확인한다. '1차', '2구역' 등 끝부분이 달라도 별개 공고다.
    items = re.findall(r'가\.(?:입찰)?건명[:：](.{8,150}?)나\.', _compact(document[:2000]))
    return items == [subject]


def _numbered_bid_title(title, page_text, document, first, header):
    """목록에 번호가 없는 경우 제목의 사업명과 발급기관, 상세 번호, 파일명, 첨부 건명을 모두 확인한다."""
    bracket = re.fullmatch(r'소액수의견적제출안내공고\[(.{12,150})\]', title)
    heading = _BID_HEAD.match(first)
    if not bracket or not heading:
        return None
    if re.search(r'(?:공고|고시)제20[0-9]{2}-[0-9]+호', header[heading.end():]):
        return False
    subject = bracket[1]
    lines = {_compact(line) for line in page_text.splitlines()}
    label = '[공고제'+heading[2]+'호]'+subject
    return (title in lines and heading[1] in subject and '○건명:'+subject in lines
            and set(_SPLIT_NUMBER.findall(page_text)) == {(heading[2], '공고')}
            and any(label+ext in lines for ext in ('.hwp', '.hwpx', '.pdf'))
            and _same_bid_subject(subject, document))


def _matches_quote_intro(title, page_text, document, suffix):
    # 목록의 말줄임표는 상세 제목과 문서 안의 '입찰건명'을 온전히 대조할 때만 허용한다.
    lines = {_compact(line) for line in page_text.splitlines()}
    names = {s.removeprefix('가.입찰건명:') for s in lines if s.startswith('가.입찰건명:')}
    if len(names) != 1:
        return False
    subject = names.pop()
    full = subject + suffix
    truncated = title.endswith('...') and full.startswith(title[:-3]) and len(title[:-3]) >= len(subject)
    if not _same_bid_subject(subject, document):
        return False
    if full in lines and (title == full or truncated):
        return True
    # 표지만 '긴급'인 경우 건명과 번호 외에 기초금액, 입찰 마감 시각까지 대조한다.
    if not full.endswith('(긴급)') or title != full.removesuffix('(긴급)') or title not in lines:
        return False
    return _same_timed_deadline(page_text, document, require_budget=True)


def _same_timed_deadline(page_text, document, *, require_budget=False):
    page, ambiguous_page = review_evidence(page_text)
    doc, ambiguous_doc = review_evidence(document)
    return bool(not ambiguous_page and not ambiguous_doc
                and page.get('deadline') and page['deadline'] == doc.get('deadline')
                and not page['date_only'] and not doc['date_only']
                and (not require_budget or page.get('budget') and page['budget'] == doc.get('budget')))


def _same_dong(listing, heading, name, page_text, header):
    # 대림3동/대림제3동처럼 기관 안의 마지막 동 번호만 표기가 달라질 수 있다.
    if listing['code'] != heading['code'] or not listing['issuer'].endswith('동'):
        return False
    departments = re.findall(r'(?m)^담당부서\r?\n([가-힣]{1,10})([1-9][0-9]?동)\r?$', page_text)
    if len(departments) != 1:
        return False
    district, ordinal = departments[0]
    short, full = district + ordinal, district + '제' + ordinal
    return (listing['issuer'].endswith(short) and listing['issuer'].removesuffix(short)+full == heading['issuer']
            and name.startswith(short) and len(name) >= len(short)+8
            and '제목'+name+'담당부서'+short in _compact(page_text)
            and header[heading.end():].startswith((full+name[len(short):]+'『', full+name[len(short):]+'「'))
            and not _MUNICIPAL_NUMBER.search(header, heading.end()))


def _matches_named_cover(name, page_text, document, filename):
    """목록에 공고번호가 없는 경우 표제와 첨부 파일명, 본문의 별도 근거를 함께 대조한다."""
    label = _compact(filename or '')
    if '지원사업' in name and label and _same_grant_notice(name, page_text, document, label):
        return True
    if label.startswith('붙임1.') and name.endswith('신규과제모집공고'):
        subject = name.removesuffix('신규과제모집공고')+'과제모집공고'
        cover = _compact(document[:500])
        page = _compact(page_text)
        issuer = re.match(r'[가-힣]{3,20}부공고제20[0-9]{2}-[0-9]{1,6}호', cover)
        # 모집공고 승인 공문이나 같은 사업의 다른 회차를 선택하지 않는다.
        return bool(issuer and len(cover) >= 180 and cover[issuer.end():].startswith(subject+'(')
                    and label.startswith('붙임1.'+subject+'문.hwpx') and label in page
                    and any(_compact(line) == name for line in page_text.splitlines())
                    and '내용'+cover[:180] in page)
    if not (label.startswith('붙임1.'+name+'1부.pdf') and name.endswith('참여기업모집공고')):
        return False
    # 양쪽 단이 교대로 추출되는 PDF. 앞 5행에서 열 제목만 제외하고 완전한 사업명을 복원한다.
    lines = [_compact(line) for line in document[:500].splitlines()[:5]]
    if (len(lines) != 5 or not re.fullmatch(r'\(재\)[가-힣]+공고제20[0-9]{2}-[0-9]{1,6}호', lines[0])
            or lines[1] != 'Ⅱ지원내용' or lines[3] != '□지원내용'):
        return False
    full = (lines[2]+lines[4]).removeprefix('「').replace('」', '', 1)
    return (name == full and '사업명'+name+'접수기간' in _compact(page_text)
            and label in _compact(page_text) and _same_timed_deadline(page_text, document))


def _same_grant_notice(name, page_text, document, label):
    """수정·마감 표기가 목록에만 붙은 지원사업은 상세에 게시된 도입부와 표지를 대조한다."""
    revised = re.fullmatch(r'(20[0-9]{2}년.{6,90}지원사업)공고\(수정\)', name)
    dated = re.fullmatch(r'(20[0-9]{2})년(.{6,90}지원사업)(참여기업모집공고|창업기업모집공고\([1-9]\d?차\))'
                         r'\(~(\d{1,2})\.(\d{1,2})\.?\(([월화수목금토일])\)\)', name)
    if not revised and not dated:
        return False
    cover = _compact(document[:600])
    issuer = re.match(r'([가-힣]{3,20}(?:진흥원|부))공고제(20[0-9]{2}-[0-9]{1,6})호', cover)
    page = _compact(page_text)
    if (not issuer or label not in page or not any(_compact(line) == name for line in page_text.splitlines())
            or re.findall(r'공고제20[0-9]{2}-[0-9]{1,6}호', cover) != ['공고제'+issuer[2]+'호']):
        return False
    if revised:
        # 첨부명에 수정이 표시되고 공고번호와 장관 서명까지 게시문과 동일해야 한다.
        signature = issuer[1]+'장관'
        intro, signed, _ = cover.partition(signature)
        return (issuer[1].endswith('부') and _NUMBER_FIELD.findall(page_text) == [issuer[2]]
                and label.startswith(revised[1]+'모집공고(수정).hwpx')
                and cover[issuer.end():].startswith(revised[1]+'공고') and len(intro) >= 70
                and bool(signed) and intro+signature in page)
    year, project, kind, month, day, weekday = dated.groups()
    if not issuer[1].endswith('진흥원') or not issuer[2].startswith(year+'-'):
        return False
    required_time = None
    if kind.startswith('창업기업'):
        # 파일명 [2026-86]과 표지 2026-086은 같은 번호다. 차수와 발급자 서명까지 비교한다.
        serial = re.match(r'\[(20[0-9]{2}-[0-9]{1,6})\]', label)
        expected = year+'년'+project.replace('및', '·')+kind
        intro, signed, _ = cover[issuer.end():].partition(issuer[1]+'장')
        if (not serial or _different_serial(serial[1], issuer[2]) or project.count('및') != 1
                or not label[serial.end():].startswith(name.partition('(~')[0]+'.pdf')
                or len(intro) < 70 or not intro.startswith(expected) or not signed or intro+signed not in page):
            return False
        official, ambiguous = review_evidence(page_text)
        required_time = official.get('deadline')
        if ambiguous or official.get('date_only') or not required_time:
            return False
    else:
        intro = page.rpartition(label)[2]
        expected = year+'년도「'+project+'」지원기업모집공고'
        if (not label.startswith(name.partition('(~')[0]+'.hwpx') or len(intro) < 70
                or not cover.startswith(intro) or not cover[issuer.end():].startswith(expected)
                or issuer[1]+'장' not in cover[len(intro):]):
            return False
    evidence, conflict = review_evidence(document)
    when = evidence.get('deadline')
    return bool(when and not conflict and not evidence['date_only']
                and (not required_time or when == required_time)
                and (when.year, when.month, when.day) == (int(year), int(month), int(day))
                and '월화수목금토일'[when.weekday()] == weekday)


def _same_local_purchase(listing, name, page_text, document, filename, header):
    """구청 공동구매의 그림 정보 뒤 약칭·번호와 계약기간, 모집 시각을 교차 확인한다."""
    project = re.fullmatch(r'(20[0-9]{2})년(([가-힣]{2,10}구).{8,90}구매)\(공동구매\)업체모집공고', name)
    logo = re.match(r'그림입니다\.원본그림의이름:.{1,72}\.bmp원본그림의크기:가로\d{1,5}pixel,세로\d{1,5}pixel', header)
    if not project or not logo or not filename:
        return False
    year, subject, district = project.groups()
    cover = header[logo.end():]
    prefix = district+listing['code']+subject+'에따른납품업체모집공고'
    lines = {_compact(line) for line in page_text.splitlines()}
    label = _compact(filename)
    if (not listing['issuer'].endswith(district) or not cover.startswith(prefix) or district+'청장' not in cover
            or _MUNICIPAL_NUMBER.search(cover, len(prefix)) or name not in lines
            or label not in lines or label != '(공고문)'+subject+'.hwpx'):
        return False
    term = re.compile(r'계약기간:('+year+r'\.\d{1,2}\.\d{1,2}\.~20\d{2}\.\d{1,2}\.\d{1,2}\.)')
    periods = term.findall(_compact(page_text).translate(_TRANSLATE))
    return (len(periods) == 1 and term.findall(_compact(document).translate(_TRANSLATE)) == periods
            and _same_timed_deadline(page_text, document))


def _same_subproject(name, page_text, document, filename, header):
    # 같은 기간에 동시 모집하는 일자리는 공통 사업명만으로 구분할 수 없다.
    cover = re.match(r'「(20[0-9]{2}년[상하]반기[가-힣]{4,28}일자리)」참여자모집공고', header)
    if not cover or not filename or _MUNICIPAL_NUMBER.search(header):
        return False
    project = cover[1]
    jobs = re.findall(r'세부사업명:(.{8,60}?)3\.사업기간:', header)
    if len(jobs) != 1:
        return False
    job = jobs[0]
    title = project+'('+job+')참여자모집공고'
    truncated = name.endswith('...') and title.startswith(name[:-3]) and len(name[:-3]) >= title.index(')')+1
    label = _compact(filename)
    lines = {_compact(line) for line in page_text.splitlines()}
    if (not (title == name or truncated) or title not in lines or '2.세부사업명:'+job not in lines
            or label not in lines or label != project+'사업참여자모집공고('+job+').hwpx'):
        return False
    return _same_posted_day(page_text, document)


def _same_posted_day(page_text, document):
    page, page_conflict = review_evidence(page_text)
    doc, doc_conflict = review_evidence(document)
    return bool(not page_conflict and not doc_conflict and page.get('date_only') and doc.get('deadline')
                and page['deadline'].date() == doc['deadline'].date())


def _same_local_hiring(listing, heading, name, page_text, document, filename, header):
    # 표지에 시·군명이 빠졌다면 본문의 근무 기관 전체와 채용 분야를 확인한다.
    district = heading['issuer']
    title = re.fullmatch(r'(20[0-9]{2}년[상하]반기)([가-힣]{2,12}[읍면동])기간제근로자\[([가-힣]{2,16}분야)\]채용공고', name)
    if not title or district != title[2] or not filename:
        return False
    period, _, role = title.groups()
    label = _compact(filename)
    lines = {_compact(line) for line in page_text.splitlines()}
    cover = period+'기간제근로자채용공고['+role+']'+listing['issuer']+'에서근무할기간제근로자('+role+')'
    return (name in lines and '담당부서'+district+'첨부파일' in _compact(page_text)
            and label in lines and label == period+'기간제근로자['+role+']채용공고문('+district+').hwpx'
            and header[heading.end():].startswith(cover) and district+'장' in header
            and not _MUNICIPAL_NUMBER.search(header, heading.end()) and _same_posted_day(page_text, document))


def _same_embedded_notice(expected, name, page_text, document, heading):
    # 같은 제목이 반복되는 고시는 기관·번호·구분과 상세 '내용' 전체가 공백 외에 동일해야 한다.
    if (_SPLIT_NUMBER.findall(page_text) != [(expected, '고시')]
            or heading['code'] != '고시제'+expected+'호'):
        return False
    body = _compact(document)
    if len(body) < 100 or _MUNICIPAL_NUMBER.search(body, 1+heading.end()):
        return False
    page = _compact(page_text)
    marker = '제목'+name+'내용'
    if page.count(marker) != 1:
        return False
    content, end, _ = page.partition(marker)[2].partition('게재일자')
    content = content.removesuffix('붙임고시문1부.끝.')
    if not end or len(content) < 100:
        return False
    if content == body:
        return True
    # 상세 화면이 표지를 생략했다면 사업명과 발급자 서명까지 다시 확인한다.
    subject = body[1+heading.end():].partition('「')[0]
    return (len(subject) >= 10 and name.startswith(subject) and heading['issuer']+'지사' in content
            and body == '◉'+heading[0]+subject+content)


def _same_prior_notice(body, listing, page_text):
    """같은 문장으로 인용된 상급기관의 과거 고시만 현 공고번호 충돌에서 제외한다."""
    cited = _MUNICIPAL_NUMBER.match(body)
    if (not cited or not cited['code'].startswith('고시') or not listing['issuer'].startswith(cited['issuer'])
            or listing['issuer'] == cited['issuer'] or cited['code'][3:7] >= listing['code'][3:7]):
        return False
    date_phrase = re.match(r'\(([0-9]{4})\.\d{1,2}\.\d{1,2}\.\)로', body[cited.end():])
    return (date_phrase is not None and date_phrase[1] == cited['code'][3:7] and len(body) >= 60
            and body[:60] in _compact(page_text) and not _MUNICIPAL_NUMBER.search(body, cited.end()))


def _same_lot(lot, lines, label, number, body):
    # PDF의 표지 번호가 비어 있을 수 있다. 공구와 발주처를 목록, 실제 파일, 본문 모두에서 확인한다.
    purpose, job, section = lot.groups()
    agencies = {s.removeprefix('나.발주처:') for s in lines if s.startswith('나.발주처:')}
    if len(agencies) != 1:
        return False
    agency = agencies.pop()
    heading = '1.공고명:『'+job+'』'+purpose
    project = '가.사업명:'+job
    fields = project+'나.발주처:'+agency
    covers = tuple(agency+'공고제'+code+'호-'+job+'-'+purpose for code in ('', number))
    sections = set(re.findall(r'[0-9]+공구', body))
    return (len(agency) >= 5 and sections == {section} and label.startswith('건설공사'+purpose+'문('+section+').')
            and all(code == number for code in re.findall(r'공고제(20[0-9]{2}-[0-9]{1,6})호', body[:500]))
            and heading in lines and project in lines and body.startswith(covers)
            and heading+'2.' in body and (fields+'다.' in body or body.endswith(fields)))


_SERVICE_NOTICE = re.compile(r'(?<!\S)((?:[가-힣]{2,8}[시도]\s+)?[가-힣]{3,25})\s*공고\s*제\s*'
                             r'(20[0-9]{2}-[0-9]{1,6})(?:\s*호|\s+(?=20[0-9]{2}년))')


def _different_serial(left, right):
    return left[:5] != right[:5] or int(left[5:]) != int(right[5:])


def board_numbers(page_text, document, number=None, site=''):
    """같은 발급기관·구분의 단일 표지 번호만 비교한다. 본문 중 인용은 제외한다."""
    if site and '고시/공고' in page_text:
        # 도청이 다른 시·군 공고를 재게시할 수 있다. 발급처·구분이 일치할 때만 번호를 비교한다.
        pairs = _SPLIT_NUMBER.findall(page_text)
        cover = _cover_text(document).removeprefix('◉')
        heading = _MUNICIPAL_NUMBER.match(cover)
        if (len(pairs) == 1 and heading and heading['issuer'] == _compact(site)
                and heading['code'][:2] == pairs[0][1]
                and not _MUNICIPAL_NUMBER.search(cover, heading.end())):
            return pairs[0][0], heading['code'][3:-1]
    if isinstance(number, str) and number:
        expected = _compact(number)
        listing = _MUNICIPAL_NUMBER.fullmatch(expected)
        if listing and [_compact(s) for s in _NUMBER_FIELD.findall(page_text)] == [expected]:
            intro = _HWP_CONTROLS.sub('', document[:350].lstrip('\ufeff \t\r\n'))
            cover = _FORM_HEADER.sub('', _compact(intro))
            heading = _MUNICIPAL_NUMBER.match(cover)
            if (heading and not _MUNICIPAL_NUMBER.search(cover, heading.end())
                    and heading['issuer'] == listing['issuer']
                    and heading['code'][:2] == listing['code'][:2]):
                return listing['code'][3:-1], heading['code'][3:-1]
    header = _SERVICE_NOTICE.match(document.lstrip('\ufeff \t\r\n')[:140])
    if not header or _SERVICE_NOTICE.search(document.lstrip('\ufeff \t\r\n')[:350], header.end()):
        return None
    codes = re.findall(r'(?m)^고시공고번호\r?\n(20[0-9]{2}-[0-9]{1,6})\r?$', page_text)
    agencies = re.findall(r'(?m)^부서명\r?\n([^\r\n]+)', page_text)
    if len(codes) == len(agencies) == 1 and ' '+header[1]+' ' in ' '+agencies[0]+' ':
        return codes[0], header[2]


def board_number_conflict(codes):
    return bool(codes and _different_serial(*codes))


def conflicting_board_number(page_text, document):
    return board_number_conflict(board_numbers(page_text, document))


def _same_service_bid(project, lines, label, number, page_text, document):
    # 표지 앞에 청렴계약 안내가 길게 붙거나 '호' 없이 번호 다음 줄에 사업연도가 나오는 양식.
    notices = _SERVICE_NOTICE.findall(document[:1800])
    departments = re.findall(r'(?m)^부서명\r?\n([^\r\n]+)', page_text)
    if len(notices) != 1 or len(departments) != 1 or project not in label:
        return False
    agency, code = notices[0]
    # 같은 연도 1호와 01호는 숫자만 비교한다. 담당기관, 사업명과 금액은 각각 일치해야 한다.
    if (_different_serial(code, number)
            or ' '+agency+' ' not in ' '+departments[0]+' '):
        return False
    body = _compact(document[:3000])
    subjects = re.findall(r'가\.(?:공고|용역)명:(.{10,150}?)나\.', body)
    if len(subjects) != 1:
        return False
    subject = subjects[0]
    year_title = subject.replace('년', '년도', 1)
    descriptions = {'1.용역명:'+subject, '가.용역명:'+year_title, '가.입찰명:'+year_title+'위탁업체선정'}
    if project != subject.replace('현업부서', '') and project != subject:
        return False
    amounts = re.findall(r'기초금액:금([0-9,]+)원', body)
    return (bool(descriptions & lines) and len(amounts) == 1
            and re.findall(r'기초금액:금([0-9,]+)원', _compact(page_text)) == amounts)


def _match_structured_title(name, page_text, document, filename, header):
    lot = _LOT_TITLE.fullmatch(name)
    service = _SERVICE_TITLE.fullmatch(name)
    quote = _QUOTE_TITLE.fullmatch(name)
    budget = _BUDGET_TITLE.fullmatch(name)
    if not (lot or service or budget or quote):
        return None
    lines = {_compact(line) for line in page_text.splitlines()}
    label = _compact(filename or '')
    if name not in lines or not label or label not in lines:
        return False
    if budget:
        year, project = budget.groups()
        issuer = re.match(r'([가-힣]{3,20}경제진흥원)제'+year+r'-[0-9]{1,6}호', header)
        body = _compact(document)
        base = year+'년'+project+'참가기업모집공고'
        return bool(issuer and label.rsplit('.', 1)[0] in (base, base.replace('참가지원사업','지원사업'))
                    and header[issuer.end():].startswith(project+'참가기업모집공고')
                    and issuer[1]+'장' in body and '사업명:'+year+'년'+project+'○' in body
                    and re.search(r'모집기간:.{0,40}~예산소진시까지', body))
    numbers = set(_NUMBER_FIELD.findall(page_text))
    if len(numbers) != 1:
        return False
    code = _compact(numbers.pop())
    if not re.fullmatch(r'20[0-9]{2}-[0-9]{1,6}', code):
        return False
    if lot:
        return _same_lot(lot, lines, label, code, _compact(document))
    if quote:
        # 공고문.hwpx처럼 파일명에 사업명이 없으면 표지·번호 다음 제목·발주기관·금액을 모두 요구한다.
        project = quote[1]
        body = _compact(document[:4000])
        kind = '2인이상견적제출안내공고'
        agencies = re.findall(r'바\.수요기관:([가-힣]{5,28})사\.', body)
        amounts = re.findall(r'기초금액:금([0-9,]+)원', body)
        return (len(agencies) == len(amounts) == 1
                and '부서명'+agencies[0] in _compact(page_text)
                and kind+'['+project+']' in header and '1)사업명:'+project in lines
                and agencies[0]+'공고제'+code+'호'+project+kind in body
                and re.findall(r'공고제(20[0-9]{2}-[0-9]{1,6})호', body) == [code]
                and re.findall(r'기초금액:금([0-9,]+)원', _compact(page_text)) == amounts)
    return _same_service_bid(service[1], lines, label, code, page_text, document)


def _nia_offer(name, page_text, document):
    # NIA는 재공고 때도 기관번호를 유지한다. 원공고와 재공고의 나라장터 번호·차수 순서까지 대조한다.
    # 단일 번호를 쓰는 재공고 HWP는 표지와 입찰명~계약기간 전부를 공식 공고와 대조한다.
    if name.startswith('[입찰공고](재공고)'):
        subject = name.removeprefix('[입찰공고](재공고)')
        cover = _compact(document[:2400])
        page = _compact(page_text[:3600])
        header = re.match(r'한국지능정보사회진흥원NIA20[0-9]{2}-[0-9]{1,6}호G2B공고번호'
                          r'R[0-9]{2}BK[0-9]{8}-[0-9]{3}입찰공고문\(재공고\)', cover)
        field = '1.입찰에부치는사항○입찰명:' + subject + '○계약기간:'
        if header and len(subject) >= 10 and field in cover:
            fields = re.match(r'[^○]{1,120}○사업예산:[0-9,]+원[^○]{0,60}○입찰방법:',
                              cover[cover.index(field) + len(field):])
            return (fields is not None and cover[:cover.index(field) + len(field) + fields.end()] in page
                    and len(re.findall(r'R[0-9]{2}BK[0-9]{8}-[0-9]{3}', document)) == 1
                    and len(re.findall(r'R[0-9]{2}BK[0-9]{8}-[0-9]{3}', page_text)) == 1)
        return None
    bid = re.fullmatch(r'\[입찰공고(_재공고)?\](.{8,180})', unescape(name))
    if not bid or not document.startswith('한국지능정보사회진흥원 NIA'):
        return None
    issuer = r'한국지능정보사회진흥원 NIA20[0-9]{2}-[0-9]{1,6}호'
    agency = re.match(issuer, document)
    if not agency or re.findall(issuer, page_text) != [agency[0]]:
        return False
    sequence = r'R[0-9]{2}BK[0-9]{8}-[0-9]{3}'
    numbers = re.findall(sequence, page_text)
    if (len(numbers) != (2 if bid[1] else 1) or numbers != re.findall(sequence, document)
            or len(set(numbers)) != len(numbers)):
        return False
    cover = _compact(document[:450])
    if ('입찰공고문(재공고)' in cover) != bool(bid[1]):
        return False
    reference = 'G2B공고번호' + '(1차),'.join(numbers)
    for text in (page_text, document):
        titles = re.findall(r'(?m)^○ 입 찰 명\s*:\s*([^\r\n]+)', text)
        if len(titles) != 1 or _compact(titles[0]) != bid[2] or reference not in _compact(text[:1900]):
            return False
    return True


def _jeonbuk_facility(name, expected, page_text, header):
    """목록은 시·마을을 뒤에 넣고 고시 표지는 읍면까지 앞에 넣는 양식이다."""
    parts = re.fullmatch(r'소규모공공하수처리시설폐지인가고시\(([가-힣]{2,6}[시군])([가-힣]{2,8})\)', name)
    if not parts:
        return None
    issuer = '전북특별자치도고시'
    notice = issuer + '제' + expected + '호'
    region = re.match(re.escape(notice + parts[1]) + r'([가-힣]{1,6}[읍면동])' + re.escape(parts[2]), header)
    if not region:
        return False
    subject = region[0][len(notice):] + '소규모공공하수처리시설'
    intro = '하수도법」제11조제4항에의거' + subject + '에대해아래와같이폐지인가하고'
    article = _compact(page_text)
    return (name in article and _SPLIT_NUMBER.findall(page_text) == [(expected, '고시')]
            and issuer + expected + '호「' + intro in article
            and header.startswith(notice + subject + '폐지인가고시｢' + intro.replace('」', '｣'))
            and '전북특별자치도지사' in header and '전북특별자치도지사' in article)


def match_document_number(number, page_text, document, *, title='', filename=''):
    """True는 세 곳의 공고번호 일치, False는 충돌, None은 번호로 대조할 수 없는 경우다."""
    if not page_text or not document:
        return None

    # 첨부의 본문 인용·관련 규정에 등장하는 번호는 대조 근거가 아니다.
    header = _HWP_CONTROLS.sub('', document[:350].lstrip('\ufeff \t\r\n'))
    first = _FORM_HEADER.sub('', _compact(header.partition('\n')[0]))
    header = _FORM_HEADER.sub('', _compact(header))
    name = _compact(title or '')
    if '고시/공고' in page_text and _same_signed_resource(number, name, page_text, document, filename):
        return True
    if not number and title:
        if '에대한' in name and _same_designation(name, page_text, document, filename):
            return True
        if name.startswith('[입찰공고'):
            matched = _nia_offer(name, page_text, document)
            if matched is not None:
                return matched
        if _matches_named_cover(name, page_text, document, filename):
            return True
        structured = _match_structured_title(name, page_text, document, filename, header)
        if structured is not None:
            return structured
        if name.startswith('소액수의견적제출안내공고['):
            return _numbered_bid_title(name, page_text, document, first, header)
        # 도시공사 공고는 목록 제목에 들어간 번호와 원문의 전체 제목을 먼저 검증한다.
        company = _CORPORATE_NUMBER.match(name)
        if not company or company.end() == len(name) or not _CORPORATE_NUMBER.match(first):
            return None
        if not any(_compact(line) == name for line in page_text.splitlines()):
            return None
        return all(other[0] == company[0] for other in _CORPORATE_NUMBER.finditer(header))
    if not isinstance(number, str) or not number:
        return None
    expected = _compact(number)
    listing = _MUNICIPAL_NUMBER.fullmatch(expected)
    if not listing and not re.fullmatch(r'20[0-9]{2}-[0-9]{1,6}', expected):
        return None
    if not listing and header.startswith('전북특별자치도고시제'):
        facility = _jeonbuk_facility(name, expected, page_text, header)
        if facility is not None:
            return facility
    fields = {_compact(s) for s in _NUMBER_FIELD.findall(page_text)}
    fields = {s for s in fields if _MUNICIPAL_NUMBER.fullmatch(s)}
    if listing and not fields:
        return None
    if listing and fields != {expected}:
        return False
    if not listing and name and first.startswith('◉'):
        heading = _MUNICIPAL_NUMBER.match(first[1:])
        if heading and heading['code'].startswith('고시'):
            return not fields and _same_embedded_notice(expected, name, page_text, document, heading)
    if listing and first.startswith('[') and ']' in first and _MUNICIPAL_NUMBER.fullmatch(first[1:].partition(']')[0]):
        first, header = first[1:], header[1:]
    if first.startswith('공고' + expected):
        first = first[2:]
        header = header[2:]
    intro = _QUOTE_INTRO.match(first) if listing else None
    if intro:
        first, header = first[intro.end():], header[intro.end():]
        if not first.startswith(expected) or not _matches_quote_intro(name, page_text, document, intro[1]):
            return False
    heading = _MUNICIPAL_NUMBER.match(first)
    if not heading:
        if listing and name.endswith('(공동구매)업체모집공고') and header.startswith('그림입니다.'):
            return _same_local_purchase(listing, name, page_text, document, filename, header)
        if listing and name and _same_subproject(name, page_text, document, filename, header):
            return True
        return None
    if not listing:
        # 인천은 번호와 구분을 따로 표시한다. 기관 이름까지 발급자 서명 한 줄로 확인한다.
        pairs = set(_SPLIT_NUMBER.findall(page_text))
        if not pairs:
            return None
        if len(pairs) != 1 or (fields and fields != {heading[0]}):
            return False
        code, kind = next(iter(pairs))
        if code != expected or kind+'제'+code+'호' != heading['code']:
            return False
        if not any(_compact(line) == heading['issuer']+'장' for line in page_text.splitlines()):
            return None
        expected = heading[0]
    elif heading[0] != expected:
        if _same_dong(listing, heading, name, page_text, header):
            return True
        # 예: 기장군/부산광역시 기장군. 약칭만으로 일치 판정을 내리지 않고 제목 확인으로 넘긴다.
        short, full = sorted((listing['issuer'], heading['issuer']), key=len)
        if listing['code'] == heading['code'] and (
                full.startswith(short) or re.fullmatch(r'[가-힣]+[시도군구]' + re.escape(short), full)):
            # 제주시 번호를 제주특별자치도 제주시로 길게 표기하는 경우처럼
            # 기관을 제외한 제목 전체와 법령 인용 시작점을 함께 확인한다.
            subject = name.removeprefix(short)
            if (heading['issuer'] == full and short.endswith('시')
                    and full == short[:-1]+'특별자치도'+short and name.startswith(short)
                    and len(subject) >= 6 and any(_compact(s) == name for s in page_text.splitlines())
                    and first[heading.end():].startswith((subject+'『', subject+'「'))
                    and not _MUNICIPAL_NUMBER.search(header, heading.end())):
                return True
            if (heading['issuer'] == short and full.endswith(short)
                    and _same_local_hiring(listing, heading, name, page_text, document, filename, header)):
                return True
            return None
        return False
    tail = header[heading.end():]
    if (listing and name and tail.startswith(name) and any(_compact(s) == name for s in page_text.splitlines())
            and _same_prior_notice(tail[len(name):], listing, page_text)):
        return True
    # 한 고시에 여러 장의 동일 서식을 붙이는 경우가 있다. 다른 번호가 하나라도 있으면 보류한다.
    return all(other[0] == expected for other in _MUNICIPAL_NUMBER.finditer(header, heading.end()))


def _is_hwpx(content):
    # ZIP 컨테이너는 한글 본문이 있는지, 모든 항목의 크기와 압축 배율을 먼저 제한한다.
    try:
        with ZipFile(BytesIO(content)) as doc:
            entries = doc.infolist()
            if len(entries) > 512 or sum(i.file_size for i in entries) > _MAX_DECODED:
                return False
            if any(i.flag_bits & 1 or i.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                   or i.file_size > 200 * max(i.compress_size, 1) for i in entries):
                return False
            return any(re.fullmatch(r'Contents/section\d+\.xml', i.filename, re.I) for i in entries)
    except (BadZipFile, ValueError, OSError, NotImplementedError):
        return False


def _extract_local(source, target):
    """기존 본문 추출기만 호출한다. 네트워크·외부 요약 서비스·문서 매크로를 사용하지 않는다."""
    from document_analyzer import _extract_text_from_pdf, _extract_text_from_hwpx, _extract_text_from_hwp

    if source.suffix == '.hwp':
        import olefile
        with olefile.OleFileIO(str(source)) as doc:
            if not doc.exists('FileHeader') or not doc.openstream('FileHeader').read(32).startswith(b'HWP Document File'):
                return
            if not doc.exists('BodyText/Section0'):
                return
        text = _extract_text_from_hwp(str(source))
    elif source.suffix == '.hwpx':
        if not _is_hwpx(source.read_bytes()):
            return
        text = _extract_text_from_hwpx(str(source))
        # 기존 태그 제거기는 XML 특수문자를 그대로 둔다. 공고명 'R&D'가 'R&amp;D'로 남지 않게 한다.
        if text:
            text = text.replace('&amp;', '&')
    elif source.suffix == '.pdf':
        text = _extract_text_from_pdf(str(source))
    else:
        return
    if text:
        target.write_text(text[:_MAX_TEXT], encoding='utf8', errors='replace')


def _run_reader(source, target, *, scan=False):
    """제한 시간을 넘기거나 비정상적으로 커지는 문서만 격리 프로세스에서 중단한다."""
    import psutil
    if scan:
        powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        args = [str(powershell), '-NoProfile', '-NonInteractive', '-File',
                str(Path(__file__).resolve().with_name('notice_scan.ps1')), str(source)]
    else:
        args = [sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()), str(source)]
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as child:
        try:
            reader = psutil.Process(child.pid)
            deadline = monotonic() + 10
            while child.poll() is None:
                if monotonic() >= deadline or reader.memory_info().rss > (256 << 20):
                    return ''
                try:
                    child.wait(timeout=.07)
                except subprocess.TimeoutExpired:
                    continue
        except psutil.NoSuchProcess:
            child.wait(timeout=1)
        except psutil.Error:
            return ''
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
        if child.returncode == 0 and target.is_file() and target.stat().st_size <= 4 * _MAX_TEXT:
            return target.read_text(encoding='utf8')
        return ''


def scanned_text(content):
    """텍스트가 없는 PDF만 운영 PC에서 교차 확인한다. OCR 단독 근거는 사용하지 않는다."""
    if (sys.platform != 'win32' or not os.environ.get('SystemRoot') or not isinstance(content, bytes)
            or len(content) > _MAX_BYTES or not re.match(br'%PDF-\d\.\d', content)
            or b'%%EOF' not in content[-2048:] or b'/Encrypt' in content):
        return ''
    try:
        with TemporaryDirectory(prefix='hs_scan_') as folder:
            source = Path(folder) / 'scan.pdf'
            source.write_bytes(content)
            return _run_reader(source, source.with_suffix('.txt'), scan=True)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ''


def attachment_text(content):
    """확장자를 신뢰하지 않고 파일 형식으로 판단한다. 미지원·손상·크기 초과는 빈 값이다."""
    if not isinstance(content, bytes) or not 0 < len(content) <= _MAX_BYTES:
        return ''
    if content.startswith(b'PK\x03\x04'):
        suffix = '.hwpx'
    elif content.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'):
        suffix = '.hwp'
    elif re.match(br'%PDF-\d\.\d', content) and b'%%EOF' in content[-2048:]:
        suffix = '.pdf'
    else:
        return ''
    try:
        with TemporaryDirectory(prefix='hs_doc_') as folder:
            source = Path(folder) / ('document' + suffix)
            source.write_bytes(content)
            text = _run_reader(source, source.with_suffix('.txt'))
            # 스캔본의 출력부서와 출력시각만 추출됐다면 본문이 없다. 기존 스캔 대조 절차에 맡긴다.
            if suffix == '.pdf' and text and all(
                    re.fullmatch(r'[가-힣]{2,20}(?: [가-힣]{2,5})? 20\d\d-\d\d-\d\d \d\d:\d\d:\d\d(?: \(\d+/\d+\))?',
                                 line.strip()) for line in text.splitlines() if line.strip()):
                return ''
            return text
    except (OSError, subprocess.SubprocessError):
        return ''


if __name__ == '__main__':
    path = Path(sys.argv[1])
    _extract_local(path, path.with_suffix('.txt'))
