# 하이서치 코드 구조 개편 및 멀티테넌트 이전 제안서

**검토 기준** · Git `fb62a73` · 2026-12-22 · 읽기 전용 정적 분석

## 핵심 결론

**현재의 Flask 단일 애플리케이션과 SQLite를 유지하면서, 업무별 패키지 4개와 공통 접근권한 모듈을 도입하는 방안을 권고한다.**

파일 정리보다 중요한 작업은 공공데이터와 고객 소유 데이터를 명확히 구분하는 것이다. 현재 구조에는 두 번째 회사를 등록하는 순간 다른 회사의 정보가 노출될 수 있는 조회 경로가 존재한다.

| 결정 항목 | 권고안 |
|---|---|
| 서비스 운영 | 하나의 사이트, 하나의 애플리케이션 |
| 공고 수집 | 전 회사 공통으로 한 번만 수행 |
| 데이터베이스 | 기존 SQLite 유지, 회사 소속 및 접근권한 추가 |
| 사용자 소속 | 1차 버전은 계정 하나당 회사 하나 |
| 코드 구조 | 업무별 패키지 4개, 기존 진입점 유지 |
| 이전 방식 | 구조 변경과 동작 변경을 별도 배포 단위로 분리 |
| 최우선 출시 조건 | 회사 간 데이터 접근 차단 및 자동 발송 격리 검증 |

---

# 1. 현재 구조 진단

## 1.1 제시된 수치 검증

Git에서 추적하는 Python 파일 206개를 AST로 분석했다. 프로젝트 모듈을 실제로 import하지 않고 소스코드만 읽었다.

| 항목 | 확인 결과 |
|---|---:|
| 루트 Python 모듈 | 56개 |
| `routes/` | 15개 |
| `crawlers/` | 23개 |
| `tools/` | 5개 |
| 테스트 제외 Python | 99개, 빈 줄 제외 27,041줄 |
| `tests/` | 107개, 빈 줄 제외 13,480줄 |
| `notice_*` | 14개 |
| `trend_*` | 4개, `trends.py` 포함 5개 |
| `digest_*` / `case_*` | 5개 / 3개 |
| `document_analyzer.py` | 1,557줄, 빈 줄 제외 1,359줄 |
| `scheduler.py` | 1,426줄, 빈 줄 제외 1,273줄 |
| 함수 내부 프로젝트 import | 182문 |
| 최상위 import 순환 | 0개 |
| 함수 내부까지 포함한 직접 순환 | **7쌍, 5개 순환 그룹** |

실제 디렉터리에는 Git 미추적 루트 Python 파일 5개가 더 있다. 위 수치는 저장소에 포함된 코드 기준이다.

1,961개 테스트 통과는 제공받은 기준선이다. 이번 검토에서는 테스트를 실행하지 않았다.

## 1.2 실제 의존 계층

현재 코드에도 상당히 명확한 업무 구분이 존재한다.

```text
app.py
 ├─ routes/ ───────────── HTTP 요청, 권한, 조회, 응답
 ├─ scheduler.py ──────── 예약 실행, 수집, 저장, 후처리
 └─ usage_monitor.py ──── 사용 통계 및 관리자 화면

업무 기능
 ├─ 공고 수집·검증     crawlers/, notice_*, deduplication
 ├─ 추천·개인화       scoring, relevance, reasons, case_*
 ├─ 사업동향          trends, trend_*
 ├─ 뉴스레터          newsletter, insight, topic_focus, hr_news
 └─ 개인 메일         digest_*

저장·환경
 ├─ database.py        SQLAlchemy 모델과 초기화
 ├─ SQLite 직접 접근   개인 메일, 뉴스, 공고 검증, 통계
 └─ settings_manager   설치 단위 설정
```

문제는 업무 기능이 HTTP 라우트에 역으로 의존하거나, 저장 계층이 다시 업무 로직을 불러오는 부분이다.

또한 `scheduler.py`는 최상위에서 프로젝트 모듈 20개를 참조하며, 함수 내부까지 포함하면 서로 다른 모듈 **30개**에 의존한다.

## 1.3 지연 import 중 실제 순환 의존

182문 중 **28문이 실제 순환 의존 관계에 포함**된다. 나머지 154문은 현재 정적 의존 그래프에서 순환을 만들지 않는다.

