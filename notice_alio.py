"""알리오 입찰 상세 화면에서 노출하는 종료일·자체 첨부파일을 한 번만 조회한다."""
from datetime import datetime, timedelta
import json
import re

from deduplication import _ALIO, _G2B, normalize_agency, normalize_title
from notice_origin import OriginError, _file_order, normalized, read_public


_BASE = 'https://www.alio.go.kr'
_DETAIL = re.compile(re.escape(_BASE) + r'/occasional/bidDtl\.do\?seq=([0-9]{1,20})')
_BID_LINK = re.compile(
    r'https://www\.g2b\.go\.kr/link/PNPE027_01/single/\?bidPbancNo=(R[0-9]{2}BK[0-9]{8})&bidPbancOrd=([0-9]{3})')
_COVER_BID = re.compile(r'(?m)^[ \tㆍ·]*입찰공고번호[ \t]*[:：][ \t]*(R[0-9]{2}BK[0-9]{8}-[0-9]{3})[ \t\r]*$')
_END = re.compile(r'20[0-9]{2}[./-][0-9]{1,2}[./-][0-9]{1,2}\.?(?: +[0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?)?')
_NAME = re.compile(r'[^/\\\x00-\x1f]{1,145}\.(?:hwpx?|pdf)', re.I)


def _files(kind, entries):
    # 유형 1은 나라장터 주소가 들어온다. 상세에서 제공하는 알리오 고유 파일번호만 사용한다.
    if str(kind) not in ('0', '2'):
        return []
    files = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        number = str(item.get('fileNo') or '')
        label = item.get('fileNm')
        if (re.fullmatch(r'[0-9]{1,20}', number) and isinstance(label, str)
                and _NAME.fullmatch(label) and '..' not in label):
            files.setdefault(f'{_BASE}/download/download.json?fileNo={number}', label)
    return sorted(files.items(), key=_file_order)[:12]


def _same_disclosure(seq, title, item):
    if str(item['seq']) != seq or str(item.get('boardNo', seq)) != seq:
        return False
    if len(normalized(title or '')) < 4:
        return False
    if normalize_title(item['rtitle']) == normalize_title(title):
        return True
    # 자체 입찰 목록에서만 보이는 (수정) 표지는 게시번호와 원제가 모두 같고
    # 기관별 고유 번호를 대조할 수 있을 때만 허용한다. 제목 속 정정·취소는 보존한다.
    original = ' '.join(item['rtitle'].split())
    if (str(item.get('boardNo')) != seq or str(item.get('bidType')) != '0'
            or title != '(수정) ' + original):
        return False
    if item.get('pname') == '한국전력공사':
        return re.fullmatch(r'\[E[0-9]{9}\].+', original) is not None
    return item.get('pname') == '한국교통안전공단' and _BID_LINK.fullmatch(str(item.get('refrUrl'))) is not None


def alio_numbers(page, doc):
    """상세에 표시된 나라장터 번호·차수와 실제 첨부 표지의 단일 번호만 대조한다."""
    reference = page.get('attachment_bid_ref')
    if not reference:
        return None
    covers = set(_COVER_BID.findall(doc[:1800]))
    if len(covers) == 1:
        cover = covers.pop()
        detail = '-'.join(reference)
        return detail, cover


