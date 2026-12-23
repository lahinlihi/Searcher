# 하이서치 수집처 확대 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal** 8개 분야의 공식 게시판을 찾아 수집과 검색까지 검증한다.

**Architecture** 기존 수집기와 관리자 설정, 검색을 유지한다. 공통 목록 처리는 한 곳에서 수행하고 사이트별로 공개 목록과 게시물 주소를 읽는다.

**Tech Stack** Flask, SQLAlchemy, SQLite, requests, BeautifulSoup, pytest

**Spec** [제품 계약 52절](../../product-contract.md)

## Global Constraints

전용 키 없이 공개된 게시판을 우선한다. 인증서 검증, 요청 제한과 중지 신호를 존중한다. 나라장터 시험 반복 호출 금지. 수집 데이터와 기존 관심·메모를 삭제하지 않는다.

## Review Focus

목록 반복, 고정 글과 날짜 역전, 비어 있는 판독 결과, 다른 기관의 동명 글, 같은 번호의 정정·취소가 검토 대상이다.

### 1. 공통 수집과 설정

- [x] tests/test_notice_feed.py 에 중지·부분 실패·페이지 상한·오래된 고정글·고유 번호 시험을 작성하고 실패를 확인한다.
- [x] crawlers/notice_feed.py 에 Feed, Page, Notice와 NoticeCrawler.crawl(since=None)을 구현한다. scheduler.py 의 등록과 날짜 복구, 설정 켜기·끄기를 연결한다.
- [x] python -m pytest tests/test_notice_feed.py -q 로 재확인한다.

### 2. 공공 게시판과 개별 원문

- [x] 1순위 province_sources, 2·3순위 grant_sources, 4·7순위 enterprise_sources, 5·6·8순위 community_sources와 town_sources 모듈에 대한 파싱 시험을 먼저 만든다.
- [x] 각 모듈의 FEEDS에 공개 목록별 Feed를 등록한다. 실제 목록, 다음 쪽, 게시물 주소와 제목을 대조하고 검증에 실패한 경로는 운영에서 분리한다.
- [x] python -m pytest tests -k "sources or notice_feed" -q 로 검증한다.

### 3. 중복과 운영 반영

- [x] tests/test_collection_dedup.py 등에서 서로 다른 번호의 보존, 동일 입력 두 번 저장, 교차 게시와 정정·취소를 검사하고 재현한 문제를 수정한다.
- [x] 저장 사본에서 수집 결과를 두 번 처리해 신규 0건과 검색을 확인한다. 전체 시험과 변경 검토를 거쳐 운영 자료를 백업한다.
- [x] 이전 서버 종료, 포트 해제, 새 프로세스, HTTP 응답과 코드 반영을 확인한다. 새 경로만 수동 실행하고 수집 기록·실제 검색·중복을 대조한다.
- [x] 기관별 출처·표본과 남은 범위를 보고한다. 기존 미커밋 작업을 섞은 일괄 커밋은 하지 않는다.


## 확인 결과

[기관별 실행과 클릭 표본](../../source-expansion-20261214.md) · [공식 API 검토](../../public-notice-apis-20261214.md)

- 기존 32개, 신규 82개. 새 경로는 각 한 건 이상 직접 원문을 확인했다. 기존 중진공은 공고 행에 첨부파일이 있는 기관 목록으로 표시한다.
- 사본 반복 저장 시 두 번째 신규 0건. 실행 478~482로 선별 수집. 마지막 전체 시험 795개 통과.
- 확인한 결함은 개별 주소 변경, 제목에 붙은 새 글 표시, 개찰일과 제출 기한 혼동, 취소 후 신규 공고, 정상적인 목록 끝을 오류로 처리한 경우다. 재발 시험은 tests/test_legacy_dates.py, tests/test_legacy_boards.py, tests/test_fanfandaero_links.py, tests/test_notice_meaning.py와 tests/test_collection_dedup.py에 있다.
- 아직 자동화되지 않은 부분은 브라우저에서 게시물 내용을 확인하는 점검이다. 운영 수집기는 제한 재시도와 이력 기반 재조회, 부분 실패 기록을 담당한다.