| 순환 모듈 | 근거 | 권고 해결책 |
|---|---|---|
| `database` ↔ `deduplication` | `database.py:54`, `deduplication.py:60,170,197,292,331,621` | `date_only_deadline()`을 DB 독립 공고 규칙으로 이동 |
| `database` ↔ `notice_kinds` | `database.py:87`, `notice_kinds.py:59` | 순수 분류 함수와 SQL 필터 적용 함수 분리 |
| `reasons` ↔ `routes.tenders` | `reasons.py:163`, `routes/tenders.py:353,404,460,733,834,874` | 대시보드 후보 조회를 추천 패키지로 이동 |
| `notice_agencies` ↔ `notice_origin` | `notice_agencies.py:14`, `notice_origin.py:167` | `cleaneye_file()`과 관련 정규식을 원문 처리 모듈로 이동 |
| `notice_audit` ↔ `notice_intake` | `notice_audit.py:419`, `notice_intake.py:42,60` | 원문 읽기는 `origin`, 접근 제한 판단은 `queue`에서 직접 제공 |
| `notice_audit` ↔ `notice_quality` | `notice_audit.py:12`, `notice_quality.py:173,207,286,406` | `_identity`, `_issue_category`, `waiting` 등 공통 판정 함수 분리 |
| `insight` ↔ `topic_focus` | `insight.py:583,893`, `topic_focus.py:117,382` | 생성·저장 조합을 편집 실행 함수로 분리하고 AI 호출 함수를 전달 |

특히 `database` 그룹과 `notice_audit` 그룹은 각각 모듈 3개가 연결된 순환 구조다. 한쪽 import만 정리하면 다른 순환이 남는다.

### 순환과 관계없는 지연 import

| 파일 | 함수 내부 import | 실제 순환에 포함 |
|---|---:|---:|
| `routes/newsletter.py` | 33 | 0 |
| `routes/tenders.py` | 22 | 6 |
| `scheduler.py` | 16 | 0 |
| `reasons.py` | 13 | 1 |
| `relevance.py` | 11 | 0 |

`routes/newsletter.py`의 33문은 실제로 6개 업무 모듈을 반복해서 가져온다. `relevance.py`도 4개 모듈을 11번 참조한다. 상당수는 함수별로 import하는 작성 습관으로 보인다.

다만 다음은 지연 로딩을 유지할 이유가 있다.

- `scoring.py:17–41`의 임베딩 모델 초기화와 동시 실행 잠금
- `hr_news.py:53–57`, `settings_manager.py:249–250`의 import 시 환경설정 로딩
- `reasons.py`의 순수 규칙 분석을 사용하는 `tools/reason_rule_eval.py:25`
- `notice_documents.py:1158–1160`의 격리 프로세스용 문서 분석기 로딩

**지연 import 개수를 줄이는 것을 개편의 성공 지표로 삼지 않는다.** 업무 간 역방향 의존을 제거하는 것이 목표다.

## 1.4 우선 해결할 결합 문제 5개

### ① 메모와 저장 필터에 사용자 경계가 일관되지 않다 — 최우선

- `routes/bookmarks.py:73,83–113`에서 전체 사용자의 메모를 집계하고 최신 메모를 반환한다.
- `routes/bookmarks.py:206`에서 본인을 제외한 모든 사용자의 메모를 조회한다.
- `routes/tenders.py:714–717,752–754`에서 공고번호만으로 메모 건수와 내용을 조회한다.
- `routes/tenders.py:779–799`에서 전역 admin이 타인의 메모를 수정·삭제할 수 있다.
- `routes/tenders.py:543,629`에서 요청받은 `filter_id`로 소유자 확인 없이 저장 필터를 적용한다.

현재 메모 공유는 코드 주석상 의도된 기능이다. 회사가 추가되면 이 기존 정책이 회사 간 정보 노출로 이어진다.

### ② 플랫폼 운영 권한과 고객사 관리 권한이 섞여 있다

`database.py:425`의 `User.role`과 `decorators.py:36–63`의 권한 검사만으로 전체 서비스를 관리한다.

- `routes/admin.py:19–22,61,94,159` — 전체 회원 조회·삭제·역할 변경·승인
- `routes/settings.py:23–31` — 설치 전체 설정 조회
- `routes/settings.py:373–444` — 다른 사용자의 키워드 복원·복사
- `data_manager.py:74–90` — 전체 공고·북마크·필터 삭제

기존 admin을 회사 관리자에게 그대로 부여하는 방식은 사용할 수 없다.

### ③ 추천의 핵심 규칙이 HTTP 라우트에 있다

`routes/tenders.py:182–315`가 관심 조건, 추천 구역, 후보 조회, 중복 처리의 기준을 소유한다.

이를 `case_eval.py:21`, `missed_diagnosis.py:11–12`, `reasons.py:163`, `routes/cases.py:13`이 직접 가져온다.

향후 회사별 추천 정책을 추가할 때 화면 코드 변경이 사례 평가와 누락 진단까지 영향을 미치는 구조다. **첫 번째 업무 로직 추출 대상으로 권고한다.**

### ④ 고객 데이터가 ORM 밖에도 있고, 전역 기본값이 개인화에 개입한다

