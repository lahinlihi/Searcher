"""기관별 공개 공고의 상세 조회와 첨부 양식 확인."""
from dataclasses import dataclass
from datetime import datetime
from html import unescape
import json
import re
from urllib.parse import urlencode, urlsplit

import requests
from bs4 import BeautifulSoup

from crawlers.ca_bundle import get_ca_bundle
from crawlers.legacy_boards import hrd_date
from notice_origin import OriginError, _unavailable, as_html, normalized, read_public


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
_HRD = re.compile(r'https://www\.hrdkorea\.or\.kr/3/1/1\?k=([1-9][0-9]{0,15})'
                  r'(?:&pageNo=[0-9]{0,5})?(?:&searchType=&searchText=)?')
_HRD_TOKEN = re.compile(r'[a-zA-Z0-9+/]{8,24}={0,2}')
_HRD_DOWNLOAD = '/cms/download/downloadFile2.hrd'
# 확인한 공개 내려받기 양식과 달라지면 파일은 직접 확인 대상으로 남긴다.
_HRD_FORM = ''.join(f"""
    var form = document.createElement("form");
    form.method = "POST";
    form.action = "{_HRD_DOWNLOAD}";
    var input1 = document.createElement("input");
    input1.type = "hidden";
    input1.name = "attachSeq2";
    input1.value = seq;
    form.appendChild(input1);
    document.body.appendChild(form);
    form.submit();
    document.body.removeChild(form);
""".split())


@dataclass(frozen=True)
class HrdAttachment:
    source: str
    token: str


def _hrd_files(soup, article, url):
    """게시판에 실제로 있는 단일 파일 양식만 인식한다. 페이지의 스크립트를 실행하지 않는다."""
    buttons = article.select('.file_ a')
    if not buttons:
        return []
    forms = [body for script in soup.select('script:not([src])')
             for body in re.findall(r'function\s+goDown\s*\(seq\)\s*\{([^{}]*)\}', script.get_text())]
    if len(forms) != 1 or ''.join(forms[0].split()) != _HRD_FORM:
        return []
    files = {}
    for button in buttons:
        label = button.get_text(' ', strip=True)
        action = re.fullmatch(r"goDown\('([^']+)'\);?", button.get('onclick', '').strip())
        if (button.get('href') == '#' and action and _HRD_TOKEN.fullmatch(action[1])
                and re.search(r'\.(?:hwpx?|pdf)$', label, re.I)):
            files.setdefault(HrdAttachment(url, action[1]), label[:150])
    return list(files.items())[:12]


def hrd_detail(url, title, client, *, announced_date=None):
    """산업인력공단 공지의 번호·제목·등록일이 맞으면 해당 글의 본문과 첨부 후보만 반환한다."""
    match = _HRD.fullmatch(url)
    if not match:
        raise OriginError('지원하지 않는 산업인력공단 공고 주소')
    content = read_public(url, client, allow_redirects=False)
    soup = BeautifulSoup(as_html(content), 'html.parser')
    mismatch = dict(match=False, text='', files=[])
    reason = _unavailable(soup, urlsplit(url))
    if reason:
        return dict(mismatch, unavailable=reason)
    ids = soup.select('input[type=hidden][name=relationSeq]')
    articles = soup.select('.boardGrid')
    if len(ids) != 1 or ids[0].get('value') != match[1] or len(articles) != 1:
        return mismatch
    article = articles[0]
    for tag in article.select('script, style, noscript, template'):
        tag.decompose()
    fields = [article.select('.' + key) for key in ('title_', 'date_', 'content')]
    if any(len(field) != 1 for field in fields):
        return mismatch
    heading, published, body = (field[0].get_text(' ', strip=True) for field in fields)
    day = hrd_date(published)
    if (not day or (announced_date and str(announced_date)[:10] != day)
            or len(normalized(title)) < 4 or normalized(heading) != normalized(title)):
        return mismatch
    files = _hrd_files(soup, article, url)
    page = dict(match=True, text=(heading + '\n' + body)[:65000], files=files, hrd_detail=True)
    if not files and article.select_one('.file_ a, .file_ button, .file_ [onclick]'):
        page['file_error'] = '첨부 별도 확인'
    return page


