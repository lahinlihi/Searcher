# AGENTS.md — 프로젝트 협업 규칙

---

## 팀 작업 방식 (2026-12-22 확정)

### 역할
- **팀장(Claude)**: 제품 주인과 방향을 정하고, 작업 지시서를 쓰고, 결과를 검토한다.
- **구현자(주로 Codex)**: 지시서 범위 안에서 구현한다. 가장 상위 모델을 쓴다.
- **교차 검토**: Codex 가 짠 코드는 Claude 가, Claude 가 짠 코드는 Codex 가 검토한다. 자기 코드를 자기가 승인하지 않는다.

### 구현자가 스스로 정하지 않는 것
제품이 달라지는 결정은 구현 중에 내리지 않고 팀장에게 되묻는다: 화면 구성·문구의 방향, 점수·순위 기준,
수집 범위, 권한·요금 구조, 설치·배포 방식, 데이터 삭제·이관. 지시서에 없는 기능을 "하는 김에" 넣지 않는다.

### 커밋
- 작업 하나가 끝나면 **무엇을 왜 바꿨는지** 적은 커밋을 따로 남긴다. 여러 작업을 한 커밋에 묶지 않는다.
- `git_sync.py` 의 자동 커밋(`auto: ...`)은 안전망일 뿐이다. 작업을 자동 커밋에 맡겨 두지 않는다.
- 구현자는 커밋·푸시하지 않고 작업 폴더에 변경을 남긴다. 검토를 통과하면 팀장이 커밋한다.

### 정리 회차
기능 3~4개가 들어가거나 한 주가 지나면 새 기능을 멈추고 테스트·중복 제거·문서 맞추기만 한다.
정리 회차에서는 화면과 동작을 바꾸지 않는다.

### 두 규칙 문서
`CLAUDE.md` 와 `AGENTS.md` 는 같은 규칙을 담는다. 한쪽을 고치면 같은 커밋에서 다른 쪽도 고친다.

---

## 안정 동작 코드 수정 금지 규칙 (최우선 원칙)

### 원칙
현재 정상 동작 중인 코드(에러 로그 없이 돌아가던 로직)를 "더 나은 방법"이라는 이유로
교체하기 전에, 반드시 다음을 먼저 수행한다:

1. 실제 문제가 재현되는 증거를 먼저 확보한다 (로그, 에러 메시지, 재현 스크립트)
2. 원인이 정말 그 코드에 있는지 격리 테스트로 확인한다 (다른 원인 배제)
3. 수정안을 적용하기 전, 수정으로 새로 생기는 실패 모드가 있는지 점검한다
   (예: 매 호출마다 네트워크 요청이 추가되는가? 동시 실행 시 충돌하는가?)
4. 수정 후에는 반드시 실제 동작 테스트로 검증한다 (로그 확인만으로 "적용 완료" 선언 금지)

### 배경
ChromeDriver 버전 불일치 문제를 고치려고 안정적으로 동작하던 Selenium Manager
방식을 webdriver-manager로 교체했으나, 이 변경 자체가 매 크롤러 실행마다
네트워크 확인/다운로드를 유발해 오히려 크롤러 크래시를 일으켰다.
"고치려는 시도"가 실제로는 더 큰 문제를 만든 사례.

---

## 카카오 OAuth 설정 규칙 (중요)

### Redirect URI 등록 위치
카카오 Developers에서 Redirect URI는 **"카카오 로그인 → 일반"이 아니라**
**앱 설정 → 플랫폼 키 → REST API 키 수정** 페이지의 "카카오 로그인 리다이렉트 URI" 항목에 등록한다.
"카카오 로그인 → 일반" 탭에는 해당 항목이 없다. 이 사실을 사용자에게 안내할 때 절대 "일반 탭에 있다"고 하지 않는다.

### 클라이언트 시크릿
- 콘솔에서 활성화 **OFF** 시: `client_secret` 제거, `token_endpoint_auth_method='none'` 사용
- 콘솔에서 활성화 **ON** 시: `.env`에 `KAKAO_CLIENT_SECRET` 등록, `token_endpoint_auth_method='client_secret_post'` 사용
- 기본값(OFF)으로 운영하는 것이 간단함. 시크릿 값 불일치 시 `Bad client credentials` 오류 발생

---

## Searcher 프로젝트 — 코드 수정 후 서버 자동 재시작 규칙

### 규칙: 서버 재시작이 필요한 작업 완료 후 자동으로 재시작 실행

Flask 서버는 코드 변경 사항을 실시간 반영하지 않으므로, 아래 파일 수정 시 작업 완료 즉시
자동으로 서버를 재시작해야 한다. 사용자에게 "서버 재시작이 필요합니다"라고 안내만 하고
끝내지 말고, 직접 재시작까지 수행한다.

#### 재시작이 필요한 작업 목록
- `routes/*.py` 수정 (API 엔드포인트, 라우팅 로직)
- `crawlers/*.py` 수정
- `scheduler.py` 수정
- `app.py` 수정
- `database.py` 수정
- `document_analyzer.py` 수정

