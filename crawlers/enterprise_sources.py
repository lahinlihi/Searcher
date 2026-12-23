"""공기업 자체 전자조달과 지방공공기관 경영공시의 입찰공고."""
from contextlib import suppress
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from uuid import UUID

import requests
from bs4 import BeautifulSoup

from config import BASE_DIR
from .notice_feed import Feed, Notice, Page


_CLEANEYE = 'https://www.cleaneye.go.kr/user'
_KWATER = 'https://ebid.kwater.or.kr'
_KORAIL = 'https://ebid.korail.com'
_LH = 'https://ebid.lh.or.kr/ebid.et.tp.cmd'
_LH_DETAILS = 10
_LH_CACHE_LIMIT = 128
_LH_CACHE_PATH = Path(BASE_DIR) / 'data' / 'cache' / 'lh_posted.json'
_EX = 'https://ebid.ex.co.kr'


def _day(value):
    # strptime은 7자리 값도 월·일 자릿수를 바꾸어 읽을 수 있다.
    if not re.fullmatch(r'[0-9]{8}', value):
        raise ValueError('날짜 자릿수 오류')
    return datetime.strptime(value, '%Y%m%d')


def _deadline(day, clock):
    hour = time.fromisoformat(clock) if clock else time(23, 59, 59)
    return datetime.combine(_day(day), hour)


def _parse_rows(rows, parse, *, last, missing=0):
    items = []
    for row in rows:
        try:
            items.append(parse(row))
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            missing += 1
    return Page(items, last=last, skipped=missing)


def _cleaneye_notice(row):
    cell = row.find('td', headers='c')
    uid = cell.select_one('input[name=num]')['value']
    agency = row.find('td', headers='b').get_text(strip=True)
    if not re.fullmatch(r'[0-9]+', uid) or not agency:
        raise ValueError('입찰번호·기관 누락')
    return Notice(
        uid, cell.select_one('a').get_text(' ', strip=True),
        f'{_CLEANEYE}/bidInfoDetail.do?num={uid}',
        datetime.strptime(row.find('td', headers='d').get_text(strip=True), '%Y/%m/%d'),
        agency,
    )


def _cleaneye(crawler, page):
    response = crawler.fetch(params={'pageIndex': page})
    soup = BeautifulSoup(response.text, 'html.parser')
    if soup.select_one('form[name=bidInfoForm] input[name=pageIndex]')['value'] != str(page):
        raise ValueError('페이지 번호 불일치')
    pager = soup.select_one('.paginate_simple')
    later = [a['href'] for a in pager.select('a[href^="?pageIndex="]')
             if int(a['href'].split('=')[-1]) > page]
    return _parse_rows(soup.select('table tbody tr'), _cleaneye_notice, last=not later)


def _kwater_notice(row):
    uid = row['tndrPbanno']
    if not re.fullmatch(r'[A-Za-z0-9-]+', uid):
        raise ValueError('공고번호 오류')
    # 목록의 신청마감은 참가신청 기한으로 입찰 마감과 다르다.
    return Notice(
        uid, row['tndrPblancNm'],
        f'{_KWATER}/wq/index.do?w2xPath=/ui/index.xml'
        f'&view=/bidpblanc/bidpblancsttus/BIDBD32000002.xml&tndrPbanno={uid}',
        _day(row['tndrPblancDe']), '한국수자원공사',
        extra={'notice_number': uid, 'department': row.get('cntrctDeptNm'),
               'application_end': row.get('tndrPblancEnddt'), 'stage': row.get('tndrStat')},
        bid_method=row.get('ctrmthdCdNm') or '',
    )


