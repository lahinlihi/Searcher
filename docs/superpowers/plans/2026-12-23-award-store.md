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

### 실자료 한 주 검토 후속 작업

[제품 계약 69절](../../product-contract.md)의 조회 기준을 아래 순서로 검증한다. 기존 목록의 글꼴·색상과 모바일 배치를 유지한다.

- [x] `tests/test_award_store.py`에서 기존 DB 재개방과 URL 복원을 재현한다. `award_db.py`에서 원본을 보존하고 인덱스로 현재 차수를 찾는다.
- [x] `tests/test_award_queries.py`에서 차수 도착 순서와 재등록, 혼합 지분, 기관 중복, 조회 범위의 빈틈을 재현한다. `award_queries.py`에서 현재 계약과 업체별 집계를 분리한다.
- [x] `tests/awards.test.cjs`로 기관 검색, 자료 안내, 금액, 주소 복원과 이전 응답 무시를 검증한다. 조회 경로·화면과 관리자 문구를 맞춘다.
- [x] 임시 SQLite와 모의 응답으로 회귀 시험 및 실행 계획을 확인한다. 실서비스·서버·운영 자료·커밋은 제외한다.
- [ ] Flask와 pytest 설치 환경에서 `tests/test_awards_api.py`의 로그인·기관 검색·자료 범위·개별 쪽 이동을 검증한다.

## 저장 구조

`data/awards.db`는 WAL 모드다. 금액은 원 단위 정수, 지분과 낙찰률은 백분율 실수다.
날짜와 시각은 각각 `YYYY-MM-DD`, `YYYY-MM-DD HH:MM:SS` 형식이다.

| 표 | 기본키 | 나머지 열 |
|---|---|---|
| `award_results` | notice_no, notice_order, classification_no, rebid_no | name, winner_name, winner_bizno, amount, rate, participants, opening_at, agency_code, agency_name, final_date, registered_at |
| `contracts` | contract_no | decided_no, base_no, change_order, name, business_division, method, conclusion_date, period, total_amount, this_term_amount, notice_no, request_no, agency_code, agency_name, jurisdiction, classification_no, classification_name, middle_name, large_name, joint_flag, long_term, detail_url, registered_at, changed_at, corp_list_raw, demand_list_raw, unparsed |
| `contract_parties` | contract_no, position | bizno, name, role, participation, share |
| `contract_demand_agencies` | contract_no, position | code, name, agency_type |
| `award_fetch_windows` | api, window_start, window_end | status, total_count, rows_saved, new_rows, pages, started_at, finished_at, error, skipped_rows, has_saved |
| `award_search_names` | kind, name | 업체·수요기관 검색용 고유 이름 |

사업자번호·상호, 수요기관 코드·이름, 공고번호, 낙찰일·계약일에 인덱스를 둔다. 두 관계 표는 계약번호를 외래키로 쓴다.
목록 원문의 대표자명·미상 칸과 기관의 연락처 칸은 저장 전에 비운다. 한 목록이라도 판독하지 못하면 계약과 가린 원문만 저장하고 두 관계 표는 비워 둔다.
계약 총액이 양수일 때만 총액을 쓰고 그 외에는 이번 차수 금액을 쓴다. 목록에는 전체 금액과 공동 지분을 표시한다.
단독은 보고값과 관계없이 100%로 계산한다. 공동·분담·혼합방식에서 양수인 지분만 `share_total`로 십진 합산한 뒤 원 단위로 반올림한다.
지분이 0이거나 빠지면 `unknown_count`와 `unknown_amount`에 건수와 계약 전체 금액을 따로 집계한다.
확인된 지분 금액이 없으면 `total_amount`(연도별 `amount`)는 null이다. 같은 업체가 같은 계약에서 여러 역할을 맡아도 한 번만 센다.
기관 계약 목록은 업체 수와 관계없이 한 행이고 참여 업체를 `parties`로 제공한다. 기관명은 쉼표를 포함할 수 있어 `agencies` 배열을 쓴다.

### 기존 사본 이관과 조회 인덱스