#### ⚠️ 절대 금지 사항

- `cmd /c "taskkill /PID $PID /F"` — Git Bash(MSYS)에서 경로 변환 문제로 프로세스를 죽이지 못하는 경우가 있음. **사용 금지**
- **포트 조회만으로 "종료됨"·"기동됨"을 판단하지 않는다.** `Get-NetTCPConnection -LocalPort 5002 -State Listen` 과 `netstat` 은
  서버가 응답 중인데도 5002 LISTEN 줄을 보여주지 않는 경우가 있다(2026-11-05, 11-17 확인). 구버전 프로세스를 놓치면
  구버전 코드가 계속 서빙된다. **`app.py` 를 실행 중인 python 프로세스 목록**으로 판단한다.
- HTTP 응답 확인만으로 "코드 적용 완료" 선언 — 구버전 서버도 HTTP 응답을 반환함
- `nohup python app.py &` 로 띄우기 — 세션이 끝나면 서버도 함께 내려간다(2026-11-05: 서버가 죽어 07:30 작업이 돌지 않음)
- 크롤링이 진행 중일 때 재시작 — 수집 중이던 결과를 잃고 Selenium 브라우저가 주인 없이 남는다
- **코드 반영(`git merge`·`git pull` 등)과 서버 종료를 한 명령에 묶기** — 반영이 실패해도 다음 줄이 그대로 실행돼 서버만 내려간다.
  반영이 성공한 것을 확인한 뒤, 별도 명령으로 서버를 내린다 (2026-12-22: ff 병합 실패 뒤 서버가 꺼져 약 4분 중단)
- 종료 직후 곧바로 새 서버 시작 — 직전 프로세스가 `server_restart.log` 를 아직 잡고 있으면 `Start-Process` 가 실패한다 (2026-12-22 확인)

#### 서버 재시작 절차 — 6단계 필수

명령은 **PowerShell** 기준이다.

**Step 1: 크롤링 진행 여부 확인 후 기존 프로세스 종료**
```powershell
Set-Location C:\Users\USER\Searcher
python -c "import sqlite3;c=sqlite3.connect('file:data/tenders.db?mode=ro',uri=True);print(c.execute('select status from crawl_logs order by id desc limit 1').fetchone()[0])"
# → running 이면 끝날 때까지 기다린다 (정기 크롤 09:00, 13:00 / 약 7분)

Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'app\.py' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force; "PID $($_.ProcessId) 종료" }
```

**Step 2: 프로세스가 0개이고 로그 잠금이 풀렸는지 확인**
```powershell
for ($i=1; $i -le 10; $i++) {
  if (-not (Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'app\.py' })) { "app.py 프로세스 0개 확인"; break }
  Start-Sleep 1
}
```

로그 파일 잠금도 풀렸는지 확인한다 (최대 20초). 풀리지 않으면 Step 3 으로 가지 않는다.
```powershell
for ($i=1; $i -le 20; $i++) {
  try { $fs=[IO.File]::Open("C:\Users\USER\Searcher\server_restart.log",'Open','ReadWrite','None'); $fs.Close(); "로그 잠금 해제 확인"; break }
  catch { Start-Sleep 1 }
}
```

**Step 3: 새 서버 시작**
```powershell
Start-Process -FilePath "C:\Python314\python.exe" -ArgumentList "-u","app.py" `
  -WorkingDirectory "C:\Users\USER\Searcher" `
  -RedirectStandardOutput "C:\Users\USER\Searcher\server_restart.log" `
  -RedirectStandardError  "C:\Users\USER\Searcher\server_restart_err.log" `
  -WindowStyle Hidden -PassThru
```
> `-u` 를 빼면 출력이 버퍼에 쌓여 로그 파일이 한참 동안 0바이트로 남는다(2026-11-17 확인).
> `Start-Process` 로 띄워야 이 세션이 끝나도 서버가 살아 있다.

**Step 4: 서버 HTTP 응답 확인 (최대 90초 대기)**
```powershell
for ($i=1; $i -le 90; $i++) {
  try { $code = (Invoke-WebRequest -Uri "http://localhost:5002/api/memos/unread-count" -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop).StatusCode }
  catch { $code = $_.Exception.Response.StatusCode.value__ }
  if ($code -eq 401 -or $code -eq 200) { "서버 기동 확인: HTTP $code"; break }
  Start-Sleep 1
}
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'app\.py' } | Select-Object ProcessId, CreationDate
```
> `/` 로 확인하지 않는다. localhost 로 `/` 를 열면 공개 도메인으로 301 리다이렉트되므로 200/302 가 나오지 않는다.
> `/api/...` 는 리다이렉트 대상이 아니다. 로그인 없이 부르면 **401 이 정상**이다.
> 프로세스가 **1개**이고 시작 시각이 방금인지 함께 본다.

