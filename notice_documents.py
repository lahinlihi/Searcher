"""공고문에 명시된 접수 기한·금액·참가 조건만 근거와 함께 돌려준다."""
from datetime import date, datetime, time
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

_MAX_BYTES = 8 << 20
_MAX_TEXT = 120_000
_MAX_DECODED = 16 << 20
_TRANSLATE = str.maketrans('（）～：．／’‘∼〜−', "()~:./''~~-")
_NUMBER_FIELD = re.compile(r'(?m)^[ \t]*(?:고시공고번호|고시번호|공고번호|관리번호)[ \t:：]*(?:\r?\n)?([^\r\n]{1,90})\r?$')
_MUNICIPAL_NUMBER = re.compile(
    r'(?P<issuer>[가-힣][가-힣0-9]{1,35}(?:시|도|군|구|동|면|읍|청|과|소|센터))'
    r'(?P<code>(?:공고|고시)제20[0-9]{2}-[0-9]{1,6}호)')
_NUMBER_DASH = str.maketrans('‐‑–—−－', '------')
_LABEL = re.compile(
    r'\A입찰종료일(?=: )|'
    r'연장\s*기간|'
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
_CONDITIONAL = re.compile(r'(?:모집|접수|신청)\s*기간\s*[:|]?[^\n]{0,48}?(?:완료|예산\s*소진|충원|정원\s*마감)\s*시\s*까지')
_OPEN_END = re.compile(r'^\s*(?:부터|개시|시작|[~→]|(?:\(?\s*)?예정|이후|연장\s*예정|[0-9]{1,2}\s*[:시])')


class _WeekdayConflict(ValueError):
    """달력과 다른 요일이 있으면 다른 출처의 기한과도 대조가 필요하다."""


def _stamp(fragment, start=None):
    match = _DAY.match(fragment)
    if not match:
        return None
    y, m, d = match['y'], match['m'], match['d']
    # 같은 기간에서 먼저 쓴 연·월만 이어 받는다. 현재 연도·공고일은 추정 근거로 쓰지 않는다.
    if (not start and (not y or not m)) or (not m and match['end'] != '일'):
        return None
    year = (int(y) + (2000 if len(y) == 2 else 0)) if y else start.year
    month = int(m) if m else start.month
    if match['weekday'] and match['weekday'] != '월화수목금토일'[date(year, month, int(d)).weekday()]:
        raise _WeekdayConflict
    end = match.end()
    clock = _CLOCK.match(fragment, end)
    if not clock:
        return datetime(year, month, int(d), 23, 59, 59), end, True
    # 마지막 날의 근무시간이 '09:00~18:00'으로 기재되는 형식도 있다.
    interval = _RANGE.match(fragment, clock.end())
    if interval:
        clock = _CLOCK.match(fragment, interval.end()) or clock
    hour = int(clock['h'])
    if clock['ampm']:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if clock['ampm'] == '오후' else 0)
    minute = int(clock['m'] or clock['km'] or 0)
    value = datetime(year, month, int(d), hour, minute, int(clock['s'] or 0))
    return value, clock.end(), False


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
    if label.startswith('투찰') and re.search(r'(?:모의|사전|연습|재)$', before):
        return None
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
    stamp, end, day_only = first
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
        last, consumed, day_only = second
        if last.date() < stamp.date() or (not first[2] and last < stamp):
            return None
        stamp, end = last, consumed + offset
        if quote_table and adjacent:
            columns = re.match(r'\s*개시일시[ \t]+마감일시(?=\s|$)', fragment[end:])
            if not columns or day_only:
                return None
            end += columns.end()
    elif not (pre['until'] or re.search(r'마감|기한|종료일시|제안서접수일|입찰종료일', label)
              or re.match(r'\s*(?:까지|마감)', fragment[end:])):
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
        except _WeekdayConflict:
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


def match_document_number(number, page_text, document):
    """True는 세 곳의 공고번호 일치, False는 충돌, None은 번호로 대조할 수 없는 경우다."""
    if not isinstance(number, str) or not number or not page_text or not document:
        return None

    def compact(value):
        return ''.join(value.split()).translate(_NUMBER_DASH)

    expected = compact(number)
    listing = _MUNICIPAL_NUMBER.fullmatch(expected)
    if not listing:
        return None
    fields = {compact(s) for s in _NUMBER_FIELD.findall(page_text)}
    fields = {s for s in fields if _MUNICIPAL_NUMBER.fullmatch(s)}
    if not fields:
        return None
    if fields != {expected}:
        return False
    # 첨부의 본문 인용·관련 규정에 등장하는 번호는 대조 근거가 아니다.
    header = document[:350].lstrip('\ufeff \t\r\n')
    first = compact(header.partition('\n')[0])
    if first.startswith('공고' + expected):
        first = first[2:]
        header = compact(header)[2:]
    heading = _MUNICIPAL_NUMBER.match(first)
    if not heading:
        return None
    if heading[0] != expected:
        # 예: 기장군/부산광역시 기장군. 약칭만으로 일치 판정을 내리지 않고 제목 확인으로 넘긴다.
        short, full = sorted((listing['issuer'], heading['issuer']), key=len)
        if listing['code'] == heading['code'] and (
                full.startswith(short) or re.fullmatch(r'[가-힣]+[시도군구]' + re.escape(short), full)):
            return None
        return False
    return not _MUNICIPAL_NUMBER.search(compact(header), heading.end())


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
    elif source.suffix == '.pdf':
        text = _extract_text_from_pdf(str(source))
    else:
        return
    if text:
        target.write_text(text[:_MAX_TEXT], encoding='utf8', errors='replace')


def _run_reader(source, target):
    """제한 시간을 넘기거나 비정상적으로 커지는 문서만 격리 프로세스에서 중단한다."""
    import psutil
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
            return _run_reader(source, source.with_suffix('.txt'))
    except (OSError, subprocess.SubprocessError):
        return ''


if __name__ == '__main__':
    path = Path(sys.argv[1])
    _extract_local(path, path.with_suffix('.txt'))
