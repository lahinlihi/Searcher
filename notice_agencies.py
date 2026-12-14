"""클린아이 입찰 첨부, 수자원공사 가격입찰, 제주도·제주테크노파크 공고의 공개 상세 조회."""
from datetime import datetime
from html import unescape
import json
import re
from urllib.parse import urlencode

import requests
from bs4 import BeautifulSoup

from crawlers.ca_bundle import get_ca_bundle
from notice_origin import OriginError, normalized, read_public


_CLEANEYE = re.compile(r'https://www\.cleaneye\.go\.kr/user/bidInfoDetail\.do\?num=[0-9]{1,16}')
_DOWNLOAD = re.compile(
    r"javascript:fn_FileDown\(\s*'([0-9_]{8,80}\.(?:hwpx?|(?:(?:hwpx?|xlsx)\.)?pdf))'\s*,\s*"
    r"'([^'\\/\x00-\x1f]{1,240}\.(?:hwpx?|pdf))'\s*,\s*"
    r"'(anynotice\|biddingInfo\|20[0-9]{2}\|(?:0[1-9]|1[0-2])\|)'\s*,\s*"
    r"'(?:입찰정보|고시 및 공고)'\s*\);?", re.I)
_KWATER = re.compile(
    r'https://ebid\.kwater\.or\.kr/wq/index\.do\?w2xPath=/ui/index\.xml'
    r'&view=/bidpblanc/bidpblancsttus/BIDBD32000002\.xml&tndrPbanno=([A-Za-z0-9-]{1,32})')
_KWATER_READ = 'https://ebid.kwater.or.kr/bidpblanc/bidpblancsttus/selectBidPblancDtl.do'
_JEJU = re.compile(r'https://www\.jeju\.go\.kr/news/news/law/jeju2\.htm#([ANPE])_([0-9]{1,16})')
_JEJU_TYPES = {'A': '공고', 'N': '고시', 'P': '입법예고', 'E': '기타'}
_JEJUTP = re.compile(r'https://www\.jejutp\.or\.kr/board/business/detail/([0-9a-f]{32})')


def cleaneye_file(url, anchor):
    """공개 입찰 첨부에 실제로 제공된 세 값만 읽는다. 스크립트를 실행하지 않는다."""
    if not _CLEANEYE.fullmatch(url):
        return None
    match = _DOWNLOAD.fullmatch(anchor.get('href', '').strip())
    if not match:
        return None
    filename, label, folder = match.groups()
    if '..' in label or filename.split('.')[-1].lower() != label.split('.')[-1].lower():
        return None
    params = dict(UPLOAD_FILENAME=filename, ORIGINAL_FILENAME=label, FILE_PATH=folder)
    return 'https://www.cleaneye.go.kr/file/FileDownload.do?' + urlencode(params), label[:150]


def _kwater_data(number, url, client):
    """상세 페이지가 사용하는 공개 단건 조회만 호출한다. 인증·신청 기능은 사용하지 않는다."""
    try:
        response = client.post(
            _KWATER_READ, json={'dmaSearchData': {'tndrPbanno': number, 'imtPblancYn': 'N'}},
            headers={'Referer': url, 'X-Requested-With': 'XMLHttpRequest'},
            timeout=(4, 9), verify=get_ca_bundle(), allow_redirects=False, stream=True)
        try:
            if response.status_code != 200:
                raise OriginError(f'HTTP {response.status_code}')
            data = bytearray()
            for part in response.iter_content(65536):
                if len(data) + len(part) > 2_500_000:
                    raise OriginError('용량 제한')
                data.extend(part)
        finally:
            response.close()
        obj = json.loads(data)
        if obj['message']['code'] != 'success':
            raise OriginError('수자원공사 공개 상세 조회 오류')
        return obj['data']
    except requests.RequestException as exc:
        raise OriginError('접속 실패 ' + type(exc).__name__) from None
    except (ValueError, TypeError, LookupError, RecursionError):
        raise OriginError('수자원공사 응답 형식 확인 필요') from None


def _price_end(rows):
    # 참가신청, 개찰, 결과발표 등 다른 마감이 섞여 있다. 같은 단계가 여럿이면 보류한다.
    prices = [row for row in rows if row.get('prgsDivKndnm') == '가격입찰'
              and row.get('prgsDivNm') == '가격입찰서제출']
    if len(prices) != 1:
        return None
    dates = [prices[0].get(field) for field in ('strtDt', 'closDt')]
    if not all(isinstance(v, str) and re.fullmatch(r'20[0-9]{10}', v) for v in dates):
        return None
    try:
        start, end = (datetime.strptime(v, '%Y%m%d%H%M') for v in dates)
    except ValueError:
        return None
    return end if start < end else None