**Step 5: 신규 코드 적용 확인 (수정한 모듈·함수 기준)**
```bash
cd /c/Users/USER/Searcher
python -c "
import sys, inspect; sys.path.insert(0, '.')
from routes.tenders import 수정한_함수명   # 수정한 모듈/함수로 교체
src = inspect.getsource(수정한_함수명)
assert '핵심_변경_패턴' in src, '신규 코드 미적용!'
print('신규 코드 적용 확인')
"
```
> 이것은 디스크의 코드를 확인할 뿐이다. 가능하면 **실행 중인 서버의 동작**으로도 확인한다
> (바뀐 응답, 서빙되는 JS 내용, 새 로그 문구 등).
> 실패 시: `server_restart_err.log` 와 `server_restart.log` 에서 원인 확인

**Step 6: 사용자에게 보고**
Step 1~5가 모두 통과한 이후에만 "적용 완료"를 보고한다.

#### 서버 감시 (2026-12-23 등록)

윈도우 예약 작업 `HighSearch Watchdog` 이 5분마다 `tools/watchdog.py` 를 돌린다. `app.py` 프로세스가 없으면
20초 뒤 다시 확인하고 `start_server.vbs` 로 서버를 띄운 뒤 알림 메일을 보낸다 (기록: `logs/watchdog.log`).

- **Claude 세션에서 `Start-Process` 로 띄운 서버는 Claude 데스크톱 앱이 재시작될 때 함께 내려간다**
  (2026-12-23 08:20 확인: 오류 기록 없이 종료, 같은 시각 앱 서비스 재시작). 감시 작업이 띄운 서버는 앱과 무관하다.
- 그래서 Step 3 은 `Start-Process` 대신 **`Start-ScheduledTask -TaskName "HighSearch Watchdog"`** 로 해도 된다
  (2026-12-23 시험: 종료 후 26초 만에 복구). 이 경우에도 Step 1·2·4·5 는 그대로 한다.
- Step 1 에서 서버를 내리고 Step 3 까지 20초 넘게 걸리면 감시가 먼저 서버를 띄울 수 있다. Step 3 전에
  `app.py` 프로세스가 이미 있는지 보고, 있으면 새로 띄우지 않는다 (두 개가 뜨면 5002 포트를 두고 충돌한다).
- 서버를 일부러 오래 내려 둘 때는 먼저 `Disable-ScheduledTask -TaskName "HighSearch Watchdog"` 하고, 끝나면 다시 켠다.

---

## Searcher 프로젝트 — 공공데이터포털(G2B) API 규칙

### 규칙 1: API 요청을 인위적으로 증폭시키지 않는다

공공데이터포털 G2B API는 API 키 기준으로 레이트 리밋을 적용한다. 429 응답 발생 시
최대 1시간 차단되며, 차단 중에는 모든 요청이 실패한다. 같은 키를 정기 크롤러도 쓴다.

### 규칙 2: 조회 기간에는 API 가 정한 한도가 있다 — 한도 안에서 가장 넓게 한 번에 요청한다

**"넓은 범위로 한 번에" 가 항상 가능한 것이 아니다.** API 마다 조회 기간 한도가 있고, 넘으면
데이터가 아니라 오류가 온다.

| API | 확인된 한도 | 근거 |
|---|---|---|
| 입찰공고 목록 `getBidPblancListInfoServc` (정기 크롤러) | **달력 7일** (시작일 00:00 ~ 종료일 23:59 를 포함해 7일) | 2026-11-17 단일 요청으로 확인: 8일 → 오류, 7일·1일 → 정상 |
| 개찰결과 `getOpengResultListInfoServcPPSSrch` | **달력 7일** | 2026-12-03 단일 요청: 31일·8일 → 07 오류, 7일 → 정상 |
| 낙찰결과 `getScsbidListSttusServcPPSSrch` | **달력 7일** | 2026-12-23 단일 요청, 12-16~12-22 검색어 없이 용역 전체 674건 (8일은 07 오류) |
| 계약현황 `getCntrctInfoListServcPPSSrch` | **달력 7일** | 2026-12-23 단일 요청, 12-16~12-22 검색어 없이 용역 전체 24,217건 |

2026-12-23 계약현황 실조회에서 `numOfRows=999`가 적용됐다(첫 5쪽에 4,995건). 최근 기간은 조회 도중에도
`totalCount`가 바뀐다. 12-16~12-22의 오전과 15:18 응답은 계약 24,217→24,267건, 낙찰 674→694건이었다.
수주 이력 저장소(`award_store.py`)는 증가한 총건수를 따라가며 마지막에 고유 행 수가 부족하면 `partial`(`drift`)로
기록하고 다음 보충 때 재조회한다. 총건수 감소·쪽 번호 불일치·동일 쪽 반복은 실행을 중단한다.
요청 간격은 1.5초 이상, 실행당 최대 700회다. 매일 어제까지 7일을 다시 읽고 야간에는 최근 60개월(5년)을
낙찰부터 보충한 뒤 계약은 최대 20개 기간까지 읽는다. 위 표본 기준 일일 26회, 계약 20개 기간은 약 500회다.
429·오류 코드·알 수 없는 응답·연속 통신 오류 2회에 실행 전체를 중단한다. 키와 요청 URL을 로그에 남기지 않는다.