- `scoring.py:409–439` — 개인 설정이 없으면 전역 설정 파일의 선호도를 사용한다.
- `tender_brief.py:284–305` — 공용 뉴스레터가 `user_id=1`의 핵심 키워드와 가중치를 상속한다.
- `digest_store.py:20–30,46–120` — 직접 SQLite 연결과 별도 테이블·트리거를 사용한다.
- `digest_delivery.py:22–30,220–225` — 전체 구독자를 조회해 발송 대상을 구성한다.
- `usage_monitor.py:163–176,203–205` — 전체 회원 활동과 메모·북마크 수를 집계한다.

SQLAlchemy에 회사 필터만 추가하면 개인 메일과 통계 경로가 빠진다.

### ⑤ 스케줄러가 실행 제어·수집처 등록·저장·배포를 함께 담당한다

- `scheduler.py:39–77` — 수집처 목록 정의와 병합
- `scheduler.py:395–396,1286–1351` — 크롤러 인스턴스 생성 및 캐싱
- `scheduler.py:988–1168` — 수집·중복 제거·저장·메일 회차 기록
- `scheduler.py:902–906` — 예약 수집 전후 Git 동기화
- `git_sync.py:55–73` — `git add -A`, 자동 커밋 및 push

특히 대규모 파일 이동 도중 예약 수집이 실행되면 미완성 작업까지 자동 커밋될 수 있다.

---

# 2. 목표 구조

## 2.1 권고 패키지 구성

기존 `routes/`, `crawlers/`, `tools/`, `tests/`를 유지하고 업무 패키지 4개를 추가한다.

아래는 최종 배치다. 이동 단계에서는 기존 파일명을 최대한 유지하고, 불필요한 접두어 제거는 별도로 진행한다.

```text
Searcher/
├── app.py                    # 기존 서버 진입점 및 구성
├── config.py                 # 설치 환경, 공통 경로
├── database.py               # ORM 모델, DB 초기화
├── settings_manager.py       # 플랫폼 공용 설정
├── access.py                 # 신규. 회사 범위와 권한 정책
├── decorators.py             # Flask 요청용 권한 검사
├── notice_rules.py           # 신규. DB 독립 공고 분류·정규화
├── scheduler.py              # 예약, 실행 제어, 잠금
├── usage_monitor.py          # 회원 활동 수집·조회
├── document_analyzer.py      # 현 위치 유지
├── git_sync.py               # 현 위치 유지
├── remote_sync.py
├── data_manager.py
├── llm_local.py
├── email_notifier.py
├── excel_exporter.py
├── fetch_bid_rank.py
│
├── routes/                   # 기존 URL과 Blueprint 이름 유지
├── crawlers/
│   ├── catalog.py            # 신규. 수집처 목록과 지원 유형
│   └── ...                   # 기존 크롤러 유지
│
├── notices/                  # 공공 공고 처리
│   ├── audit.py, intake.py, queue.py, quality.py
│   ├── checks.py             # 공통 검증 판정
│   ├── origin.py, agencies.py, documents.py
│   ├── alio.py, grants.py, incubator.py
│   ├── health.py, kinds.py, relocations.py, titles.py
│   ├── deduplication.py
│   └── g2b_history.py
│
├── recommendations/          # 추천과 개인화
│   ├── dashboard.py          # routes/tenders에서 추출
│   ├── scoring.py, relevance.py, reasons.py
│   ├── feedback.py, tender_vectors.py
│   ├── case_store.py, case_scoring.py, case_eval.py
│   └── missed_diagnosis.py
│
├── market/                   # 사업동향
│   ├── trends.py, coverage.py, fields.py
│   └── terms.py, visibility.py
│
├── mailing/                  # 뉴스레터 및 개인 메일
│   ├── newsletter.py, hr_news.py, insight.py
│   ├── topic_focus.py, tender_brief.py, verify.py
│   ├── digest_store.py, digest_selection.py
│   └── digest_delivery.py, digest_jobs.py, digest_freshness.py
│
├── tools/                    # 운영·이관·진단 명령
├── tests/
├── templates/
└── static/
```

공용 뉴스레터와 개인 메일은 같은 패키지에 두되 구독자, 동의, 발송 이력은 계속 분리한다. 현재 `docs/product-contract.md:27–36`에도 두 기능의 구분이 명시돼 있다.

`document_analyzer.py`는 크지만 독립성이 높아 이번 이동 대상에서 제외한다.

## 2.2 허용할 의존 방향

화살표는 왼쪽이 오른쪽을 import할 수 있다는 의미다.

```text
app.py
  ↓
routes / scheduler / usage_monitor / tools
  ↓
mailing ────────→ recommendations
  │                     │
  └────────→ notices ←──┘
                ↑
              market
                │
업무 패키지 ────┴──→ access → database → notice_rules
notices ───────────→ crawlers → notice_rules

공통 기반       config / settings_manager / llm_local
```

