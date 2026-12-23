"""
수행이력 조회(g2b_history) — 나라장터 API 기간 한도 회귀 테스트.

2026-12-03 확인: 개찰결과·낙찰결과·계약현황 API 모두 조회 기간이 달력 7일을 넘으면
HTTP 200 에 `07:입력범위값 초과 에러` 로 온다 (7일 정상, 8일 오류). 월 단위 조회는 전부 실패해
항상 0건이 됐다. 이 테스트는 API 를 부르지 않고 요청 조건만 검사한다.
"""
from datetime import datetime, timedelta

import g2b_history as h

NOW = datetime(2026, 12, 3, 12, 0)


def _day(s):
    return datetime.strptime(s[:8], '%Y%m%d')


def _span_days(begin, end):
    """달력 기준 포함 일수 (시작일과 종료일을 모두 센다)."""
    return (_day(end) - _day(begin)).days + 1


# ── 기간 창 ────────────────────────────────────────────────────────────────

def test_windows_never_exceed_api_limit():
    periods = h.window_periods(NOW)
    assert periods
    for begin, end in periods:
        assert _span_days(begin, end) <= h.API_MAX_DAYS


def test_windows_are_contiguous_and_start_today():
    periods = h.window_periods(NOW)
    assert periods[0][1].startswith('20261203')
    for (b1, _), (_, e2) in zip(periods, periods[1:]):
        # 앞 창의 시작일 바로 전날이 다음 창의 종료일 — 빈틈도 겹침도 없다
        assert _day(e2) == _day(b1) - timedelta(days=1)


def test_windows_cover_history_months_but_not_more_than_one_extra_window():
    periods = h.window_periods(NOW)
    covered = _span_days(periods[-1][0], periods[0][1])
    want = round(h.HISTORY_MONTHS * 365 / 12)
    assert want <= covered < want + h.API_MAX_DAYS


# ── 조회 호출량 ────────────────────────────────────────────────────────────

def test_fetch_bid_results_stays_within_limit_and_budget(monkeypatch):
    calls = []

    def fake_safe_get(url, params, timeout=25):
        calls.append((url, params))
        return [], None

    monkeypatch.setattr(h, 'safe_get', fake_safe_get)
    periods = h.window_periods(NOW)
    queries = ['통합운영센터']
    h.fetch_bid_results('KEY', queries, periods)

    assert len(calls) == len(queries) * 2 * len(periods)
    assert len(calls) <= h.MAX_CALLS_PER_LOOKUP
    for _, p in calls:
        assert _span_days(p['inqryBgnDt'], p['inqryEndDt']) <= h.API_MAX_DAYS


def test_default_lookup_budget_matches_constants():
    # 검색어 수 × API 2개 × 창 수 가 상한 안이어야 한다 (같은 키를 정기 크롤러도 쓴다)
    total = h.MAX_QUERIES * 2 * len(h.window_periods(NOW))
    assert total <= h.MAX_CALLS_PER_LOOKUP


# ── 계약현황 ───────────────────────────────────────────────────────────────

def test_find_contract_uses_short_windows_from_notice_date(monkeypatch):
    calls = []

    def fake_safe_get(url, params, timeout=25):
        calls.append(params)
        return [], None

    monkeypatch.setattr(h, 'safe_get', fake_safe_get)
    item = {'bidNtceNm': '스마트도시 통합운영센터 정보시스템 유지관리 용역',
            'opengDt': '2026-10-01 10:00:00'}
    assert h.find_contract('KEY', item, NOW) is None

    assert 1 <= len(calls) <= h.CONTRACT_WINDOWS
    assert calls[0]['inqryBgnDate'] == '20261001'
    for p in calls:
        assert _span_days(p['inqryBgnDate'], p['inqryEndDate']) <= h.API_MAX_DAYS
    # 창이 이어진다
    for a, b in zip(calls, calls[1:]):
        assert _day(b['inqryBgnDate']) == _day(a['inqryEndDate']) + timedelta(days=1)


def test_find_contract_stops_at_first_match(monkeypatch):
    calls = []

    def fake_safe_get(url, params, timeout=25):
        calls.append(params)
        if len(calls) == 2:
            return [{'cntrctNm': '스마트도시 통합운영센터 정보시스템 유지관리',
                     'corpList': '[1^2^3^가나다기업^5]', 'thtmCntrctAmt': '1000',
                     'cntrctDate': '2026-10-12'}], None
        return [], None

    monkeypatch.setattr(h, 'safe_get', fake_safe_get)
    item = {'bidNtceNm': '스마트도시 통합운영센터 정보시스템 유지관리 용역',
            'opengDt': '2026-10-01 10:00:00'}
    got = h.find_contract('KEY', item, NOW)
    assert got and got['winner'] == '가나다기업'
    assert len(calls) == 2