수행이력(`g2b_history.py`)은 위 한도 때문에 7일 창을 이어 붙여 조회한다. 호출 수는 검색어 × 2 × 창 수
(기본 1 × 2 × 105 = 210회)이므로 `HISTORY_MONTHS`·`MAX_QUERIES` 를 늘리면 호출이 그대로 는다.

- 한도 초과 응답은 HTTP 200 에 `resultCode: 07`, `resultMsg: 입력범위값 초과 에러` 로 온다.
  **429 가 아니다.** 본문 최상위 키가 `response` 가 아니라 `nkoneps.com.response.ResponseError` 라서
  크롤러 로그에는 "잘못된 응답 형식" 으로 찍힌다. 이 문구를 보면 기간 한도부터 의심한다.
- 크롤러의 기간은 `시작 = 오늘 - days_range` 의 00:00 부터 오늘 23:59 까지다. 즉 `days_range` 보다
  **하루 많은** 날짜를 요청한다. 한도가 7일이면 `days_range` 는 **6** 이어야 한다
  (`data/settings.json` 의 `g2b_api.days_range`).
- 한도는 공지 없이 바뀐다. 2026-11-10 까지 8일 범위가 통하다가 11-11 부터 거부됐다.

#### 잘못된 접근 (절대 금지)
- 한도보다 **잘게** 쪼개기 — 7일까지 되는 API 를 하루씩 7번 부르는 것
- 한도를 확인하지 않고 넓은 범위(예: 5년)를 한 번에 요청 — 오류만 돌아온다
- 테스트 목적으로 동일 API를 반복 호출 (loop, 배치 등)

#### 올바른 접근
- 한도 안에서 **가장 넓은 단일 범위**로 1회 요청 후 페이지네이션
- 한도를 넘는 기간이 꼭 필요하면 **한도 단위로만** 나눈다 (그보다 잘게 나누지 않는다)
- 결과가 한 페이지를 넘을 때만 다음 페이지를 요청

#### 테스트 시 주의
- G2B API 연결 테스트는 **단일 요청**으로만 수행한다. 한도를 찾을 때도 요청마다 조건을 하나만 바꾸고,
  각 요청의 조건과 응답을 기록한다 (루프로 범위를 훑지 않는다)
- 로직 검증은 API 호출 없이 Python 내에서 데이터 변환 로직만 단독 실행

---

## Searcher 프로젝트 — 크롤러 수정 후 필수 절차

### 규칙: 크롤러 코드 수정 후 반드시 서버 재시작

이 프로젝트는 Flask 서버(`app.py`)가 시작될 때 모든 크롤러를 임포트하여 `scheduler.crawlers` 딕셔너리에 **인스턴스로 캐싱**한다.

```
서버 시작 → _init_crawlers() → IrisCrawler() 인스턴스 생성 → self.crawlers['iris']에 저장
```

따라서 **서버가 실행 중인 상태에서 크롤러 `.py` 파일을 수정해도, 수동 크롤링을 실행하면 메모리에 남아 있는 구버전 인스턴스가 그대로 사용된다.** (`.pyc` 캐시 문제가 아닌, 런타임 인스턴스 캐시 문제)

#### 반드시 지켜야 할 절차

1. `crawlers/` 또는 `scheduler.py` 파일 수정 완료
2. **서버 프로세스 재시작** (기존 PowerShell 창 종료 → 새로 실행)
3. 재시작 후 수동 크롤링으로 검증

#### 검증 방법 (재시작 없이 코드 레벨에서 빠르게 확인)

서버 재시작 없이 크롤러 동작을 검증할 때는 **직접 Python 스크립트로 실행**:

```bash
cd /c/Users/USER/Searcher
python -u -c "
import sys; sys.path.insert(0, '.')
from crawlers.iris_crawler import IrisCrawler
result = IrisCrawler().crawl()
print(result['count'], 'items')
"
```

수동 크롤링 버튼(웹 UI)은 서버 재시작 후에만 신뢰할 수 있다.

---

## Searcher 프로젝트 — 수집처 추가·수정 시 실제 공고와 쪽 이동 검증

새 수집처를 등록하거나 기존 목록·원문·저장 방식을 바꿀 때 다음을 확인하고 기관별 근거를 남긴다.