- `award_db.connect(path)`는 열이 빠져 있으면 쓰기 잠금을 잡고 다시 확인한 뒤 추가한다. 기존 사본에는 결정번호 원문이 없으므로 저장된 나라장터 상세 주소의 `ctrtNo`와 `ctrtChgOrd`로 1,000행씩 복원한다. 유효하지 않으면 `decided_no=''`, `base_no=contract_no`, `change_order=0`이다. 신규 적재는 13자리 영숫자와 2자리 숫자로 구성된 `dcsnCntrctNo`가 우선이다. 같은 버전을 다시 받아도 비어 있는 결정번호는 보완한다. 기존 통합번호와 업체·수요기관 행은 유지한다.
- 최초 이관은 한 트랜잭션에서 기존 행을 갱신하고 고유 이름을 채운다. 큰 사본은 다른 접속이 10초 잠금 대기를 넘기지 않도록 최초 한 번 단독으로 연다. 새 열을 채운 뒤 인덱스와 뷰를 생성한다. 재개방 시 이관과 이름 초기 적재를 반복하지 않는다.
- `current_contracts`는 `contract_versions(base_no, change_order DESC, registered_at DESC, contract_no DESC, conclusion_date)`로 기본번호별 첫 행을 찾는다. 등록 시각까지 같으면 통합번호 내림차순으로 결정한다. 연도는 같은 인덱스에서 날짜가 있는 00차 중 가장 이른 날, 없으면 저장된 모든 차수의 가장 이른 날로 정한다.
- 업체·기관 후보는 기존 `party_biz`, `party_name`, `demand_code`, `demand_name` 및 낙찰 인덱스로 찾는다. 부분 문자열은 `award_search_names`의 해당 종류에 속한 고유 이름만 검사한다. 업체·기관·낙찰을 추가하거나 이름을 갱신할 때 트리거로 후보를 등록한다. 사라진 이름도 후보 표에 남을 수 있어 실제 최신 계약·낙찰에 일치해야 결과에 넣는다.
- 조회 기간은 `rows_saved > 0`이거나 이전에 저장한 적 있는 구간(`has_saved`)만 합친다. 같은 기간 재시도가 첫 쪽에서 실패해도 기간은 유지한다. 관리자 실행별 저장 수·완료 판정과 재시도 기준은 그대로다.

### 오프라인 대조 (2026-12-23)

- `cb8fe01`의 저장 코드로 합성한 24,338행을 네 연결에서 동시에 열었다. 네 연결 모두 원본 24,338행과 기본번호 15,105개를 확인했다. 재개방 시 변경 0행, 무결성 검사 `ok`, 외래키 위반 0건이었다. 팀장 사본의 실제 계약 수를 뜻하지 않는다.
- 별도 합성 DB에 원본 계약 500만 행, 기본번호 300만 개, 업체 5만 곳, 기관 5천 곳을 넣었다. 계약당 업체와 기관은 한 곳씩이고 낙찰은 제외했다. 첫 쪽 20건을 조회한 단일 측정에서 업체 상세 60건은 10.0ms, 기관 상세 600건은 19.9ms였다. 고유 이름 표를 추가하기 전후 업체명 한 곳 검색은 2,195.2 → 39.3ms, 사업자번호 한 곳은 2,367.8 → 40.9ms, 기관명 1,111곳은 2,244.9 → 35.2ms였다. 원본 생성과 색인 시간은 61.2 → 71.6초였다. 실제 이름 분포와 대규모 공동계약, 넓은 업체 검색어에 따라 달라질 수 있다.

## 실행과 재개

- 09시 회차 종료 직후 어제까지 7일을 두 API에서 다시 읽는다. 01시 30분에 최근 60개월(5년)의 공백을 낙찰부터 거슬러 올라간다. 계약은 기본 20개 기간까지다. 팀장이 2022년 1월의 한 주에서 계약 총건수 9,095건을 확인했다.
- 계약현황은 요청한 쪽당 999건을 반환했다. 요청 사이 1.5초, 실행당 두 API 합계 700회가 상한이다. 표본 주간은 낙찰 1회와 계약 25회가 필요하다. 매주 같은 쪽 수라면 낙찰 261개 기간과 계약 20개 기간에 761회가 필요해 700회에서 멈추고 다음 실행에 이어 간다.
- 최근 기간에는 조회 중에도 `totalCount`가 증가할 수 있다. 빈 쪽이 오거나 쪽 수 × 999가 최신 총건수에 도달할 때까지 읽는다. 총건수 감소, 쪽 번호 불일치, 동일 쪽 반복, 00 이외의 응답 코드는 실행을 중단한다.
- `rows_saved`는 같은 기간의 한 번의 조회에서 원천 번호와 버전이 같은 행을 한 번만 센다. 기저장 행과 정정도 포함하며 `new_rows`는 최초 입력만 센다. 계약번호 누락 등으로 저장할 수 없는 항목은 `skipped_rows`로 세고 한 쪽의 1%를 초과하면 해당 쪽을 되돌리고 중단한다. 마지막에 고유 저장 수와 건너뛴 수의 합이 최신 총건수보다 작으면 `partial`(`drift`)로 기록한다. 다음 보충에서 미완료 기간을 첫 쪽부터 먼저 읽는다.
- 시험 명령 `python -m award_store --api award --start 20261216 --end 20261222`는 실서비스를 호출한다. 운영 수집과 같은 잠금을 잡고 자료와 조회 기록은 임시 DB에만 저장한다.