def kwater_detail(url, title, client):
    """기존 공고번호와 제목이 함께 일치할 때만 가격입찰서 제출 마감일시를 반환한다."""
    match = _KWATER.fullmatch(url)
    if not match:
        raise OriginError('지원하지 않는 수자원공사 공고 주소')
    data = _kwater_data(match[1], url, client)
    try:
        item = data['tndrPblanc']
        stages = data['tndrPrgsOrdrList']
        if not isinstance(stages, list) or not all(isinstance(row, dict) for row in stages):
            raise TypeError()
        matched = (item['tndrPbanno'] == match[1] and len(normalized(title)) >= 4
                   and normalized(item['tndrPblancNm']) == normalized(title))
    except (TypeError, LookupError):
        raise OriginError('수자원공사 공고 정보 확인 필요') from None
    end = _price_end(stages) if matched else None
    text = f'가격입찰서제출 마감일시 {end:%Y-%m-%d %H:%M}' if end else ''
    return {'match': matched, 'text': text, 'files': []}


def jeju_detail(url, title, client, *, notice_number=None):
    """화면의 상세 조회 1회를 재현한다. 별도 첨부 식별자 조회나 파일 요청은 하지 않는다."""
    match = _JEJU.fullmatch(url)
    if not match:
        raise OriginError('지원하지 않는 제주 공고 주소')
    kind, uid = match.groups()
    endpoint = f'https://www.jeju.go.kr/tool/sido/api.jsp?act=view&gb={kind}&no={uid}'
    try:
        obj = json.loads(read_public(endpoint, client))
        if obj.get('error'):
            raise OriginError('제주 공고 상세 조회 오류')
        row = obj['gosi']
        # 분류마다 같은 숫자를 재사용한다. 상세 응답의 no가 null이면 목록의 공식 번호가 필요하다.
        same_id = (str(row.get('no')) == uid if row.get('no') is not None else bool(notice_number))
        matched = (same_id and row['gb'] == _JEJU_TYPES[kind]
                   and (not notice_number or row['gosiNo'] == notice_number)
                   and len(normalized(title)) >= 4 and normalized(row['title']) == normalized(title))
        content = row.get('content') or ''
        if not isinstance(content, str):
            raise TypeError()
    except (AttributeError, TypeError, LookupError, ValueError, RecursionError):
        raise OriginError('제주 공고 정보 확인 필요') from None
    soup = BeautifulSoup(content if matched else '', 'html.parser')
    for tag in soup.select('script, style, noscript, template'):
        tag.decompose()
    return {'match': matched, 'text': soup.get_text('\n', strip=True)[:65000], 'files': []}


def jejutp_detail(url, title, client):
    """전국 TP에 연결된 제주TP 공개 상세. 타 기관의 첨부나 전후 공고는 요청하지 않는다."""
    match = _JEJUTP.fullmatch(url)
    if not match:
        raise OriginError('지원하지 않는 제주테크노파크 공고 주소')
    endpoint = 'https://www.jejutp.or.kr/board/business/detail/json/' + match[1]
    try:
        row = json.loads(read_public(endpoint, client, json_referrer=url))['anno']
        heading = unescape(unescape(row['annoName']))
        if (row['annoId'] != match[1] or len(normalized(title)) < 4
                or normalized(heading) != normalized(title)):
            return {'match': False, 'text': '', 'files': []}
        # 공고 게시기간이나 사업 수행기간을 신청기한으로 대체하지 않는다.
        start, end = row.get('receiptSDate'), row.get('receiptEDate')
        hour, minute = row.get('receiptEHour'), row.get('receiptEMinute')
        text = ''
        if (isinstance(start, str) and isinstance(end, str)
                and all(re.fullmatch(r'20[0-9]{2}-[0-9]{2}-[0-9]{2}', day) for day in (start, end))
                and re.fullmatch(r'[0-9]{1,2}', str(hour)) and re.fullmatch(r'[0-9]{1,2}', str(minute))):
            try:
                until = datetime.fromisoformat(end).replace(hour=int(hour), minute=int(minute))
                if datetime.fromisoformat(start) <= until:
                    text = f'접수기간 {start} ~ {until:%Y-%m-%d %H:%M}'
            except ValueError:
                pass
    except (AttributeError, LookupError, TypeError, ValueError, RecursionError):
        raise OriginError('제주테크노파크 응답 형식 확인 필요') from None
    return {'match': True, 'text': text, 'files': []}