1. 실제 공개 목록에서 첫 쪽과 다음 쪽의 공고번호를 대조한다. 쪽별 고유번호 수, 겹치는 수, 다음 쪽에서만 확인한 수, 건너뛴 행과 종료 근거를 기록한다. 여러 쪽을 읽는 경우 중간과 마지막 경계도 확인한다. 첫 쪽 반복, 비정상 빈 응답, 일부 판독 누락과 상한 도달은 완료로 간주하지 않는다.
2. 다음 쪽에서 새로 확인한 공고를 골라 하이서치에서 제공하는 상세 주소가 해당 공고로 연결되는지 확인한다. 공고번호·제목·기관·게시일을 목록과 대조하고 마감일은 원문에 확인되는 경우만 인정한다. 목록이나 로그인 화면으로 이동하는 경우와 종료·삭제·권한 제한은 근거대로 구분한다.
3. 실제 저장 경로로 수집 대상과 저장 결과를 대조한다. 기간 밖·정정·취소·교차 게시로 제외한 이유를 구별한다. 같은 제목의 별도 번호는 보존하고, 쪽 번호만 달라진 글과 고정 공지는 중복 저장하지 않는다. 동일한 자료를 다시 넣었을 때 신규 0건인지, 기존 관심·메모·정정 이력이 유지되는지 확인한다. 실데이터 보완 전 백업과 사본 검증을 한다.
4. 첫 쪽 종료 또는 기간 일괄 제공은 전체 건수·마지막 쪽 표시 등 근거를 남긴다. 호출 제한이나 장애가 있으면 실제 보관 응답이나 정기 수집을 활용하고 위의 나라장터 호출 제한을 지킨다. 건수 로그만 있거나 응답을 검증하지 못한 경로는 미확인으로 기록한다. 제한을 우회하거나 시험을 위해 대량 재호출하지 않는다.
5. 오류를 재현하는 오프라인 시험을 추가하고 수정 후 관련 시험과 전체 회귀 시험, 코드 리뷰를 수행한다. 서버 재시작 절차를 따르고 실수집 또는 다음 정기 실행의 결과로 최종 검증한다. 보고 시 목록 수집·상세 연결·실제 저장을 나눠 적고 확인 시각, 표본 범위, 잔여 오류를 명시한다.

---

## Searcher 프로젝트 — 크롤러는 "0건"을 성공으로 보고하지 않는다

### 원칙
크롤러가 예외 없이 끝났다는 것과 수집이 됐다는 것은 다르다. **"성공, 0건" 이 몇 번 이어지면
고장으로 본다.** 수집 결과를 볼 때는 성공 표시가 아니라 **사이트별 마지막 적재일**을 본다.

```sql
SELECT source_site, COUNT(*), MAX(substr(created_at,1,10)) AS last_new
FROM tenders GROUP BY source_site ORDER BY last_new;
```

### 배경 (2026-11-17 에 한꺼번에 발견)
로그 화면에는 전부 "성공" 으로 떠 있었다.

| 사이트 | 겉보기 | 실제 | 멈춘 기간 |
|---|---|---|---|
| 경상북도 | 성공, 0건 | 사이트 개편으로 선택자가 맞지 않음 | 2개월 |
| 대구테크노파크 | 성공, 100건 | 상세 링크가 없어 전부 목록 주소를 URL 로 가짐 → URL 중복 판정이 전부 버림 | 4개월 |
| 광진구 | 성공, 10건 | 구청 RSS 피드가 2025-08 글에서 멈춰 있음 (외부 원인) | 7개월 |
| 나라장터 입찰공고 | **실패** 로 표시됐으나 엿새 방치 | API 기간 한도 변경 | 6일 |

### 지켜야 할 것
- 새 크롤러·새 사이트 설정은 **첫 페이지를 받았는데 0건이면 오류로 기록**한다 (`self.errors` 에 추가 → `success=False`)
- "수집 N건" 만 보고 끝내지 않는다. **신규로 저장된 건수**를 함께 본다. 수집은 되는데 저장이 0이면 중복 판정을 의심한다
- 상세 링크가 없는 사이트는 URL 이 목록 주소로 채워진다. 이 URL 은 공고의 고유값이 아니다
- 크롤러를 고친 뒤 검증은 **실제 크롤 1회 후 DB 에 새 행이 들어왔는지**로 한다

---

## Project Initialization & Feature Planning Rule

### Target Files

- Project folder root: `AGENTS.md`, `README.md`, `docs/product-contract.md`

### Principle

Before generating the initial project structure for a new project, first define:

- Core features
- Primary user flows
- Acceptance criteria for each flow
- Core E2E scenarios that must pass

Write them in `docs/product-contract.md` first.

Then:

1. Summarize the core features in `README.md`
2. Design routes, data model, and folder structure based on the defined flows
3. Implement only after the product contract is clear

### Scope

Apply this rule:

- When starting a new project
- When resetting project architecture
- When adding a major new feature that changes core user flows

---

## AGENTS.md Improvement Rule

### Target File

Current project folder root: `AGENTS.md`

### Principle

If you encounter and resolve an error, and if that error is not a simple technical mistake but caused by knowledge limitations or coding style, propose to the user to update `AGENTS.md` with a fundamental solution to prevent that error.

### Example

> Situation: Wrote code following Tailwind CSS v3, an error occurred, and found the solution in the v4 documentation.
>
> Improvement: "Use Tailwind CSS according to the v4 usage released in 2025. If unsure, refer to the documentation."

---

## React + Vite Development Rules (npm)

**Stack is fixed:** React + TypeScript + Vite + Tailwind CSS + Motion (Framer Motion) + Firebase + React-Router-Dom + Zustand + Tanstack Query (v5)