def hrd_revised_notice(row, page, doc, filename):
    """공단의 추가모집 수정공고에서만 제목·고유번호·서명·변경된 마감일을 모두 대조한다."""
    from notice_documents import _HWP_CONTROLS

    if (not page.get('hrd_detail') or not page.get('match') or row['source_site'] != '한국산업인력공단'
            or row['status'] != '일반' or not _HRD.fullmatch(row['url'] or '')):
        return None
    name = ''.join(row['title'].split())
    topic = re.fullmatch(r'(20[0-9]{2})년도([가-힣]{3,16}공동훈련센터)신규모집추가공고\(수정\)', name)
    if not topic:
        return None
    year, subject = topic.groups()
    if (not str(row['announced_date']).startswith(year + '-')
            or ''.join(filename.split()) != name.replace('추가공고', '공고') + '.hwp'):
        return False
    article = ''.join(page['text'].split())
    opening = ''.join(_HWP_CONTROLS.sub('', doc[:480]).split())
    serial = re.findall('제' + year + r'-[0-9]{1,6}호', article)
    if len(serial) != 1 or not article.startswith(name + '공고번호' + serial[0] + '국가인적자원개발컨소시엄' + name):
        return False
    cover = serial[0] + '국가인적자원개발컨소시엄' + year + '년도「' + subject + '」신규모집수정공고'
    if not opening.startswith(cover):
        return False
    signature = year + r'년[0-9]{1,2}월[0-9]{1,2}일한국산업인력공단이사장'
    signed = re.findall(signature, article)
    if len(signed) != 1 or re.findall(signature, opening) != signed:
        return False
    # 변경 전 날짜를 인용한 파일은 채택하지 않는다. 기존 날짜 판독기가 실제 시각과 요일을 검증한다.
    day = r'[0-9]{1,2}\.[0-9]{1,2}\.\([월화수목금토일]\)'
    stamp = '"' + year[2:] + r'\.'
    revised = re.findall(r'접수마감일:' + stamp + day + '→' + stamp + '(' + day + ')', article)
    due = re.findall(r'\(접수기간\)공고일~' + year + r'\.(' + day + r')[0-9]{1,2}:[0-9]{2}까지',
                     ''.join(doc.split()))
    return len(revised) == 1 and due == revised


def hrd_attachment(link, client):
    """선택한 첨부 한 건만 공단의 고정된 파일 내려받기 주소에서 읽는다."""
    if (not isinstance(link, HrdAttachment) or not _HRD.fullmatch(link.source)
            or not _HRD_TOKEN.fullmatch(link.token)):
        raise OriginError('산업인력공단 첨부 확인 필요')
    limit = 8 << 20
    try:
        response = client.post('https://www.hrdkorea.or.kr' + _HRD_DOWNLOAD,
                               data={'attachSeq2': link.token}, headers={'Referer': link.source},
                               timeout=(4, 9), verify=get_ca_bundle(), allow_redirects=False, stream=True)
        try:
            if response.status_code != 200:
                raise OriginError(f'HTTP {response.status_code}')
            if response.headers.get('Content-Type', '').lower().startswith(('text/html', 'application/json')):
                raise OriginError('별도 확인')
            if int(response.headers.get('Content-Length') or 0) > limit:
                raise OriginError('용량 제한')
            data = bytearray()
            for chunk in response.iter_content(65536):
                if len(data) + len(chunk) > limit:
                    raise OriginError('용량 제한')
                data.extend(chunk)
            return bytes(data)
        finally:
            response.close()
    except (requests.RequestException, ValueError) as exc:
        raise OriginError('접속 실패 ' + type(exc).__name__) from None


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
