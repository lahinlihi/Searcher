"""나라장터 공고·사전규격의 공통 페이지 처리. 키가 포함된 요청 URL은 기록하지 않는다."""
import time
import requests


_blocked_until = {}


class PageError(Exception):
    """요청 URL이나 원본 응답을 노출하지 않는 진단 메시지."""


def _get_page(crawler, params):
    page = params['pageNo']
    key = crawler.service_key
    if time.monotonic() < _blocked_until.get(key, 0):
        raise PageError('호출 제한(429)으로 같은 인증키의 요청을 일시 중지했습니다.')
    for attempt in range(2):
        try:
            response = requests.get(crawler.BASE_URL + crawler.endpoint, params=params, timeout=30)
            if response.status_code == 429:
                _blocked_until[key] = time.monotonic() + 3600
                raise PageError('호출 제한(429)으로 1시간 동안 요청을 쉽니다.')
            response.raise_for_status()
            return response.json()['response']
        except requests.exceptions.SSLError:
            raise PageError('인증서 확인 실패') from None
        except (requests.Timeout, requests.ConnectionError):
            if attempt or crawler.page_retries:
                raise PageError('통신 지연으로 중단했습니다.') from None
            # 한 회차에 한 페이지만 재요청한다. 앞쪽 페이지를 다시 읽지 않는다.
            crawler.page_retries += 1
            print(f'[{crawler.site_name}] {page}쪽 응답 지연, 한 번 재시도합니다.')
            cancel = getattr(crawler, 'cancel_event', None)
            if cancel is None:
                time.sleep(5)
            elif cancel.wait(5):
                raise PageError('수집 중지') from None


def fetch_pages(crawler, start_date, end_date, *, key_name, number_field):
    rows = []
    seen = set()
    crawler.page_retries = 0
    crawler.pages_read = 0
    crawler.page_checks = []
    crawler.expected_count = None
    size = crawler.num_of_rows
    if size <= 0:
        crawler.errors.append('한 쪽당 공고 수를 확인하세요.')
        return []
    params = {
        key_name: crawler.service_key, 'numOfRows': size, 'type': 'json', 'inqryDiv': '1',
        'inqryBgnDt': start_date.strftime('%Y%m%d0000'),
        'inqryEndDt': end_date.strftime('%Y%m%d2359'),
    }
    # 총 건수가 계속 증가하는 응답에서도 처음 조회한 범위를 넘겨 무한히 돌지 않는다.
    page = 1
    last_page = 1
    while page <= last_page:
        cancel = getattr(crawler, 'cancel_event', None)
        if cancel and cancel.is_set():
            crawler.errors.append('수집 중지')
            break
        try:
            response = _get_page(crawler, {**params, 'pageNo': page})
            code = response['header']['resultCode']
            if code != '00':
                if str(code) in ('22', '429'):
                    _blocked_until[crawler.service_key] = time.monotonic() + 3600
                raise PageError('조달청 응답 오류 ' + (str(code) if str(code).isdigit() else ''))
            body = response['body']
            total = int(body['totalCount'])
            if total < 0 or (page > 1 and total < crawler.expected_count):
                raise PageError('조회 중 전체 건수가 줄어 검증이 필요합니다.')
            if page == 1:
                last_page = max(1, (total + size - 1) // size)
            crawler.expected_count = total
            items = body.get('items') or []
            if isinstance(items, dict):
                items = items.get('item', items)
            if isinstance(items, dict):
                items = [items]
            if not isinstance(items, list) or any(not isinstance(r, dict) or not r.get(number_field) for r in items):
                raise PageError('공고번호 또는 목록 형식을 확인하세요.')
            if not items and len(rows) < total:
                raise PageError('전체 건수에 도달하기 전에 빈 목록이 반환됐습니다.')
            ids = [(r[number_field], str(r.get('bidNtceOrd') or '000').strip().zfill(3)) for r in items]
            identities = set(ids)
            new = identities - seen
            sample = next((str(n) if order == '000' else f'{n}-{order}'
                           for n, order in ids if (n, order) in new), None)
            crawler.record_page(page, len(new), len(items) - len(new), sample=sample)
            if identities and identities.issubset(seen):
                raise PageError('같은 페이지가 반복됐습니다.')
            seen.update(identities)
            crawler.pages_read += 1
            rows.extend(items)
            print(f'  페이지 {page}: {len(items)}건 (전체 {total}건)')
            if len(rows) >= total or page == last_page:
                if len(seen) != total or len(rows) != total:
                    raise PageError(f'전체 {total}건 중 서로 다른 공고 {len(seen)}건 확인')
                break
            if len(items) < size:
                raise PageError(f'요청한 {size}건 중 {len(items)}건만 수신했습니다.')
            page += 1
        except requests.HTTPError as exc:
            crawler.errors.append(f'{page}쪽 HTTP 오류 {getattr(exc.response, "status_code", "")}')
            break
        except (requests.RequestException, KeyError, TypeError, AttributeError, ValueError) as exc:
            crawler.errors.append(f'{page}쪽 응답 처리 실패 ({type(exc).__name__})')
            break
        except PageError as exc:
            crawler.errors.append(f'{page}쪽 {exc}')
            break
    return rows