def alio_detail(url, title, client):
    """식별번호·제목을 함께 대조한다. 등록일과 외부 링크는 마감의 근거로 사용하지 않는다."""
    match = _DETAIL.fullmatch(url or '')
    if not match:
        raise OriginError('지원하지 않는 알리오 공고 주소')
    seq = match[1]
    payload = read_public(f'{_BASE}/occasional/findBidDtl.json?seq={seq}', client)
    try:
        obj = json.loads(payload)
        if obj['status'] != 'success':
            raise OriginError('알리오 공개 상세 조회 오류')
        item = obj['data']['bidDtl']
        files = obj['data'].get('fileList') or []
        if not isinstance(item, dict) or not isinstance(files, list) or not isinstance(item['rtitle'], str):
            raise TypeError
        if not _same_disclosure(seq, title, item):
            return {'match': False, 'text': '', 'files': []}
    except (ValueError, TypeError, LookupError, RecursionError):
        raise OriginError('알리오 상세 응답 형식 확인 필요') from None

    # 파일명만으로 취소를 확정하지 않는다. 세부 내용을 확인하기 전까지 마감 보완을 보류한다.
    if len(files) == 1 and isinstance(files[0], dict) and files[0].get('fileNm') == '취소공고.png':
        return {'match': True, 'text': '', 'files': [], 'cancellation_hint': '취소공고.png'}

    # 실제 달력·요일·게시일과의 대조는 공통 원문 검사에서 수행한다.
    end = item.get('bidInfoEndDt')
    end = end.strip() if isinstance(end, str) else ''
    text = f'입찰종료일: {end}' if _END.fullmatch(end) else ''
    page = {'match': True, 'text': text, 'files': _files(item.get('bidType'), files)}
    # 연결 주소를 열지 않는다. 공개 화면이 제공한 정확한 입찰번호와 차수만 보관한다.
    reference = item.get('refrUrl')
    if isinstance(reference, str) and (bid := _BID_LINK.fullmatch(reference)):
        if str(item.get('bidType')) == '1':
            page['g2b_ref'] = bid.groups()
        elif page['files']:
            # 자체 첨부를 제공하는 입찰의 링크는 대조 전용이다. 마감일을 가져오지 않는다.
            page['attachment_bid_ref'] = bid.groups()
    return page


_STATUSES = {
    '일반': ('일반', '등록공고', '실공고', '입찰공고'),
    '재공고': ('재공고',),
    '변경공고': ('변경공고',),
}
_CANCELLED = '나라장터 취소공고 확인'
_REPLACED = '나라장터 후속 차수 확인'


def _prior_reference(row):
    """실제 저장값까지 일치하는 자체 보완 근거만 다시 확인한다."""
    try:
        data = json.loads(row['extra_data'] or '{}')
        proof = data['notice_verification']
        if (proof['deadline_source'] != '나라장터 대조' or
                datetime.fromisoformat(proof['deadline']) != datetime.fromisoformat(str(row['deadline_date']))):
            return None
        ref = re.fullmatch(r'동일 입찰번호 (R[0-9]{2}BK[0-9]{8}) 차수 ([0-9]{3}) · 입찰서 제출 마감 '
                           + re.escape(proof['deadline']), proof['deadline_evidence'])
        return ref.groups() if ref else None
    except (ValueError, TypeError, LookupError, RecursionError):
        return None


def _direct_bid(conn, number, order):
    """원번호 범위 색인으로 후속 변경·취소 차수까지 함께 검사한다."""
    items = conn.execute("""SELECT * FROM tenders WHERE tender_number BETWEEN ? AND ?""",
                         (number, number + '-999'))
    hit = None
    for item in items:
        if item['source_site'] not in _G2B:
            continue
        key = re.fullmatch(number + r'(?:-([0-9]{3}))?', item['tender_number'])
        if not key:
            continue
        link = _BID_LINK.fullmatch(item['url'] or '')
        # 구 자료에는 차수가 공고번호에 붙지 않고 공식 연결 주소에만 있는 경우가 있다.
        revision = key[1] or '000'
        if revision > order or (link and link[1] == number and link[2] > order):
            reason = _CANCELLED if item['status'] in ('취소', '취소공고') else _REPLACED
            return None, reason
        if revision != order:
            continue
        if item['status'] in ('취소', '취소공고'):
            return None, _CANCELLED
        if hit is not None:
            return None, ''
        hit = item
    if hit is not None:
        link = _BID_LINK.fullmatch(hit['url'] or '')
        if not link or link.groups() != (number, order):
            return None, ''
    return hit, ''


