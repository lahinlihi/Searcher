# 입찰 공고 대시보드

나라장터(G2B), IRIS, LH, 중소벤처24 등 주요 공공기관 입찰 공고를 자동 수집·분석하는 대시보드.

---

## 주요 기능

[통합 개선 계획과 검증 기준](docs/high-search-roadmap.md) · 관심 분야는 수집 후 검토 단계에서 사용한다. 나라장터 자동 수집은 용역과 용역 사전규격이다.

| 기능 | 화면 | 설명 |
|------|------|------|
| 수집 품질 | `/quality` | 관리자가 7일·30일간 기관별 목록·원문·첨부·기한 확인 건수와 비율을 보고 문제 공고와 재대조 예약을 확인한다. 자동 재검사에서 실제로 일치한 공고와 마감 보완을 수동 검토와 구분한다. [기관별 점검과 운영 반영 결과](docs/quality-review-20261214.md) |
| 공고 정보 충돌 | `/conflicts` | 관리자가 본문과 첨부의 공고번호·금액·마감 차이를 비교하고 검토 상태와 메모를 남긴다. |
| 수집 점검 | `/logs` | 최근 30일 수집 상태와 연속 오류를 조회한다. 새 기록의 ‘쪽별 공고 비교’에서 처음 나온 번호·반복·기간 제외·미판독을 구분한다. [114개 경로 1차 검증](docs/notice-paging-20261214.md) · [58개 경로의 쪽별 재검사와 원문 대조](docs/notice-paging-followup-20261214.md) |
| 공공 게시판 확대 | `/settings`, `/logs`, `/search` | [8개 분야 수집 계획](docs/superpowers/plans/2026-12-14-source-expansion.md) · [114개 경로와 원문 표본](docs/source-expansion-20261214.md) · [공식 API 검토](docs/public-notice-apis-20261214.md). 날짜 미상은 원문 확인, 개별 주소가 없는 경우는 기관 목록으로 구분한다. |
| 공기업과 교차 게시 | `/search`, `/tender/<id>` | 알리오 공개 입찰 목록을 수집한다. 알리오 원문에서 확인한 입찰번호와 차수로 나라장터의 취소·대체를 확인하고 같은 입찰은 나라장터로 대표한다. 날짜만 확인된 공고는 원문 확인을 안내한다. 취소와 변경 이전 이력을 구분한다. |
| 마감일 확인 필요 | `/search` | 최근 30일 게시된 마감 미확인 공고를 함께 보거나 미확인만 따로 찾는다. 접수 기한이 명시된 하루 접수와 공고문으로 대조한 마감 시각을 표시한다. 일대일로 확인된 출처는 상세에서 함께 확인한다. |
| 공고 유형 | `/search`, `/tender/<id>` | 제목과 상태에서 입찰·용역, 위탁, 지원사업, 모집·공모, 채용, 행정처분·통지, 결과, 기타를 추정한다. 검색과 내보내기에 적용한다. |
| 공고문 근거 | `/tender/<id>` | 원문과 대표 첨부에서 접수 마감과 금액, 참가 자격을 확인한 항목만 발췌해 표시한다. 조달 추정가격은 따로 유지한다. 스캔본 일정은 본문과 대조한다. [기존 9건과 첨부 재검토 결과](docs/notice-repair-20261214.md) |
| 공고 원문 점검 | `/logs` | 수집 서버가 2분마다 기존·신규 대기분을 나눠 최대 4개 기관의 원문과 첨부를 확인한다. 최근 한 시간의 유입·첫 점검·원문 일치·마감 보완을 따로 표시한다. 기존 글에 확인된 후속 공지가 있으면 상세 화면에서 별도 링크로 안내한다. [처리 속도와 남은 오류](docs/notice-queue-20261214.md) · [보완 근거 예시](docs/notice-verification-20261214.md) · [LH·K-Startup 공식 자료 신청과 대조](docs/official-access.md) |
| 사업동향 · 첫 화면 | `/` · `/trends` | 분야별 비중 그래프와 직전 대비 변화. 공고명 분석은 해당 탭에서 요청한다. 어제까지 7·30일 또는 직접 지정한 1~90일을 직전 같은 기간과 비교한다. 전체·나라장터·그 외 기관별로 분야, 공고명 트렌드, 내 관심공고를 살핀다. 분류 근거와 실제 공고도 확인한다. |
| 동향에서 숨기기 | `/trends` | 계정별로 분야 전체 또는 제목에 특정 표현이 있는 공고만 가린다. 내 검색 제외어에서 골라 복사할 수 있다. 숨김 적용 전 전체 보기도 가능하다. |
| 추천공고 | `/recommendations` | 사전규격·신규공고(나라장터·기타 채널)를 관심 키워드로 거르고 적합도순으로 탭마다 15건. 열어 본 공고는 "읽은 공고"로 빠진다. ×에서 선택한 사업영역 불일치 사례와 관심공고를 비교해 자동 제외한 공고의 근거를 보고 개별 복원할 수 있다 |
| 적합도 (100점) | 모든 목록·상세 | "일이 우리와 맞는가"만 말한다. (키워드 + 사업유형)을 100점으로 환산 → 담은 공고가 5건 이상이면 "담은 공고와 닮은 정도"와 평균. 발주처는 들어가지 않는다. 어느 화면에서나 같은 공고는 같은 점수. 색은 30점 빨강 → 60점 노랑 → 90점 녹색 고정 |
| 발주처 표시 | `/filters` | 발주처마다 중점 또는 후순위를 고른다(점수와 별도, 이름은 두 글자 이상). 중점은 공고에 "중점 발주처"가 표시되고 같은 점수면 위로, 후순위는 "후순위 발주처"로 표시해 목록 맨 아래로 보낸다(숨기지 않는다) |
| 중점 발주처 | `/` 의 탭 | 중점으로 등록한 발주처의 아직 안 본 공고를 관심 키워드와 상관없이 모아 적합도 높은 순으로 15건. 점수가 낮아도 빠지지 않는다 |
| 키워드엔 없지만 비슷한 공고 | `/` 의 탭 | 관심 키워드에는 안 걸렸지만 고른 공고(사례)와 비슷한 공고. [좋음]은 사례로 추가, [아님]은 관심없음 |
| 이유 칩 | 목록의 X, 상세 화면 | 관심없음은 이유(규모·지역·업종·실적 제한, 사업영역 상이 등)를 하나 골라야 저장된다. 상세 화면에서는 제외하지 않고 검토 결과만 남길 수 있다. 계정별 |
| 자격 확인 규칙 | `/filters` | 같은 이유를 준 공고가 3건 이상 모이면 제목의 공통 낱말을 규칙 후보로 올린다. 확인하면 그 낱말이 든 공고에 "자격 확인 필요" 표시가 붙는다(점수·순서는 그대로). 예전 메모에 이유를 붙이는 목록도 여기 있다 |
| 놓친 공고 신고 | `/cases` | 공고번호·주소·제목을 넣으면 그 공고가 수집 시점의 대시보드 어디에서 빠졌는지(수집 안 됨 / 묶임 / 걸러짐 / 순위 낮음) 답하고, 정답 목록에 넣을 수 있다 |
| 채점 | `/cases` | 정답 목록(북마크 + 신고 공고)이 사례를 섞기 전 점수와 사례 점수에서 각각 몇 등인지 잰다 |
| 상세검색·관심공고·검토공고 | `/search`, `/bookmarks`, `/review-tenders` | 상세검색은 화면 전체를 스크롤하며 쪽 이동 시 결과 시작으로 돌아간다. |