적용할 규칙은 다섯 가지면 충분하다.

1. 업무 패키지는 `routes`, `app`, `scheduler`를 import하지 않는다.
2. `database.py`는 DB 독립 규칙만 참조한다.
3. `crawlers`는 회원·회사·추천·메일을 모른다.
4. HTTP 요청과 예약 작업 모두 같은 권한 정책과 업무 함수를 사용한다.
5. 신규 패키지의 `__init__.py`는 비워 둔다. 패키지 로딩 시 전체 기능이 초기화되는 것을 방지한다.

`crawlers/official_notices.py:11`이 사용하는 `normalize_title()`은 `notice_rules.py`로 내려 보내면 크롤러와 공고 패키지 사이의 역방향 의존도 해소된다.

## 2.3 멀티테넌트 데이터 모델

**첫 버전에는 사용자 한 명이 하나의 회사에 소속되는 모델을 권고한다.** 현재 로그인·이메일·소셜 계정의 전역 유일성과 기존 개인 데이터 키를 활용할 수 있다.

```text
플랫폼 운영자  ── 회사·계약·요금제·좌석 관리
                         │
                      Company
                    ┌────┴────┐
                 회사 관리자   일반 회원
                    │          │
                    └─ User ───┘
                         │
                   개인 소유 데이터

Tender ───────────── 모든 회사가 공유
```

| 대상 | 변경안 |
|---|---|
| `Company` | `id`, `name`, `slug`, `status`, `seat_limit`, `plan_code` |
| `User` | `company_id` FK, 회사 내 역할, 별도 플랫폼 운영 권한 |
| 계약·결제 | `company_id` 기준으로 향후 별도 테이블 연결 |
| 브랜딩 | 향후 Company에 로고·색상·도메인 설정 연결 |
| 공공 공고 | 기존 `Tender.id`, `tender_number` 및 중복 판정 유지 |

기존 `User.id`는 전체 서비스에서 유일한 식별자로 유지한다. 개인 데이터에 이미 존재하는 `user_id`를 통해 회사 소속을 확정한다.

현재 `database.py`에는 `user_id`를 가진 ORM 모델이 **17개** 있다. 첫 단계에서 이들 모두에 `company_id`를 중복 저장하고 복합키를 다시 만드는 비용은 크다.

대신 다음 제약을 둔다.

- 회사에 소속된 계정의 `company_id`를 일반 수정 API에서 변경할 수 없게 한다.
- 회사 이동은 신규 계정 생성 또는 별도의 검증된 이관 절차로 처리한다.
- 사용자 삭제 후 기존 ID와 잔여 데이터가 다른 계정에 연결되지 않도록 참조 무결성을 검증한다.
- `Filter.user_id`, `Bookmark.user_id`의 기존 NULL 허용 데이터는 별도로 분류한다. `database.py:132–135,399–402`

**동일 로그인으로 여러 회사에 참여해야 한다면** 초기에 `CompanyMembership` 모델을 도입해야 한다. 이 경우 개인 데이터의 소유 기준도 회원 소속 단위로 바뀌므로 구현 전 승인받을 핵심 결정이다.

## 2.4 데이터 소유권

| 범위 | 데이터 |
|---|---|
| 플랫폼 공통 | 공고, 원문, 첨부 분석, 중복 관계, 수집 이력, 공고 제목 벡터 |
| 플랫폼 운영 전용 | API 키, SMTP, 크롤러 설정, 전체 통계, 공용 뉴스레터 편집 |
| 회사 소유 | 계약, 좌석, 소속 회원, 회사 상태, 향후 브랜딩 |
| 회사 안의 개인 소유 | 선호도·이력, 필터, 북마크, 메모, 읽음, 제외, 사유, 사례, 발주처 설정, 동향 숨김, 개인 메일 |
| 개인 메일의 공통 기반 | 정기 수집 완료 회차, 공개 기사 원본 |
| 개인 메일의 개인 데이터 | 구독·인증·동의·발송·열람·수신거부 기록 |

메모는 요청에 맞춰 **본인 전용을 기본 정책**으로 제안한다. 현재의 타인 메모 알림과 공동 검토 기능은 동작이 달라지므로 소유자 승인이 필요하다. 회사 내부 공유가 필요하면 명시적인 공유 범위를 추가한다.

## 2.5 권한 검사를 한곳에 모으는 방법

신규 `access.py`가 회사 범위와 권한 판정의 유일한 기준을 소유한다.

