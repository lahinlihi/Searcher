# 수주 이력 저장소 1차 구현 계획

[제품 계약 69절](../../product-contract.md)을 기준으로 Flask와 독립된 SQLite 저장소를 만든다.
업체명 검색 → 사업자번호별 결과 → 계약 합계와 낙찰·계약 목록 순서로 기존 화면 안에서 이동한다.
공통 IBM Plex Sans KR, 본문·보조·강조·배경·구분선 색상은 hs-theme의 ink, muted, brand-ink, bg, line을 쓴다.
좁은 화면에서는 금액과 날짜를 제목 아래에 두고 넓은 화면에서는 오른쪽에 정렬한다.

- [x] `award_db.py`와 `tests/test_award_store.py`에서 임시 DB에 재적재, 구버전, 공동수급, 개인정보 제외를 확인한다.
- [x] `award_store.py`와 `tests/test_award_collector.py`에서 가짜 응답으로 총건수, 쪽 반복, 7일 경계, 호출 상한, 잠금과 재개를 확인한다.
- [x] `award_queries.py`, `routes/awards.py`와 화면을 연결한다. 상호 변형, 번호 누락, 다중 수요기관, 페이징과 공고 연결을 확인한다.
- [x] `scheduler.py`의 기존 수집 잠금 안에 09시 후속 실행과 야간 보충을 연결한다. 관리자 로그에 수집 기간을 표시한다.
- [ ] 설치된 Flask와 APScheduler로 `tests/test_awards_api.py`, `tests/test_award_schedule.py` 및 전체 회귀 시험을 실행한다. 구현 환경에서는 이들 의존성에 접근할 수 없어 함수 단위 대역 시험만 진행했다.
- [ ] 팀장이 한 기간의 쪽별 고유 번호, 상세 연결, 저장 결과를 대조한다. 2026-12-23 15:18 실조회에서 12-16~12-22 낙찰 694건은 1쪽에 저장됐다. 계약은 5쪽 4,995건을 저장한 뒤 총건수 변동으로 중단돼 전체 대조가 남았다.

### 계약 9쪽 후속 검증

- [x] `tests/test_award_store.py`에서 단독·공동 업체와 기관 이름의 대괄호를 재현한다. `award_db.py`의 판독과 개인정보 제거에 같은 그룹 경계를 쓴다.
- [x] 임시 DB에서 목록 오류·구버전·재판독을 검증한다. `award_db.reparse(c)`는 미판독 계약만 처리하고 복구한 건수를 반환한다.
- [x] `tests/test_award_collector.py`에서 쪽별 누락 1%와 초과, 중복·중단을 대조한다. `award_store.py`에서 저장할 수 없는 항목만 건너뛰고 센다.
- [x] `award_queries.coverage(c)`와 관리자 로그에서 미판독 계약 수와 최근 누락 수를 확인한다. 임시 DB와 모의 응답, Node 시험만 사용한다.

## 저장 구조

`data/awards.db`는 WAL 모드다. 금액은 원 단위 정수, 지분과 낙찰률은 백분율 실수다.
날짜와 시각은 각각 `YYYY-MM-DD`, `YYYY-MM-DD HH:MM:SS` 형식이다.

| 표 | 기본키 | 나머지 열 |
|---|---|---|
| `award_results` | notice_no, notice_order, classification_no, rebid_no | name, winner_name, winner_bizno, amount, rate, participants, opening_at, agency_code, agency_name, final_date, registered_at |
| `contracts` | contract_no | name, business_division, method, conclusion_date, period, total_amount, this_term_amount, notice_no, request_no, agency_code, agency_name, jurisdiction, classification_no, classification_name, middle_name, large_name, joint_flag, long_term, detail_url, registered_at, changed_at, corp_list_raw, demand_list_raw, unparsed |
| `contract_parties` | contract_no, position | bizno, name, role, participation, share |
| `contract_demand_agencies` | contract_no, position | code, name, agency_type |
| `award_fetch_windows` | api, window_start, window_end | status, total_count, rows_saved, new_rows, pages, started_at, finished_at, error, skipped_rows |

사업자번호·상호, 수요기관 코드·이름, 공고번호, 낙찰일·계약일에 인덱스를 둔다. 두 관계 표는 계약번호를 외래키로 쓴다.
목록 원문의 대표자명·미상 칸과 기관의 연락처 칸은 저장 전에 비운다. 한 목록이라도 판독하지 못하면 계약과 가린 원문만 저장하고 두 관계 표는 비워 둔다.
계약 총액이 양수일 때만 총액을 쓰고 그 외에는 이번 차수 금액을 쓴다. 목록에는 전체 금액과 공동 지분을 표시한다.
업체·연도별 합계와 수요기관별 업체 합계에는 지분이 있으면 해당 비율을, 없으면 전액을 반영한다.
같은 업체가 같은 계약에서 여러 역할을 맡아도 한 번만 센다.

## 실행과 재개

- 09시 회차 종료 직후 어제까지 7일을 두 API에서 다시 읽는다. 01시 30분에 최근 60개월(5년)의 공백을 낙찰부터 거슬러 올라간다. 계약은 기본 20개 기간까지다. 팀장이 2022년 1월의 한 주에서 계약 총건수 9,095건을 확인했다.
- 계약현황은 요청한 쪽당 999건을 반환했다. 요청 사이 1.5초, 실행당 두 API 합계 700회가 상한이다. 표본 주간은 낙찰 1회와 계약 25회가 필요하다. 매주 같은 쪽 수라면 낙찰 261개 기간과 계약 20개 기간에 761회가 필요해 700회에서 멈추고 다음 실행에 이어 간다.
- 최근 기간에는 조회 중에도 `totalCount`가 증가할 수 있다. 빈 쪽이 오거나 쪽 수 × 999가 최신 총건수에 도달할 때까지 읽는다. 총건수 감소, 쪽 번호 불일치, 동일 쪽 반복, 00 이외의 응답 코드는 실행을 중단한다.
- `rows_saved`는 같은 기간의 한 번의 조회에서 원천 번호와 버전이 같은 행을 한 번만 센다. 기저장 행과 정정도 포함하며 `new_rows`는 최초 입력만 센다. 계약번호 누락 등으로 저장할 수 없는 항목은 `skipped_rows`로 세고 한 쪽의 1%를 초과하면 해당 쪽을 되돌리고 중단한다. 마지막에 고유 저장 수와 건너뛴 수의 합이 최신 총건수보다 작으면 `partial`(`drift`)로 기록한다. 다음 보충에서 미완료 기간을 첫 쪽부터 먼저 읽는다.
- 시험 명령 `python -m award_store --api award --start 20261216 --end 20261222`는 실서비스를 호출한다. 운영 수집과 같은 잠금을 잡고 자료와 조회 기록은 임시 DB에만 저장한다.