def test_find_contract_without_date_does_no_request(monkeypatch):
    monkeypatch.setattr(h, 'safe_get', lambda *a, **k: (_ for _ in ()).throw(AssertionError('호출하면 안 됨')))
    assert h.find_contract('KEY', {'bidNtceNm': '스마트도시 통합운영센터 정보시스템 유지관리'}, NOW) is None


# ── 검색어 ─────────────────────────────────────────────────────────────────

def test_notice_prefix_is_not_a_query():
    title = '용역 입찰공고(재공고, 협상에의한계약) - 2027년 스마트도시 통합운영센터 정보시스템 유지관리'
    queries = h.build_queries(title)
    assert queries
    for q in queries:
        assert '공고' not in q and '협상' not in q
    assert '통합운영센터' in queries[0] or '정보시스템' in queries[0]


def test_prefix_rule_keeps_real_title_with_subtitle():
    # '(재공고)' 뒤에 본문이 있고 하이픈은 부제 앞에 있는 제목 — 본문을 지우면 안 된다
    assert '청년일자리' in h.normalize_title('(재공고) 청년일자리 통합지원 사업 - 부제')
    assert h.normalize_title('(입찰공고) 청년일자리 통합지원 사업').startswith('청년일자리')


# ── 계약현황 링크 (낙찰/계약 업체 → 계약현황 상세) ─────────────────────────

CONTRACT_URL = 'https://www.g2b.go.kr/link/FIUA027_01/single/?ctrtNo=R26TA02449255&ctrtChgOrd=00&prcmBsneSeCd=조070002&srchName=ctrtCrst&openUrl=Y'


def test_find_contract_returns_detail_url(monkeypatch):
    monkeypatch.setattr(h, 'safe_get', lambda url, params, timeout=25: ([{
        'cntrctNm': '스마트도시 통합운영센터 정보시스템 유지관리', 'corpList': '[1^주계약업체^단독^가나다기업^홍길동]',
        'thtmCntrctAmt': '1000', 'cntrctDate': '2026-10-12', 'cntrctDtlInfoUrl': CONTRACT_URL}], None))
    item = {'bidNtceNm': '스마트도시 통합운영센터 정보시스템 유지관리 용역', 'opengDt': '2026-10-01 10:00:00'}
    got = h.find_contract('KEY', item, NOW)
    assert got['url'] == CONTRACT_URL and got['winner'] == '가나다기업'


def test_find_contract_matches_by_notice_number_even_if_names_differ(monkeypatch):
    """계약명이 공고명과 많이 달라도 공고번호(ntceNo)가 같으면 같은 사업이다."""
    monkeypatch.setattr(h, 'safe_get', lambda url, params, timeout=25: ([
        {'cntrctNm': '전혀 다른 이름의 계약', 'ntceNo': 'R26BK00000001', 'corpList': '[1^주계약업체^단독^다른기업^x]',
         'cntrctDtlInfoUrl': 'https://x/other'},
        {'cntrctNm': '완전히 달라진 사업명 표기', 'ntceNo': 'R26BK01787656', 'corpList': '[1^주계약업체^단독^가나다기업^x]',
         'cntrctDtlInfoUrl': CONTRACT_URL}], None))
    item = {'bidNtceNm': '스마트도시 통합운영센터 정보시스템 유지관리 용역', 'bidNtceNo': 'R26BK01787656',
            'opengDt': '2026-10-01 10:00:00'}
    got = h.find_contract('KEY', item, NOW)
    assert got and got['url'] == CONTRACT_URL and got['winner'] == '가나다기업'


def test_find_contract_url_missing_is_none_not_error(monkeypatch):
    monkeypatch.setattr(h, 'safe_get', lambda url, params, timeout=25: ([{
        'cntrctNm': '스마트도시 통합운영센터 정보시스템 유지관리', 'corpList': '[1^2^3^가나다기업^5]'}], None))
    item = {'bidNtceNm': '스마트도시 통합운영센터 정보시스템 유지관리 용역', 'opengDt': '2026-10-01 10:00:00'}
    assert h.find_contract('KEY', item, NOW)['url'] is None