| 공통 함수 예시 | 책임 |
|---|---|
| `resolve_scope(user)` | 현재 DB에서 계정 상태, 회사 상태, 역할 확인 |
| `require(scope, action)` | 작업별 권한 검사 |
| `owned_query(model, scope)` | 본인 소유 데이터 조회, 수정, 삭제 범위 제한 |
| `company_users(scope)` | 소속 회사 회원으로 관리 대상 제한 |
| `require_target(scope, user_id)` | 다른 사용자를 대상으로 하는 요청의 회사·권한 검사 |
| `activate_member(...)` | 좌석 확인과 회원 활성화를 하나의 트랜잭션에서 처리 |

- `app.py`의 요청 전처리에서 `g.scope`를 구성한다. 브라우저가 전달한 회사 ID와 세션에 저장된 과거 역할을 권한 근거로 사용하지 않는다.
- `decorators.py`는 공통 정책을 호출하고 HTTP 오류로 변환한다.
- 업무 함수는 `scope`를 명시적으로 받는다. 예약 작업에서도 같은 정책을 사용할 수 있어야 한다.
- SQLite 직접 접근은 각 저장 모듈에 한정하고 검증된 소속 범위를 필수 인자로 받는다.
- 범위가 없으면 개인 데이터 접근을 거절한다. 플랫폼 전체 작업은 별도의 명시적 권한이 있어야 한다.
- 개인 모델의 무제한 `query.get()`, 직접 SQL, 소유자 조건 없는 일괄 변경이 재도입되지 않도록 정적 검사와 격리 시험을 추가한다.

플랫폼 운영 권한과 회사 관리자 권한을 독립시킨다. 회사 관리자는 소속 회원과 좌석을 관리하며 다른 회원의 개인 메모·관심사 열람 권한은 기본적으로 갖지 않는다.

회사별 내보내기는 `Company → User → 개인 데이터` 순서의 명시적인 조회 목록으로 구성한다. 공고는 참조 번호로 연결하고 비밀번호·인증정보·발송 토큰·플랫폼 설정은 제외한다.

---

# 3. 이전 순서

## 공통 배포 원칙

각 단계는 별도 커밋과 별도 배포가 가능해야 한다. 파일 이동과 기능 변경을 같은 커밋에 섞지 않는다.

모든 단계에서 관련 시험 후 `python -m pytest tests -q`로 전체 회귀 시험을 수행한다. 기존 1,961개는 실행 환경에서 다시 확인할 기준선이다.

### 0단계 — 이전 안전장치 마련 · 위험 낮음

**대상** `tests/`, `README.md`, `docs/product-contract.md`, Git 자동 동기화 운영 절차

- 기존 의존 그래프와 테스트 결과를 기준선으로 고정한다.
- 구조 개편은 운영 서버의 자동 동기화 대상과 분리된 작업 트리에서 진행한다.
- 기존 URL, Blueprint 이름, CLI 실행 방법, 사용자 역할별 접근 결과를 기록한다.
- 회사 2개, 회사별 사용자 2명 이상의 격리 시험 데이터를 준비한다.

**검증** 기존 시험 결과와 import 순환 목록을 재현한다. 운영 DB·실제 메일·외부 API 없이 실행되는 시험 환경을 확인한다.

### 1단계 — 안전한 정리 및 공통 경로 확립 · 위험 낮음

**대상** `config.py`, `relevance.py`, `tender_vectors.py`, `hr_news.py`, `newsletter.py`, `insight.py`, `topic_focus.py`, `tender_brief.py`

현재 여러 모듈이 `__file__`의 부모를 프로젝트 루트로 가정한다. 파일을 먼저 이동하면 잘못된 위치에 DB가 생성되거나 기존 설정을 읽지 못한다.

`config.py:4`의 `BASE_DIR`를 공통 기준으로 활용한다. 모듈별로 경로 변경만 수행하고 기존 테스트가 교체하는 경로 상수는 유지한다.

**검증** `test_tender_vectors`, `test_topic_focus`, `test_focus_switch`, `test_brief_*`, `test_local_llm` 및 임시 경로 시험.

### 2단계 — 독립적인 사업동향 패키지 이동 · 위험 낮음

**대상** `trends.py`, `trend_*.py` → `market/`, 관련 라우트와 테스트

순환 의존이 없는 기능군이므로 패키지 이동 절차를 검증하기 좋다.

**위험** `trends.rank_topics`, `trends.comparison`을 직접 교체하는 테스트가 있다. 공개 통계 캐시와 개인 설정 적용 순서도 유지해야 한다.

**검증** `test_trends`, `test_trend_*`, `test_pages_render`. 같은 데이터에서 통계 수치와 개인별 숨김 결과를 비교한다.

### 3단계 — 추천 로직을 라우트에서 분리 · 위험 중간

**대상** `routes/tenders.py`, `routes/cases.py`, `reasons.py`, `case_eval.py`, `missed_diagnosis.py`, `recommendations/dashboard.py`

후보 조건·관심 필터·구역 조회·대표 공고 선정·처리 이력 조회를 추출한다. 이후 `scoring`, `relevance`, `case_*` 등 추천 기능을 순차 이동한다.