def _kwater(crawler, page):
    today = date.today()
    # 홈페이지의 실제 공고 목록 조건을 사용한다. 모의공고 필터를 보내면 별도 목록이 된다.
    params = {'cntrctDivNm': '', 'pageIndex': page, 'recordCountPerPage': 50,
              'tndrPblancStartDe': (today - timedelta(days=30)).strftime('%Y%m%d'),
              'tndrPblancEndDe': today.strftime('%Y%m%d')}
    payload = crawler.fetch(
        f'{_KWATER}/bidpblanc/bidpblancsttus/retrievePaginatedBidPblancList.do',
        method='POST', json={'dmaSearchData': params},
        headers={'Referer': crawler.base_url, 'X-Requested-With': 'XMLHttpRequest'},
    ).json()
    if payload['message']['code'] != 'success':
        raise ValueError('전자조달 조회 실패')
    data = payload['data']
    info, rows = data['pagination'], data['list']
    size = info['recordCountPerPage']
    if (info['pageIndex'] != page or size != 50 or info['pageSize'] < page
            or not isinstance(rows, list)):
        raise ValueError('응답 페이지 불일치')
    expected = min(size, info['totalCount'] - (page - 1) * size)
    return _parse_rows(rows, _kwater_notice, last=page == info['pageSize'],
                       missing=max(0, expected - len(rows)))


def _korail_notice(row):
    number, revision, posted = row['zzbidinv'], row['zzstnum'], row['zzbid_erdat']
    if not re.fullmatch(r'[0-9]+-[0-9]+', number) or not re.fullmatch(r'[0-9]+', revision):
        raise ValueError('공고번호·차수 오류')
    deadline = None
    if row.get('zzbid_edat') and row['zzbid_edat'] != '00000000':
        deadline = _deadline(row['zzbid_edat'], row.get('zzbid_etim'))
    return Notice(
        f'{number}-{revision}', row['description'],
        f'{_KORAIL}/goods/inDetail.do?gubun=5&zzbidinv={number}&zzstnum={revision}&erdat={posted}',
        _day(posted), '한국철도공사', deadline,
        extra={'notice_number': number, 'revision': revision, 'department': row.get('eknam')},
        status='취소공고' if row.get('zzbidinfo') == '3' else row.get('zzbidinfo_new_t') or '',
        bid_method=row.get('zzctrmethod_t') or '',
    )


def _korail(crawler, page):
    # 용역 탭(5)은 공고일 범위 전체를 한 번에 내려주고 화면에서 페이징한다.
    today = date.today()
    fields = {
        'I_ZZBIDTYPECODE': '5', 'I_ZZCTRMETHOD': '', 'I_BSART': '', 'I_ZZBIDINV': '',
        'I_DESCRIPTION': '', 'I_ERDAT_FR': (today - timedelta(days=30)).strftime('%Y%m%d'),
        'I_ERDAT_TO': today.strftime('%Y%m%d'), 'I_SDAT_FR': '', 'I_SDAT_TO': '', 'I_LIFNR': '',
    }
    params = [{'name': key, 'value_string': value} for key, value in fields.items()]
    payload = crawler.fetch(
        f'{_KORAIL}/comnRfc.do', method='POST',
        headers={'Referer': crawler.base_url, 'X-Requested-With': 'XMLHttpRequest'},
        data={'p': json.dumps(params), 'fn': json.dumps({'ZFUNCNM': 'ZMME_EBID_INFO_0009F'})},
    ).json()
    result = {item['name']: item['value'] for item in json.loads(payload['data'])['itab']}
    if result['E_SUBRC'] != 'S' or not isinstance(result['ET_ZSMMEEBID0083'], list):
        raise ValueError('용역 목록 조회 실패')
    return _parse_rows(result['ET_ZSMMEEBID0083'], _korail_notice, last=True)


def _expressway_notice(row):
    number, bid, rev = row['noti_no'], str(row['bid_no']), str(row['bid_rev'])
    if row['noti_cls'] != 'SV' or not all(value.isdigit() for value in (number, bid, rev)):
        raise ValueError('용역 번호·차수 오류')
    params = urlencode({
        'menuId': 'NPRO12001', 'portal_yn': 'Y',
        'noti_cont_id': UUID(row['noti_cont_id']), 'noti_id': UUID(row['noti_id']),
        'noti_no': number, 'bid_no': bid, 'bid_rev': rev,
    })
    status = {'CB': '취소공고', 'FY': '변경공고', 'GY': '재공고'}
    methods = {'CTA': '일반경쟁', 'CTH': '제한경쟁'}
    end = row.get('bid_end_dt')
    if end and not re.fullmatch(r'[0-9]{8}(?:[0-9]{4})?', end):
        raise ValueError('입찰마감일시 자릿수 오류')
    return Notice(
        f'{number}-{bid}-{rev}', row['noti_nm'], f'{_EX}/default.do?{params}',
        _day(row['noti_date']), '한국도로공사',
        _deadline(end[:8], end[8:]) if end else None,
        extra={'notice_number': number, 'bid_no': bid, 'revision': rev},
        status=status.get(row['prog_sts'], ''), bid_method=methods.get(row.get('cpt_terms'), ''),
    )


