"""공식 공고와 기존 수집 결과의 한 쪽 대조. 쓰기와 자동 전환은 하지 않는다."""
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
import json
import os
import re
from xml.etree import ElementTree

import requests

from deduplication import normalize_title
from .ca_bundle import get_ca_bundle


# 신청한 계정별로만 켠다. 기존 조달청 키를 자동으로 사용하지 않는다.
_SERVICES = {
    'lh_service': ('HIGHSEARCH_LH_API', 'B552555/OpenBidInfoList/getOpenBidInfo'),
    'kstartup': ('HIGHSEARCH_KSTARTUP_API', 'B552735/kisedKstartupService02/getAnnouncementInformation02'),
}


def official_status():
    """관리 화면에 전달할 상태. 키의 일부도 반환하지 않는다."""
    return {
        site: {'enabled': os.getenv(prefix + '_ENABLED') == '1',
               'configured': bool(os.getenv(prefix + '_KEY', '').strip())}
        for site, (prefix, _) in _SERVICES.items()
    }


def _lh_items(content):
    root = ElementTree.fromstring(content)
    if root.findtext('header/resultCode', '').strip() not in ('00', '000', '0'):
        raise ValueError('LH 응답 오류')
    body = root.find('body')
    if body is None:
        raise ValueError('LH 목록 없음')
    items = [{field.tag: (field.text or '').strip() for field in node}
             for node in body.iter('item')]
    if not items and body.findtext('totalCount', '').strip() != '0':
        raise ValueError('빈 목록 확인 불가')
    return items


def _kstartup_items(content):
    obj = json.loads(content)
    data = obj['data']
    if isinstance(data, dict):  # 공공데이터포털 명세의 data.item 배열
        data = data['item']
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ValueError('공고 형식 변경')
    total = int(obj.get('totalCount', len(data)))
    if (int(obj.get('currentCount', len(data))) != len(data)
            or len(data) > total or (not data and total)):
        raise ValueError('공고 수 불일치')
    return data


def _field(row, key):
    if hasattr(row, key):
        return getattr(row, key)
    if isinstance(row, dict):
        return row.get(key)
    return row[key]  # sqlite3.Row


def _deadline(value):
    """날짜만 있는 경우 시각을 만들지 않는다. 기존 23:59:59 표시는 일자까지만 비교한다."""
    if not value:
        return None
    text = str(value).strip()
    if re.fullmatch(r'\d{8}(?:\d{4}(?:\d{2})?)?', text):
        fmt = {8: '%Y%m%d', 12: '%Y%m%d%H%M', 14: '%Y%m%d%H%M%S'}[len(text)]
        parsed = datetime.strptime(text, fmt)
        return parsed.date() if len(text) == 8 else parsed
    parsed = datetime.fromisoformat(text)
    return parsed.date() if len(text) == 10 or parsed.time() == time(23, 59, 59) else parsed


def _deadline_differs(a, b):
    if a is None or b is None:
        return False
    if isinstance(a, datetime) and isinstance(b, datetime):
        return a != b
    return a.isoformat()[:10] != b.isoformat()[:10]


def _notice(site, item):
    if site == 'lh_service':
        number = str(item.get('bidNum', '')).strip()
        revision = str(item.get('bidDegree', '')).strip()
        title = item.get('bidnmKor')
        deadline = item.get('tndrdocAcptEndDtm')
        # 빈 차수는 00으로 간주하지 않는다.
        if not re.fullmatch(r'[0-9]+', revision):
            return None
    else:
        number = str(item.get('pbanc_sn', '')).strip()
        revision = '0'
        title = item.get('biz_pbanc_nm')
        deadline = item.get('pbanc_rcpt_end_dt')
    if not re.fullmatch(r'[0-9]+', number) or not isinstance(title, str) or not title.strip():
        return None
    return (number, int(revision)), normalize_title(title), deadline