**Mobile-First Design:** Always design and implement for mobile screens first, then scale up to larger screens.

**Run lint, npm run build, tsc:** Always debug after jobs done.

---

### 1) Fixed stack and allowed libraries

Use exactly these libraries for the listed responsibilities:

| Responsibility | Library |
|---|---|
| Build/dev | Vite |
| UI | React |
| Language | TypeScript (strict) |
| Styling | Tailwind CSS |
| Animation | Motion (Framer Motion) |
| Backend SDK | Firebase Web SDK (modular v9+) |
| Global State | Zustand |
| Data Fetch / Server State | @tanstack/react-query (v5+) |

- Use Tanstack Query **strictly** for asynchronous server state and data fetching.
- Use Zustand **only** for synchronous, global client UI state (e.g., dark mode, sidebar open/close, multi-step form data).
- Do not add alternatives for the same responsibility.

**Forbidden additions:**
- Animation: react-spring, gsap wrappers → use Motion
- Styling: styled-components, emotion, CSS frameworks → use Tailwind

---

### 2) README.md is the source of truth (keep it correct)

**Before doing any of these:**
- Installing a package
- Creating a folder
- Adding a new feature (anything user-facing or cross-cutting)

**Do this first:**
1. Open `README.md`
2. Check: `features` (already implemented?), `project-structure` (where does this belong?), any conventions

If an equivalent feature or module exists, extend it. Do not re-create it.

**After doing any of these:**
- Update `README.md` immediately: `project-structure` and `features` sections

**After any change, verify these three agree:**
- `README.md` (what exists and how to run it)
- `package.json` (scripts + deps)
- `package-lock.json` (locked dependency graph)

No contradictions allowed.

---

### 3) Dependency management with npm (reproducible installs)

- Use **npm only**
- Commit **`package-lock.json`** with every dependency change
- Do not edit `package-lock.json` manually

---

### 4) Project structure (prevents duplicate code)

```
src
+-- assets            # Static files (images, fonts, etc.)
+-- components        # Shared UI components used across the entire app
+-- features          # Domain-specific logic and components (e.g., features/auth)
+-- pages             # Route-level files only; split large files into features/ or components/
+-- store             # Zustand stores for global state
+-- firebase
|   +-- config.ts     # Firebase init and exports (hardcode firebaseConfig here)
|   +-- auth.ts       # (ONLY IF AUTH REQUESTED) Pure auth business logic
+-- utils             # Shared utility functions
+-- main.tsx          # Main app component; contains providers
+-- router.tsx        # Routes (path ↔ page mapping only; use React-Router v6+)
```

Root: `.gitignore`, `eslint.config.js`, `index.html`, `package-lock.json`, `package.json`, `README.md`, `tsconfig.*.json`, `vite.config.ts`, `public/`, `node_modules/`

---

### 5) TypeScript rules

`tsconfig.json` must keep:
- `"strict": true`
- `"noUncheckedIndexedAccess": true` (recommended)
- `"noImplicitOverride": true` (recommended)

Do not use `any`. Use `unknown` for untrusted values.

---

### 6) Firebase rules (single init, modular imports)

- Use Firebase modular SDK (v9+)
- Create Firebase app and exported clients in exactly one place: `src/firebase/config.ts`
- No other file calls `initializeApp`
- Import style must be modular:

```typescript
import { initializeApp } from "firebase/app";
import { getAuth } from "firebase/auth";
import { getFirestore } from "firebase/firestore";
```

---

### 7) Motion (Framer Motion) rules

- Use Motion components for animation (`motion.div`, etc.)
- Prefer variants for consistency; store common variants in `src/utils/motionPresets.ts`
- Do not introduce additional animation libraries

---

### 8) Tailwind rules

- Use Tailwind for all styling
- Keep global CSS minimal
- Do not use arbitrary hex values (e.g., `text-[#ff5733]`)
- Use Tailwind's default color palette for generic styling; define brand colors (primary, secondary, background) using CSS Variables in `index.css`

---

### 9) Firebase config & rules setup (NO .env required)

*(Note: Setup Firestore rules and Auth config ONLY IF explicitly requested by the user)*

**DO NOT use `.env` files for Firebase client configuration.**

Firebase client config values (`apiKey`, `projectId`, `appId`) are safe to expose in client-side code per official Firebase documentation. Hardcode the `firebaseConfig` object directly in `src/firebase/config.ts`:

```typescript
const firebaseConfig = {
  apiKey: "AIzaS...",
  authDomain: "real-id.firebaseapp.com",
  projectId: "real-id",
  storageBucket: "real-id.firebasestorage.app",
  messagingSenderId: "realvalue",
  appId: "realvalue:web:realvalue"
};
```

Firestore rules:
- `general` (collection) / `base` (doc): `allow read: if true`
- `users` (collection) / `uid` (doc):

```
match /users/{userId}/{document=**} {
  allow read, write: if request.auth != null && request.auth.uid == userId;
}
```