**위험** 추천 순서, 상위 15건, 날짜 경계, 대표 공고 처리, 검색과 상세 간 점수 일치.

**검증**

- `test_dashboard_unchanged`, `test_dashboard_performance`
- `test_relevance_screens`, `test_case_*`, `test_missed_diagnosis`
- `test_reasons*`, `test_recommendation_feedback`
- `test_dashboard_performance.py:38`의 후보 조회 SQL 1회 조건 유지

이 단계가 끝나면 추천 패키지에서 `routes`를 import하는 코드가 0개여야 한다.

### 4단계 — 공고 규칙과 원문 검증 순환 제거 · 위험 중간~높음

**대상** `database.py`, `notice_rules.py`, `deduplication.py`, `notice_*.py`, `crawlers/official_notices.py`

세 번의 독립 작업으로 나눈다.

1. 날짜·분류·정규화 순수 함수 추출
2. 기관별 첨부 처리와 공통 원문 판정 함수 분리
3. 순환 제거 후 `notices/` 패키지 이동

**특별 위험** `notice_documents.py:1191–1193`은 인접한 `notice_scan.ps1`을 찾고 자기 Python 파일을 별도 프로세스로 실행한다. 이동 시 프로젝트 루트 기준 경로와 `python -m notices.documents` 방식의 실행을 함께 검증한다.

**검증** `test_notice_*`, `test_quality*`, `test_collection_dedup`, `test_origin_repair`, `test_recovery_*`, `test_attachment_number`. 저장 결과·중복 관계·재수집 시 신규 건수·기존 북마크를 대조한다.

### 5단계 — 뉴스레터와 개인 메일 이동 · 위험 중간~높음

**대상** `newsletter.py`, `insight.py`, `topic_focus.py`, `hr_news.py`, `verify.py`, `tender_brief.py`, `digest_*.py`, `routes/newsletter.py`, `routes/digest.py`, `routes/auth.py`

먼저 `insight`와 `topic_focus`의 순환을 해소한다. 공용 뉴스레터와 개인 메일의 기존 발송 규칙은 유지하면서 패키지만 이동한다.

**위험** SMTP 중복 발송, 수신거부 토큰, 기존 발송 이력, CLI 실행 경로, 계정 화면의 인증 API 연결.

**검증** `test_newsletter_*`, `test_topic_focus`, `test_skip_hides_topic`, `test_brief_*`, `test_digest_*`. 모의 발송으로 재시작·동시 실행·처리 결과 불명 상태의 재발송 방지를 확인한다.

### 6단계 — 스케줄러의 수집처 목록 분리 · 위험 높음

**대상** `scheduler.py:39–77`, `crawlers/catalog.py`, `routes/settings.py`, `routes/tenders.py`

`NOTICE_FEEDS`, 지원 유형, `collection_sites()`, `enabled_notice_sites()`를 옮긴다. 라우트가 설정 목록을 조회하기 위해 스케줄러 전체를 import하는 의존을 제거한다.

크롤러 생성·실행 잠금·저장 트랜잭션은 그대로 유지한다.

**검증** `test_collection_health`, `test_crawl_request_scope`, `test_notice_feed`, `test_digest_freshness`, `test_collection_dedup`. 수집처 키 집합·활성 상태·선별 실행 범위·정기 회차 기록을 전후 비교한다.

실제 반영 시 프로젝트의 서버 재시작 6단계를 적용하고, 새 프로세스에서 캐시된 크롤러 인스턴스와 실제 수집 결과를 확인한다.

### 7단계 — 회사 모델 추가와 기존 데이터 이관 · 위험 높음

**대상** `database.py`, `access.py`, 신규 `tools/` 이관 명령, `tests/conftest.py`

- 기존 DB 백업 후 사본에서 먼저 실행한다.
- 회사 테이블과 사용자 소속 필드를 추가한다.
- 기존 계정은 검증된 초기 회사로 귀속한다.
- 기존 admin·moderator의 운영 권한을 명시적으로 매핑한다.
- 소유자 없는 필터·북마크, 고아 레코드를 별도 보고한다.
- 회사별 활성 회원 수와 좌석 제한을 검증한다.

`database.py:650–656`의 기존 마이그레이션은 예외 발생 후 롤백하고 계속 진행한다. 회사 소속 이관은 실패 시 중단하고 재실행 가능한 전용 명령으로 처리해야 한다.

**검증** 테이블별 전후 건수 일치, 미귀속 활성 계정 0개, 잘못된 참조 0개, 두 번째 실행 시 추가 이관 0건, 복원 시험.

이 단계에서는 두 번째 회사의 실제 가입을 아직 열지 않는다.

### 8단계 — 회사 접근권한과 개인 데이터 격리 · 위험 최상