설계와 근거: `docs/product-contract.md` (1부 사례 점수, 3부 적합도 재정리). 구현 계획: `docs/superpowers/plans/`

---

## 팀원 배포 가이드

### 사전 준비 (한 번만)

| 항목 | 설치 방법 | 비고 |
|------|-----------|------|
| **Docker Desktop** | [docker.com/products/docker-desktop](https://www.docker.com/products/docker-desktop) | 설치 후 실행 필수 |
| **Git** | [git-scm.com](https://git-scm.com) | 이미 있으면 생략 |
| **settings.json** | 관리자에게 직접 요청 | API 키 포함 파일 |

> **Gemini API 키**는 개인 발급을 권장합니다 → [aistudio.google.com](https://aistudio.google.com) (무료, 5분 소요)

---

### 설치 (3단계)

**1. 저장소 클론**
```
git clone https://github.com/lahinlihi/Searcher.git
cd Searcher
```

**2. 관리자에게 받은 settings.json 을 data 폴더에 복사**
```
data\settings.json   ← 여기에 붙여넣기
```

**3. setup.bat 더블클릭**

설치가 완료되면 브라우저에서 자동으로 열립니다 → `http://localhost:5002`

---

### 이후 업데이트

새 기능이 추가되거나 크롤러가 수정되면:

```
docker_update.bat 더블클릭
```

자동으로 최신 코드를 받아 재시작합니다.

---

### 개인 설정

`data\settings.json` 에서 본인만의 설정을 변경할 수 있습니다:

| 항목 | 위치 | 설명 |
|------|------|------|
| 관심 키워드 | `user_preferences.interest_keywords` | 대시보드 하이라이트 |
| 제외 키워드 | `user_preferences.exclude_keywords` | 필터링 |
| 크롤링 시간 | `crawl.times` | 기본 `["09:00","17:00"]` |
| 크롤링 사이트 | `crawl.sites.*.enabled` | 사이트별 온/오프 |
| Gemini API 키 | `gemini_api_key` | AI 공고 분석 기능 |

---

### 폴더 구조

공고 원문 점검은 기존 Python 문서 판독기를 사용한다. 개별 문서 분석용 선택 도구는 Node.js 설치 후 프로젝트 루트에서 `npm install`로 `package.json`에 지정된 `kordoc`과 `pdfjs-dist`를 준비한다. 이 Flask 프로젝트의 프런트엔드는 정적 파일로 제공된다.
글자가 추출되지 않는 PDF는 Windows 한국어 문자 인식 기능이 있는 경우에만 첫 세 쪽을 대조한다. 공고번호와 접수 마감이 별도 본문과 일치할 때만 본문을 근거로 쓴다. 인식된 글만 보고 기한·금액·자격을 채우지 않는다.

```
Searcher/
├── node_modules/           ← 선택 설치하는 개별 문서 분석 도구 (Git 제외)
├── data/                   ← Git 제외 (개인 데이터)
│   ├── settings.json       ← API 키 + 개인 설정 (관리자에게 받기)
│   ├── tenders.db          ← 크롤링 데이터 (자동 생성)
│   └── vectors.db          ← 공고 제목 벡터 (사례 점수용, 크롤 뒤 자동 저장)
├── crawlers/               ← 크롤러 코드 (Git 공유)
│   ├── official_notices.py ← 승인된 LH·K-Startup 공고와 기존 기록 비교
│   ├── legacy_boards.py   ← 대구TP·과기정통부·산업인력공단 목록과 상세 주소
│   ├── legacy_dates.py    ← 서울 계약마당 개찰일과 콘텐츠진흥원 접수기간 구분
│   ├── fanfandaero.py     ← 판판대로 사업별 공개일, 신청상태와 현행 상세 주소
│   ├── notice_feed.py      ← 수집 쪽별 공고번호·반복·오류 집계. 접수 기한이 남은 공고는 게시일이 지나도 포함
│   ├── province_sources.py ← 광역시·도 자체 고시와 공고
│   ├── grant_sources.py    ← 창업·연구·지원사업 및 지역 산업진흥기관
│   ├── enterprise_sources.py ← 공기업 전자조달과 클린아이 지방공공기관
│   ├── community_sources.py ← 교육·문화·관광·일자리와 지역 자체 게시판
│   ├── town_sources.py     ← 시·군·구 새올과 자체 고시공고
│   ├── regional_boards.py  ← 경북·경남·경남테크노파크·광진구 게시판
│   ├── public_enterprise.py ← 알리오 공개 입찰 목록
│   └── g2b_pages.py        ← 나라장터 입찰·사전규격 공통 페이지 검사
├── notice_kinds.py         ← 제목·상태별 공고 유형 추정
├── notice_origin.py        ← 확인된 공개 주소와 첨부 링크, 제목 대조
├── notice_relocations.py   ← 경북도 이전 번호·새 번호·제목·게시일·부서가 모두 검증된 경우에만 원문 주소 복원
├── notice_health.py        ← 30일 수집 기록에서 경로별 최신 결과·읽은 쪽·연속 오류 집계
├── notice_alio.py          ← 알리오 개별 입찰과 저장된 나라장터 자료의 번호·차수·기한 대조
├── notice_agencies.py      ← 수자원공사 제출 단계, 클린아이 공고문, 산업인력공단 원문과 첨부 확인
├── notice_incubator.py     ← 입주기업 모집 공고의 센터·모집 규모·접수 일정·표지 대조
├── notice_grants.py        ← 지원사업 발급처·상세 번호·첨부 표지·차수·수정 일정 대조
├── notice_documents.py     ← 제한된 환경에서 공고문 내용과 기한·금액·자격 추출
├── notice_scan.ps1         ← Windows 한국어 문자 인식이 있을 때만 이미지 PDF의 앞 세 쪽을 로컬에서 교차 확인
├── notice_audit.py         ← 기관별 대상 선정, 보완 근거 저장과 재수집 보호
├── notice_queue.py         ← 기존·신규 대기 이력, 기관별 분배와 동시 점검 제한, 판독 변경 기관 1회 재검토와 유휴 기관 최대 4곳 분산
├── notice_quality.py       ← 기관별 수집 품질, 첨부 판독 근거와 충돌 검토 이력
├── trends.py               ← 공고일·출처·차수를 반영한 사업 동향과 관심공고 비교
├── trend_fields.py         ← 공공조달·기관 자체 분류와 제목 추정의 구분
├── trend_terms.py          ← 제목에서 자주 나온 표현, 급상승과 새로 관측된 표현 분석
├── trend_visibility.py     ← 동향에서만 쓰는 개인별 숨김 조건, 기존 제외어 가져오기
├── tools/alio_compare.py   ← 알리오 공개 목록과 저장 자료의 읽기 전용 대조
├── tools/check_notice_pages.py ← 공공 게시판 82개 경로 점검. 기본은 기록만 확인. --recheck bizinfo kstartup 으로 지정한 공개 게시판의 실제 두 쪽 비교
├── routes/                 ← API·페이지 (cases.py = 놓친 공고·사례·채점, reasons.py = 이유 칩·자격 확인 규칙)
├── templates/              ← 화면 템플릿 (Git 공유)
│   └── quality.html        ← 수집 품질과 공고 정보 충돌 관리
├── static/js/quality.js    ← 기관·기간 필터, 개별 공고 조회와 검토 메모
├── static/css/quality.css  ← 수집 품질·충돌 화면의 모바일·데스크톱 배치
├── scoring.py              ← 키워드·사업유형 원점수 (규칙), 관심 설정 읽기
├── relevance.py            ← 적합도(100점 눈금): 원점수 환산 + 사례 50% 혼합. 발주처 표시와 목록 순서(rank_key). 모든 화면이 Scorer 를 지난다
├── tools/agency_mark_migrate.py ← 예전 발주처 가중치(0~10)를 중점/후순위 표시로 옮기는 도구 (기본은 표만 출력)
├── reasons.py              ← 이유 칩·자격 확인 규칙 (저장, 규칙 후보, 표시). 계정별. 적합도와 순서는 건드리지 않는다
├── tools/reason_rule_eval.py ← 규칙 후보의 정밀도를 시간 순으로 나눠 재는 도구 (읽기 전용)
├── case_store.py           ← 사례·신고·채점 이력 저장
├── recommendation_feedback.py ← 본인 제외 사유·제목 유사도 및 추천 대상 복원
├── case_scoring.py         ← 사례 점수 (비슷한 사례 3건 평균 유사도)
├── case_eval.py            ← 채점
├── missed_diagnosis.py     ← 놓친 공고 진단
├── tender_vectors.py       ← 제목 벡터 저장소 (일괄 채우기: python -u tender_vectors.py --backfill)
├── templates/trends.html · dashboard.html · search.html  ← 사업동향 · 추천공고 · 상세검색 (routes/pages.py)
├── tests/                  ← pytest (python -m pytest tests)
├── setup.bat               ← 최초 설치
├── docker_update.bat       ← 업데이트
└── docker-compose.yml
```

---

### 문제 해결

| 증상 | 해결 |
|------|------|
| `http://localhost:5002` 접속 안 됨 | Docker Desktop 실행 여부 확인, `docker compose ps` |
| 크롤링이 안 됨 | `data\settings.json` 의 API 키 확인 |
| 업데이트 후 화면이 이상함 | 브라우저 강력 새로고침 (Ctrl+Shift+R) |
| Docker 빌드 실패 | `docker compose logs` 로 오류 확인 |