**Exception:** Third-party private keys (e.g., OpenAI, Stripe) must NEVER be hardcoded — MUST use `.env`.

---

## Optional Features: CRUD & Auth (Only when requested)

**DEFAULT TO HOSTING ONLY:** By default, use Firebase only for Hosting. **DO NOT** implement Firebase Auth, Google Login, or Firestore unless the user explicitly requests it.

If Auth or DB features are explicitly requested:
- Do NOT use complex `getDoc` queries that need Firestore index feature
- Write proper `firestore.rules` to ensure each user can access own data only
- Write code that stores user data in Firestore → `users` (collection) → `uid` (doc) when user first signs up

# Project Initialization & Feature Planning Rule
## Target Files
project folder root: AGENTS.md, README.md, docs/product-contract.md

## Principle
Before generating the initial project structure for a new project, first define:
- core features
- primary user flows
- acceptance criteria for each flow
- Core E2E scenarios that must pass

Write them in docs/product-contract.md first.

Then:
1. summarize the core features in README.md
2. design routes, data model, and folder structure based on the defined flows
3. implement only after the product contract is clear

## Scope
Apply this rule:
- when starting a new project
- when resetting project architecture
- when adding a major new feature that changes core user flows

# AGENTS.md Improvement
## Target File
Current project folder root, AGENTS.md

## Principle
If you encounter and resolve an error, and if that error is not a simple technical mistake but caused by your knowledge limitations or coding style, propose to the user to update AGENTS.md with a fundamental solution to prevent that error.

## Example
Situation: Wrote code following tailwindcss v3, an error occurred, and found the solution in the v4 documentation.
Improvement: "Use tailwindcss according to the V4 usage released in 2025. If unsure, refer to the documentation."

---

# React + Vite Development Rules (npm)

**Stack is fixed:** React + TypeScript + Vite + Tailwind CSS + Motion (Framer Motion) + Firebase + React-Router-Dom + Zustand + Tanstack Query(v5)

**Mobile-First Design:**: Always design and implement for mobile screens first, then scale up to larger screens.

**Run lint, npm run build, tsc**: Always debug after jobs done.

---

## 1) Fixed stack and allowed libraries

Use exactly these libraries for the listed responsibilities:

- **Build/dev:** Vite
- **UI:** React
- **Language:** TypeScript (strict)
- **Styling:** Tailwind CSS
- **Animation:** Motion (Framer Motion)
- **Backend SDK:** Firebase Web SDK (modular v9+)
- **Global State:** Zustand
- **Data Fetch and Server data Management:** @tanstack/react-query(v5+)

Use Tanstack Query STRICTLY for asynchronous server state and data fetching. Use Zustand ONLY for synchronous, global client UI state (e.g., dark mode, sidebar open/close, multi-step form data).

Do not add alternatives for the same responsibility.

Examples of forbidden additions:

- Animation: react-spring, gsap wrappers (use Motion)
- Styling: styled-components, emotion, CSS frameworks (use Tailwind)

# Optional Features: CRUD & Auth (Only when requested)

**🔥 DEFAULT TO HOSTING ONLY:** By default, use Firebase only for Hosting. **DO NOT** implement Firebase Auth, Google Login, or Firestore unless the user explicitly requests database or login functionality.

If the user explicitly requests Auth or DB features, strictly follow these rules:
- DO NOT use complex getDoc queries that needs 'index' feature in firestore.
- write proper firestore.rules to ensure each user can access own data only.
- write code that make user data in firestore > users(collection) > uid(doc), when user first sign up.

---

## 2) README.md is the source of truth (keep it correct)

### Before doing any of these:

- installing a package
- creating a folder
- adding a new feature (anything user-facing or cross-cutting)

Do this first:

1. Open `README.md`
2. Check:
    - `features` (is this already implemented?)
    - `project-structure` (where does this belong?)
    - any conventions (naming, patterns, existing modules)

If an equivalent feature or module exists, extend it. Do not re-create it.

### After doing any of these:

- installing/removing/upgrading packages
- creating a folder
- adding a new feature

Update `README.md` immediately:

- `project-structure`: add the new folder/module and its role (one line)
- `features`: add/adjust the feature description and entry points

### After any change

Verify these three agree with each other:

- `README.md` (what exists and how to run it)
- `package.json` (scripts + deps)
- `package-lock.json` (locked dependency graph)

No contradictions allowed.

---

## 3) Dependency management with npm (reproducible installs)

### Rules

- Use **npm only**.
- Commit **`package-lock.json`** with every dependency change.
- Do not edit `package-lock.json` manually.

---

## 4) Project structure (prevents duplicate code)

Use this structure and meanings:

src