**대상** `app.py`, `decorators.py`, `access.py`, 회원·설정·공고·메모·추천 관련 라우트와 업무 패키지, 관리자 템플릿

회원 관리 → 개인 설정 → 메모·북마크 → 추천·사례 → 동향 순으로 적용한다.

`templates/base.html:27–28`, `templates/admin_users.html:132–228`, `static/js/detail.js`의 기존 역할 판단도 함께 수정한다.

**검증** 같은 회사의 다른 회원과 다른 회사 회원을 각각 대상으로 목록·상세·수정·삭제·건수·복사·내보내기를 시험한다. 다른 회사 ID를 지정해도 데이터가 반환되거나 변경되면 안 된다.

### 9단계 — 직접 SQLite 접근과 예약 작업 격리 · 위험 최상

**대상** `mailing/digest_*`, `usage_monitor.py`, `tender_brief.py`, 관련 `tools/`

- 구독자 선정과 발송 직전 재확인에 회사 활성 상태를 추가한다.
- 전역 `user_id=1` 설정 상속을 제거하고 공용 편집실의 명시적인 기본값으로 대체한다.
- 개인 설정 미등록 시 다른 고객의 설정이 적용되지 않도록 한다.
- 운영자 통계와 향후 회사 관리자 통계의 조회 범위를 분리한다.
- 공용 수집 회차와 개인 발송 중복 방지 조건을 유지한다.

**검증** A사 정지 시 A사 발송 0건, B사 정상 발송, 기존 수신거부 링크 유효, 재실행 중복 발송 0건, 다른 회사 열람 토큰 거절, 회사별 내보내기 결과에 타사 데이터 0건.

`test_digest_slots`, `test_digest_delivery`, `test_digest_routes`, `test_digest_jobs`, `test_usage_monitor`에 회사 격리 시험을 추가한다.

**9단계 검증을 완료한 뒤 두 번째 회사 가입을 허용한다.** 이후에는 회사 범위가 없는 구버전 코드로 단순 롤백해서는 안 된다.

## 3.1 파일 이동 시 별도 점검 목록

| 항목 | 확인 결과와 대응 |
|---|---|
| 테스트의 기존 import | 테스트 파일 85개가 루트 모듈을 직접 참조한다. 이동하는 모듈의 테스트 import와 monkeypatch 경로를 같은 배포 단위에서 수정한다. |
| `tools/` | `alio_compare.py:22`, `reason_rule_eval.py:25` 등 기존 import와 직접 SQL을 확인한다. 진단 도구의 독립 실행을 유지한다. |
| Dockerfile | `:23`의 `COPY . .`, `:39`의 `python -u app.py` 유지. Linux의 파일명 대소문자와 패키지 포함 여부를 확인한다. |
| `start_server.vbs` | `:19–22,57`에서 경로와 실행·중복감지 대상을 `app.py`로 지정한다. 진입점을 바꾸지 않는다. |
| `git_sync.py` | `:61–73`의 전체 자동 커밋·push가 개편 작업에 개입하지 않도록 분리한다. |
| 크롤러 캐시 | 현재 생성 함수는 `_load_crawlers()`다. 코드 이동 후 기존 프로세스의 인스턴스를 재사용하지 않는다. |
| 직렬화 경로 | 추적 Python 소스에서 pickle, 영속 APScheduler JobStore, 저장된 모듈 경로 로딩 코드는 발견하지 못했다. `tender_vectors.py:60,72`는 숫자 배열의 바이트 저장 방식이다. 운영 DB 내부는 미확인이다. |
| 기존 CLI | `hr_news.py`, `insight.py`, `newsletter.py`, `tender_brief.py`, `tender_vectors.py`의 직접 실행 경로는 전환 기간 동안 얇은 진입 파일로 유지한다. |

---

# 4. 지금 하지 말아야 할 것

| 보류할 작업 | 이유 |
|---|---|
| 마이크로서비스 분리 | 단일 운영 환경에서 배포·인증·장애 대응 비용이 커진다. |
| 회사별 서버·DB 구축 | 공고 수집 중복과 API 호출량 증가를 유발한다. |
| PostgreSQL 동시 이전 | 코드 구조, 회사 격리, DB 변경의 실패 원인을 구분하기 어렵다. |
| 모든 테이블에 `company_id` 일괄 추가 | 기존 개인 소유 키와 제약조건의 중복 및 불일치 위험이 크다. |
| 모든 지연 import 최상위 이동 | 모델 로딩, 설정 초기화, 독립 CLI 실행에 영향을 준다. |
| `database.py` 모델 전면 분할 | 현재 문제의 핵심인 소유권과 권한 정책 해결에 기여하는 정도가 작다. |
| `document_analyzer.py` 전면 재작성 | 문서 추출기와 외부 도구 호출의 회귀 위험이 크다. |
| 스케줄러와 크롤러 동시 재설계 | 수집 누락·중복 저장·발송 회차 오류를 함께 유발할 수 있다. |
| 전역 SQLAlchemy 필터만으로 격리 완료 선언 | 직접 SQLite 조회, 토큰 접근, 일괄 수정 경로가 남는다. |
| 전체 모듈 호환용 `import *` 유지 | 실제 실행 모듈과 테스트가 교체하는 객체가 달라질 수 있다. |