def _expressway(crawler, page):
    # 비로그인 용역 공개 메뉴. 홈페이지의 최근 5건이 아닌 기간 전체 목록을 조회한다.
    home = crawler.fetch(allow_redirects=False)
    token = BeautifulSoup(home.text, 'html.parser').select_one('meta[name=_csrf]')['content']
    today = date.today()
    rows = crawler.fetch(
        f'{_EX}/ui/sp/expro/bidnoti/findListBidNoti.do', method='POST',
        headers={'X-CSRF-TOKEN': token, 'Referer': crawler.base_url, 'menucode': 'NPRO12001',
                 'X-Requested-With': 'XMLHttpRequest'},
        json={'page': 'noti', 'noti_cls': 'SV', 'status': 'Z', 'arr_status': ['EY', 'GY', 'CB', 'FY'],
              'from_noti_date': (today - timedelta(days=30)).strftime('%Y%m%d'),
              'to_noti_date': today.strftime('%Y%m%d')},
        allow_redirects=False,
    ).json()
    if not isinstance(rows, list):
        raise ValueError('도로공사 용역 목록 조회 실패')
    return _parse_rows(rows, _expressway_notice, last=True)


def _lh_posted(crawler, url, uid, title):
    """목록에는 마감일만 있다. 상세의 번호·차수·건명이 일치할 때만 공고일을 쓴다."""
    response = crawler.fetch(url, allow_redirects=False)
    soup = BeautifulSoup(response.text, 'html.parser')
    table = soup.select_one('table[summary="공고일반정보"]')

    def field(name):
        return table.select_one(f'label[for="{name}"]').parent.find_next_sibling('td')

    heading = field('bidnmkor')
    for note in heading.select('font'):
        note.decompose()
    if (''.join(field('bidnum').get_text().split()) != uid
            or ''.join(heading.get_text().split()) != ''.join(title.split())):
        raise ValueError('원문 불일치')
    return datetime.strptime(field('tndrbidregdt').get_text(strip=True), '%Y/%m/%d')


def _load_lh_dates():
    try:
        entries = json.loads(_LH_CACHE_PATH.read_text(encoding='utf-8'))
        if not isinstance(entries, list):
            return {}
        dates = {}
        for entry in entries[-_LH_CACHE_LIMIT:]:
            if not isinstance(entry, list) or not all(isinstance(v, str) for v in entry):
                return {}
            uid, title, deadline, status, posted = entry
            key = uid, title, datetime.fromisoformat(deadline), status
            dates[key] = datetime.fromisoformat(posted)
        return dates
    except (OSError, ValueError, RecursionError):
        return {}


def _save_lh_dates(dates):
    path = _LH_CACHE_PATH
    temp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile('w', dir=path.parent, encoding='utf-8', delete=False) as out:
            temp = Path(out.name)
            json.dump([[uid, title, deadline.isoformat(), status, posted.isoformat()]
                       for (uid, title, deadline, status), posted in dates.items()], out, ensure_ascii=False)
        temp.replace(path)
    except (OSError, UnicodeError):
        # 쓰기 실패 시에도 직전 파일과 이번 실행의 메모리 캐시를 유지한다.
        if temp is not None:
            with suppress(OSError):
                temp.unlink()