+-- assets            # assets folder can contain all the static files such as images, fonts, etc.
+-- components        # shared UI components used across the entire application (e.g., Buttons, Modals)
+-- features          # Domain-specific logic and components (e.g., features/auth, features/dashboard)
+-- pages             # Keep files route-level only. If a component gets too large, split it into `features/` or `components/`.
+-- store             # Zustand stores for global state management
+-- firebase          # firebase related files
|   +-- config.ts     # # Firebase init and exports. Hardcode the firebaseConfig object here.
|   +-- auth.ts       # (ONLY IF AUTH REQUESTED) Pure auth business logic (handleSignOut, handleSignIn).
+-- utils             # shared utility functions and libraries
+-- main.tsx          # main application component; contains providers
+-- router.tsx        # application routes. Path ↔ page mapping only. Use React-Router v6+ (createBrowserRouter)

.gitignore, eslint.config.js, index.html, package-lock.json, package.json, README.md, tsconfig.app.json, tsconfig.json, tsconfig.node.json, vite.config.ts, public/, node_modules/

---

## 5) TypeScript rules (keep correctness under AI-generated churn)

- `tsconfig.json` must keep:
    - `"strict": true`
    - `"noUncheckedIndexedAccess": true` (recommended)
    - `"noImplicitOverride": true` (recommended)
- Do not use `any`.
    - Use `unknown` for untrusted values.

---

## 6) Firebase rules (single init, modular imports)

- Use Firebase modular SDK (v9+).
- Create Firebase app and exported clients in exactly one place:
    - `src/firebase/config.ts`
- No other file calls `initializeApp`.
- Import style must be modular:

    `import { initializeApp } from "firebase/app";
    import { getAuth } from "firebase/auth";
    import { getFirestore } from "firebase/firestore";`
    

---

## 7) Motion (Framer Motion) rules (consistent animation strategy)

- Use Motion components for animation (`motion.div`, etc.).
- Prefer variants for consistency:
    - store common variants/presets in `src/utils/motionPresets.ts`
- Do not introduce additional animation libraries.

---

## 8) Tailwind rules (avoid style drift and class chaos)

- Use Tailwind for all styling.
- Keep global CSS minimal.
- Do not use arbitrary hex values (e.g., `text-[#ff5733]`).
- Use Tailwind's default color palette for generic styling, but strictly define Brand colors (primary, secondary, background) using CSS Variables in `index.css`.

---

## 9) Firebase config & rules setup(NO .env required)
*(Note: Setup Firestore rules and Auth config ONLY IF explicitly requested by the user)*
**DO NOT use `.env` files for Firebase client configuration.**
According to official Firebase documentation, values like `apiKey`, `projectId`, and `appId` are safe to expose in client-side code and are intended to be public. Do not waste time setting up environment variables for them. check real value and set

Hardcode the `firebaseConfig` object directly in `src/firebase/config.ts` like this:

```typescript
const firebaseConfig = {
  apiKey: "AIzaS...",
  authDomain: "real-id.firebaseapp.com",
  projectId: "real-id",
  storageBucket: "real-id.firebasestorage.app",
  messagingSenderId: "realvalue",
  appId: "realvalue:web:realvalue"
};
And, for proper protection, write Firestore rules like this:

- **general** (collection) / **base** (doc): allow read for everyone (e.g., `allow read: if true`).
- **users** (collection) / **uid** (doc): restrict access as follows:

`match /users/{userId}/{document=**} {
  allow read, write: if request.auth != null && request.auth.uid == userId;
}`

**Exception"** Third-party private keys (e.g., OpenAI, Stripe) must NEVER be hardcoded and MUST USE .env."

---

## Searcher 프로젝트 — 사내 Local LLM (llm_local.py)

AI 를 쓰는 곳(RFP 분석 `document_analyzer`, 시사점 `insight`, 공고 분류 `tender_brief`)은 모두
"프롬프트 → JSON" 이다. 설정 `ai_engine` 이 `local` 이면 `llm_local.chat_json()` 으로 보낸다 (기본 `gemini`).

- 서버는 **Open WebUI** (`.env` 의 `LOCAL_LLM_URL`). API 는 `/api/chat/completions`, `/api/models`.
  **`/v1/...` 은 웹 화면 HTML 을 돌려준다** — OpenAI 호환 경로로 짐작해 부르지 않는다.
- 키·주소·모델은 `.env` 에만 둔다 (`LOCAL_LLM_URL`, `LOCAL_LLM_API_KEY`, 선택 `LOCAL_LLM_MODEL`). 코드·로그·채팅에 값을 쓰지 않는다.
- 기본 모델 `ht-proposal-AI` (추론 꺼 둠: 간단한 요청 1.5초). 범용 `qwen3.6:35b-a3b` 는 `think:false`·`reasoning_effort:none` 을
  보내도 무시하고 20초대로 오래 걸린다 (2026-12-03 단일 요청 확인). 실제 RFP(분석 대상 11,833자)는 `ht-proposal-AI` 로 19.1초.
- Local 엔진은 실패해도 Gemini 로 넘어가지 않는다 (문서가 사외로 나가지 않게). 오류는 `[Local LLM 오류]` 로 표시.
- 엔진은 `data/settings.json` 을 매번 읽어 판단하므로(`llm_local.engine()`), 서버와 별도 프로세스인 정기 작업도 같은 설정을 따른다.