---

# 5. pyflakes 정리 항목

현재 Python 환경에서 `python -m pyflakes --version`은 `No module named pyflakes`를 반환했다. 설치 없이 AST와 심볼 테이블로 교차 점검했다.

제시된 **61 / 20 / 16건은 재현하지 못했다.** 아래는 현재 추적 파일에서 직접 확인한 후보로, 공식 pyflakes 실행 결과와 구분해야 한다.

| 분류 | 운영 코드 후보 | 테스트 후보 |
|---|---:|---:|
| 미사용 import | 15 | 2 |
| 미사용 지역변수 | 4 | 4 |
| 치환식 없는 f-string | 3 | 0 |

### 기계적으로 정리하기 좋은 항목

- `crawlers/generic_crawler.py:9`의 `timedelta`
- `remote_sync.py:15`의 `json`
- `routes/analysis.py:1`, `routes/data.py:1`의 `g`
- `routes/auth.py:1`의 `os`
- `routes/bookmarks.py:2,76`의 `AgencyWeight`
- `routes/filters.py:3`, `routes/pages.py:3`의 `moderator_required`
- `routes/pages.py:2`의 `UserPreference`, `AgencyWeight`
- `routes/newsletter.py:17`의 `login_required`
- `scoring.py:68`의 `numpy as np`
- `tests/test_reasons_review.py:7`의 `Bookmark`, `DismissedTender`
- `routes/auth.py:363,370`의 사용하지 않는 `as e`
- `app.py:360`, `crawlers/base_crawler.py:129`, `newsletter.py:474`의 불필요한 `f` 접두어

### 동작 확인 후 정리할 항목

- `routes/newsletter.py:160,331`의 `import insight`는 해당 함수에서 직접 사용하지 않는다. `_conn()`의 초기화 경로를 유지하며 제거한다.
- `document_analyzer.py:1229,1241`의 `has_rpm`, `tried_models`는 현재 반환 결과에 사용되지 않는다. AI 오류 분류 시험 후 제거한다.
- `tests/test_alio_recommendations.py:33,34,105`, `tests/test_reasons_api.py:116`은 변수 대입만 제거한다. 테스트 데이터를 생성하는 함수 호출은 반드시 남긴다.

### 유지해야 할 공개 심볼과 재노출 경로

| 심볼 | 유지 근거 |
|---|---|
| `crawlers/__init__.py:3–14`의 5개 클래스 | `__all__`에 명시된 공개 API |
| `scheduler.settings_manager` | `routes/tenders.py:1051,1060`에서 가져온다. |
| `scheduler._sample_digest` | `tests/test_collection_health.py:36`에서 직접 참조한다. |
| `notice_audit.read_public`, `OriginError`, `as_html` | `notice_intake.py:46–51`과 원문 검증 시험이 사용한다. |
| `trends.comparison`, `trends.rank_topics` | `tests/test_trend_comparison.py:14`, `tests/test_trends.py:284–290`에서 교체한다. |

이들은 모두 미사용 경고가 발생한다는 뜻은 아니다. 일괄 정리 과정에서 보호해야 할 기존 인터페이스다.

---

## 최종 권고

이번 개편에서 가장 가치가 높은 결과는 **한 번 수집한 공공 공고를 모든 회사가 이용하면서, 각 회사의 고객 데이터와 권한이 독립적으로 관리되는 구조**다.

기술 책임자에게는 다음 세 가지를 우선 승인 대상으로 제안한다.

1. **구조** — 업무 패키지 4개와 `access.py` 도입, 기존 서버 진입점 유지
2. **소속 정책** — 최초 버전은 계정당 한 회사, 플랫폼 운영자와 회사 관리자 분리
3. **정보 공개 정책** — 개인 메모 기본 비공개, 회사 간 데이터 접근 차단을 두 번째 고객사 등록의 필수 조건으로 지정

현재 규모에서는 이 정도 구조로 충분하다. 더 큰 아키텍처 변경은 실제 고객 수, 쓰기 경합, 발송량과 운영 장애 기록을 근거로 결정하는 편이 합리적이다.

이번 검토에서는 파일 생성·수정·삭제, 서버·크롤러·테스트 실행, 네트워크 호출을 하지 않았으며 `.env`와 `data/settings.json`의 내용도 열람하지 않았다.