def _compare(site, local_rows, items, report):
    """제목 일치만으로 매칭하지 않는다. 차수가 다르면 별개 공고로 남긴다."""
    local = defaultdict(list)
    pattern = r'([0-9]+)-([0-9]+)' if site == 'lh_service' else r'([0-9]+)'
    for row in local_rows:
        match = re.fullmatch(f'FEED:{site}:' + pattern, _field(row, 'tender_number') or '')
        if match:
            key = (match[1], int(match[2]) if site == 'lh_service' else 0)
            local[key].append(row)
    report['local_count'] = sum(map(len, local.values()))
    report['count'] = len(items)
    parsed = [_notice(site, item) for item in items]
    frequency = Counter(entry[0] for entry in parsed if entry)
    if items and not frequency:
        raise ValueError('비교 가능한 공고 없음')
    numbers = {number for number, _ in local}
    for entry in parsed:
        if not entry:
            report['ambiguous'] += 1
            continue
        key, title, raw_deadline = entry
        matches = local.get(key, [])
        if frequency[key] != 1 or len(matches) > 1:
            report['ambiguous'] += 1
        elif not matches:
            report['conflicts' if key[0] in numbers else 'api_only'] += 1
        elif normalize_title(_field(matches[0], 'title')) != title:
            report['conflicts'] += 1
        else:
            try:
                deadline = _deadline(raw_deadline)
                saved = _deadline(_field(matches[0], 'deadline_date'))
            except (ValueError, OverflowError):
                report['ambiguous'] += 1
                continue
            report['matched'] += 1
            if _deadline_differs(deadline, saved):
                report['deadline_conflicts'] += 1
            elif deadline and not saved:
                report['deadline_candidates'] += 1


def compare_official(site, rows, *, today=None):
    """관리자 설정이 있는 서비스만 첫 쪽 1회 조회. 장애 시 기존 수집 결과를 그대로 둔다."""
    prefix, path = _SERVICES[site]
    settings = official_status()[site]
    report = dict(count=0, matched=0, conflicts=0, deadline_conflicts=0,
                  deadline_candidates=0, api_only=0, ambiguous=0, local_count=0)
    if not settings['enabled']:
        return dict(report, status='disabled', message='공식 API 대조 꺼짐')
    if not settings['configured']:
        return dict(report, status='missing_key', message='공식 API 인증키 설정 필요')

    params = {'serviceKey': os.environ[prefix + '_KEY'].strip()}
    if site == 'lh_service':
        end = today or date.today()
        params.update(pageNo=1, numOfRows=100, tndrbidRegDtStart=(end - timedelta(days=6)).strftime('%Y%m%d'),
                      tndrbidRegDtEnd=end.strftime('%Y%m%d'))
    else:
        params.update(page=1, perPage=100, returnType='json')
    try:
        response = requests.get(f'https://apis.data.go.kr/{path}', params=params,
                                timeout=(4, 10), allow_redirects=False, verify=get_ca_bundle())
        if response.status_code != 200:
            return dict(report, status='error', message=f'공식 API 응답 HTTP {response.status_code}. 기존 수집 유지')
        items = (_lh_items if site == 'lh_service' else _kstartup_items)(response.content)
        _compare(site, rows, items, report)
    except requests.RequestException:
        # 예외 문자열에는 인증키가 포함된 URL이 들어갈 수 있다.
        return dict(report, status='error', message='공식 API 연결 오류. 기존 수집 유지')
    except (ElementTree.ParseError, ValueError, TypeError, LookupError, OverflowError, RecursionError):
        return dict(report, status='error', message='공식 API 응답 형식 또는 활용 승인 상태 확인 필요')
    if not items:
        return dict(report, status='empty', message='공식 API 조회 결과가 비어 있습니다.')
    message = (f"공식 API 첫 쪽 {report['count']}건 중 번호·제목 일치 {report['matched']}건, "
               f"마감 차이 {report['deadline_conflicts']}건, 번호·제목 확인 필요 "
               f"{report['conflicts'] + report['ambiguous']}건, 대조 대상 외 {report['api_only']}건")
    return dict(report, status='compared', message=message)