def _confirmed_end(bid, order, posted):
    """구 수집기는 마감이 없으면 개찰시각을 넣었다. 이때 원본 마감 필드가 꼭 필요하다."""
    try:
        data = json.loads(bid['extra_data'] or '{}')
        if not isinstance(data, dict) or str(data.get('bidNtceOrd', order)).zfill(3) != order:
            return None, ''
        if '취소' in str(data.get('ntceKindNm')):
            return None, _CANCELLED
        if (data.get('notice_verification') or {}).get('deadline'):
            return None, ''
        if not bid['deadline_date'] or len(str(bid['deadline_date'])) < 16:
            return None, ''
        close = datetime.fromisoformat(str(bid['deadline_date']))
        opening = datetime.fromisoformat(str(bid['opening_date'])) if bid['opening_date'] else None
        if not posted <= close < posted + timedelta(days=367) or (opening and opening < close):
            return None, ''
        raw = data.get('bidClseDate') or data.get('bidClseDt')
        if raw:
            if len(str(raw)) < 16 or datetime.fromisoformat(str(raw)) != close:
                return None, ''
        elif opening == close:
            return None, '나라장터 개찰시각과 동일해 제출 마감 확인 필요'
        return close, ''
    except (ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        return None, ''


def with_alio_deadline(conn, row, result):
    """알리오 공백과 이전 나라장터 보완값만 대조한다. 연결은 읽기 전용이다."""
    ref = result.get('g2b_ref')
    if (not isinstance(ref, (tuple, list)) or len(ref) != 2
            or not all(isinstance(v, str) for v in ref)
            or not re.fullmatch(r'R[0-9]{2}BK[0-9]{8}', ref[0]) or not re.fullmatch(r'[0-9]{3}', ref[1])
            or not result.get('matched') or result.get('deadline') or result.get('state') != 'empty'
            or result.get('reason') not in ('', '상세 본문 또는 제출 일정 확인 필요', '명확한 접수 마감 근거 없음')
            or row['source_site'] != _ALIO or row['status'] not in _STATUSES):
        return result
    seq = _DETAIL.fullmatch(row['url'] or '')
    if not seq or row['tender_number'] != 'ALIO-' + seq[1]:
        return result
    previous = _prior_reference(row) if row['deadline_date'] else None
    if row['deadline_date'] and not previous:
        return result
    # 원문의 연결 주소까지 바뀐 경우에도 이전 차수가 취소·대체되었는지 먼저 확인한다.
    bid, reason = _direct_bid(conn, *(previous or ref))
    if previous and reason:
        return dict(result, reason=reason, invalidate_alio=True)
    if previous and previous != tuple(ref):
        return result
    if bid is None or bid['status'] not in _STATUSES[row['status']]:
        return result
    source = conn.execute('SELECT agency FROM tenders WHERE id=?', (row['id'],)).fetchone()
    agency = normalize_agency(source['agency']) if source else ''
    if (agency in ('', '-', '미상') or agency != normalize_agency(bid['demand_agency'] or bid['agency'])
            or normalize_title(row['title']) != normalize_title(bid['title'])):
        return result
    try:
        posted = datetime.fromisoformat(str(bid['announced_date']))
        if posted.date() != datetime.fromisoformat(str(row['announced_date'])).date():
            return result
    except ValueError:
        return result
    close, reason = _confirmed_end(bid, ref[1], posted)
    if close is None:
        if previous and reason == _CANCELLED:
            return dict(result, reason=reason, invalidate_alio=True)
        return dict(result, reason=reason) if reason else result
    stamp = close.isoformat(' ', timespec='seconds')
    return dict(result, state='ok', reason='', deadline=stamp, date_only=False,
                deadline_source='나라장터 대조',
                deadline_evidence=f'동일 입찰번호 {ref[0]} 차수 {ref[1]} · 입찰서 제출 마감 {stamp}')

