"""지원사업 게시판에서 상세 공고번호와 실제 첨부 표지를 함께 대조한다."""
import re
from urllib.parse import urlsplit

from notice_documents import review_evidence


_BOARDS = {
    ('중소벤처기업부', 'www.mss.go.kr'): '중소벤처기업부',
    ('정보통신산업진흥원', 'www.nipa.kr'): '과학기술정보통신부',
    ('한국보건산업진흥원', 'www.khidi.or.kr'): '한국보건산업진흥원',
}
_SERIAL = r'(20\d{2}-\d{1,6})(?!\d)'
_DUE = re.compile(r'\(~(\d{1,2})[./](\d{1,2})\.?,?\(?([월화수목금토일])?\)?,?(?:(\d{1,2})(?::(\d\d)|시)(?:까지)?)?\)$')
_MARKS = re.compile(r'[\s「」『』“”()·,]')


def _compact(value):
    return re.sub(r'\s+', '', value).translate(str.maketrans('–−－', '---'))


def _dates_agree(title_date, revised, text, doc):
    left, a = review_evidence(text)
    right, b = review_evidence(doc)
    day, other = right.get('deadline'), left.get('deadline')
    if a or b:
        return False
    if day and other and (day.date() != other.date() or
                          (not right['date_only'] and not left['date_only'] and day != other)):
        return False
    if revised and (not day or day != other or left['date_only'] or right['date_only']):
        return False
    if title_date:
        month, date, weekday, hour, minute = title_date.groups()
        if not day or (day.month, day.day) != (int(month), int(date)):
            return False
        if weekday and weekday != '월화수목금토일'[day.weekday()]:
            return False
        if hour and (right['date_only'] or (day.hour,day.minute) != (int(hour),int(minute or 0))):
            return False
    return True


def _headings(name, issuer):
    """허용한 어순만 바꾼다. 차수·연도·지원 대상은 버리지 않는다."""
    name = _MARKS.sub('', name).replace('년도', '년')
    yield name
    round_ = re.fullmatch(r'(20\d\d년)제(\d{1,2}차)(.{8,})공고', name)
    if round_:
        yield round_[1]+round_[3]+round_[2]+'공고'
    if issuer == '중소벤처기업부' and name.endswith('수탁기관모집공고'):
        yield name.replace('수탁기관모집공고', '운영수탁기관모집공고')
    if issuer == '과학기술정보통신부':
        yield re.sub(r'^(20\d\d년)', r'\1'+issuer, name)
        if name.endswith('신규과제공모'):
            yield name.removesuffix('신규과제공모')+'사업신규과제공고문'
        if name.endswith('수행기관모집공고'):
            yield name.removesuffix('수행기관모집공고')+'사업수행기관모집공고'
    if name.endswith('모집'):
        yield name+'공고'


def grant_comparison(row, text, doc, filename):
    """성공 여부와 명백한 동일 발급처 번호 충돌을 반환한다. 추정 번호는 저장하지 않는다."""
    if 'source_site' not in row.keys() or 'url' not in row.keys():
        return None, None
    issuer = _BOARDS.get((row['source_site'], urlsplit(row['url'] or '').hostname))
    if not issuer or not text or not doc:
        return None, None
    name, page = _compact(row['title']), _compact(text)
    if not name or name not in page:
        return None, None
    header = re.sub(r'^(?:捤獥|汤捯|湰灧)+', '', _compact(doc[:340]))
    pattern = r'\[?'+issuer+r'\]?공고\]?제?'+_SERIAL
    code = re.match(r'(?:20\d\d년도)?'+pattern+r'호', header)
    if not code:
        return None, None
    field = (r'공고번호(?:중소벤처기업부)?(?:공고)?제?'+_SERIAL+r'호?신청기간'
             if issuer == '중소벤처기업부' else pattern)
    numbers = set(re.findall(field, page))
    if len(numbers) == 1:
        posted = next(iter(numbers))
        if tuple(map(int, posted.split('-'))) != tuple(map(int, code[1].split('-'))):
            return False, [posted, code[1], '지원사업 상세 번호와 같은 기관의 첨부 표지 번호가 다릅니다.']
    revised = name.startswith(('(수정공고)', '[추가수정]'))
    if len(numbers) > 1 or (revised and '수정' not in filename):
        return False, None
    if not numbers and not (revised and issuer == '한국보건산업진흥원'):
        return None, None
    if re.search('취소|재공고|연장|변경', name):
        return False, None
    due = _DUE.search(name)
    base = name[:due.start()] if due else name
    base = base.removeprefix('(수정공고)').removeprefix('[추가수정]')
    heading = _MARKS.sub('', header[code.end():]).replace('년도', '년')
    # 본문에서 이름을 다시 인용해도 표지에서 확인한 다른 차수·취소 표기를 무시하지 않는다.
    candidates = (h for h in _headings(base, issuer) if len(h) >= 10 and heading.startswith(h))
    prefix = max(candidates, key=len, default='')
    if not prefix:
        return (False if revised else None), None
    if re.match(r'[\[\-【]*(?:취소|변경|추가|연장|정정|수정|재공고|제?\d+차)', heading[len(prefix):]):
        return False, None
    if not _dates_agree(due, revised, text, doc):
        return False, None
    return True, None