def _lh_service(crawler, page):
    # 공고일 검증은 매 실행 최대 10건. 미확인 건은 다음 회차에 이어 본다.
    if page == 1 or not hasattr(crawler, '_lh_remaining'):
        crawler._lh_remaining = _LH_DETAILS
    if not getattr(crawler, '_lh_cache_loaded', False):
        # 스케줄러가 먼저 복원한 공고 외에 아직 저장되지 않은 상세 확인 결과도 이어 쓴다.
        saved = _load_lh_dates()
        dates = {k: v for k, v in getattr(crawler, '_lh_dates', {}).items() if k not in saved}
        dates.update(saved)
        crawler._lh_dates = dict(list(dates.items())[-_LH_CACHE_LIMIT:])
        crawler._lh_cache_loaded = True
    cache = crawler._lh_dates
    changed = False
    start = (page - 1) * 10 + 1
    response = crawler.fetch(params={'s_cstrtnJobGbCd': '20', 'targetRow': start})
    form = BeautifulSoup(response.text, 'html.parser').select_one('form[name=pform]')
    if (form.select_one('input[name=targetRow]')['value'] != str(start)
            or form.select_one('input[name=s_cstrtnJobGbCd]')['value'] != '20'):
        raise ValueError('LH 용역 목록 페이지 불일치')
    options = form.select('select[onchange*="changePage"] option')
    last = not any(int(option['value']) > start for option in options)
    items, skipped = [], 0
    for row in form.select('table[summary="목록정보"] tbody tr'):
        try:
            number, revision = re.fullmatch(
                r"fn_dds_open\('([0-9]+)',\s*'([0-9]+)',\s*'20',\s*'[YN]'\);?",
                row['onclick'].strip()).groups()
            cells = [' '.join(cell.get_text(' ', strip=True).split()) for cell in row.select('td')]
            title = cells[3].removeprefix('[지문]').strip()
            if not title or cells[0] != number or cells[1] != '용역':
                raise ValueError('용역 공고번호·업무·건명 오류')
            uid = f'{number}-{revision}'
            url = f'{_LH}.BidsrvcsDetailListCmd.dev?bidNum={number}&bidDegree={revision}'
            deadline = datetime.strptime(cells[5], '%Y/%m/%d %H:%M')
            state = cells[2] + cells[7]
            status = ('취소공고' if '취소' in state else
                      '변경공고' if re.search('정정|변경|연기', state) else '')
            key = uid, title, deadline, status
            if key not in cache:
                if not crawler._lh_remaining:
                    crawler.errors.append(f'LH 상세 조회 {_LH_DETAILS}건 상한, 남은 공고 미확인')
                    last = True
                    break
                crawler._lh_remaining -= 1
                cache[key] = _lh_posted(crawler, url, uid, title)
                changed = True
                if len(cache) > _LH_CACHE_LIMIT:
                    del cache[next(iter(cache))]
            items.append(Notice(
                uid, title, url, cache[key], '한국토지주택공사', deadline,
                extra={'notice_number': number, 'revision': revision, 'department': cells[6]},
                status=status, bid_method=cells[4],
            ))
        except requests.RequestException:
            crawler.errors.append('LH 용역 상세 요청 실패, 남은 공고 미확인')
            last = True
            break
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            skipped += 1
    if changed:
        _save_lh_dates(cache)
    cutoff = getattr(crawler, 'checked_since', date.min)
    if not last and not crawler._lh_remaining and (
            skipped or any(item.posted.date() >= cutoff or item.deadline.date() >= date.today()
                           for item in items)):
        crawler.errors.append(f'LH 상세 조회 {_LH_DETAILS}건 상한, 다음 쪽 미확인')
        last = True
    return Page(items, last=last, skipped=skipped)


FEEDS = {
    'cleaneye_bid': Feed('클린아이 지방공공기관 입찰공고', f'{_CLEANEYE}/bidInfoList.do',
                         _cleaneye, max_pages=25),
    'kwater_bid': Feed('한국수자원공사 전자조달 입찰공고', f'{_KWATER}/wq/index.do?w2xPath=/ui/index.xml',
                       _kwater),
    'korail_bid': Feed('한국철도공사 전자조달 용역 입찰공고', f'{_KORAIL}/goods/inList.do?gubun=5',
                       _korail, max_pages=1, ordered=False),
    'lh_service': Feed('한국토지주택공사 전자조달 용역 입찰공고', f'{_LH}.BidMasterListCmd.dev',
                       _lh_service, follow_active=True),
    'ex_service': Feed('한국도로공사 전자조달 용역 입찰공고', f'{_EX}/default.do',
                       _expressway, max_pages=1, ordered=False),
}
