# 하이서치 58개 수집처 재검사

2026년 12월 14일 · [수집 기록](https://ht-search.com/logs) · [상세검색](https://ht-search.com/search) · [앞선 114개 경로 점검](notice-paging-20261214.md)

이전 점검에서 합계나 저장 주소만 확인했던 58개 수집 경로를 다시 살폈다. 여기서 ‘처음 본 번호’는 이번에 읽은 앞쪽 목록에 없던 번호다. ‘새로 저장’은 하이서치에 없었던 공고다. 검색 화면에서는 같은 공고의 교차 게시나 취소 여부에 따라 보이는 수가 달라진다.

## 58개 경로에서 실제로 두 번째 쪽이 열렸나

**58곳 모두 두 번째 쪽에서 앞에 없던 공고번호를 확인했다.** 13시 정기 수집과 후속 확인에서 총 200쪽을 비교했다. 두 번째 쪽에서 처음 나온 번호는 경로별 합계 3,289개다. 이 수는 한 기관 내에서 앞에 나온 번호를 제외한 값이다. 다른 기관과의 교차 게시나 기존 저장 공고가 포함된다.

- 496회 정기 수집은 전체 114개 경로 중 112곳이 성공했고 경남도와 화순군은 실패했다. 13,129건을 처리해 2,474건을 새로 저장했다. 오후 1시 전 보완분 966건과 분리해서 계산했다.
- 497회에서 두 곳 모두 두 쪽을 정상 확인했다. 경남도는 13건을 수집하고 [하천관리시스템 유지관리 용역 재공고](https://ht-search.com/tender/210625) 1건을 추가했다. 화순군은 1·2쪽 각 50건을 읽고 수집 기간에 해당하는 50건 모두 기존 자료와 일치했다. 498회에도 화순군 신규 0건을 재확인했다. 경로별 마지막 결과는 114곳 모두 정상이다.
- 경남도는 목록 요청에 오류 400이 왔고, 화순군은 1쪽에서 읽은 공고가 0건이었다. 같은 주소가 이후 정상 응답했다. 최초 오류 화면을 보관하지 않아 기관 내부 원인은 미확정이다. 경남도는 해당 오류가 발생한 쪽을 한 번 더 확인한다. 화순군은 첫 쪽이 완전히 비었거나 빈 목록 양식인 경우에만 한 번 더 확인한다. 안내 화면, 다른 주소로 이동하거나 접근이 제한된 경우에는 추가 요청을 하지 않는다. 다음 빈 목록 오류에는 응답 크기와 쪽 번호 유무도 남긴다.
- 58개 경로 중 30곳은 2쪽에서 새 번호가 나와도 해당 쪽 전체가 정기 수집 기간 밖이었다. 이 경우도 쪽 이동은 검증하고 과거 목록과 별도로 대조했다. 나머지 28곳에서 26곳은 제목·기관·원문 주소·게시일·번호의 저장 대조가 곧바로 일치했다. 부산은 글 번호 80868이 1쪽에서 2쪽으로 이동해 주소의 복귀 쪽만 달랐고, 기업마당은 [동일한 원문이 이미 저장](https://ht-search.com/tender/203380)돼 있었다.

### 별도 확인이 필요했던 6개 경로

| 수집처 | 1쪽 번호 | 2쪽 번호 | 2쪽에서 처음 | 읽은 쪽 | 수집 대상 | 하이서치에서 확인할 표본 |
|---|---:|---:|---:|---:|---:|---|
| 나라장터 용역 | 999 | 999 | 999 | 6 | 5,570 | [R26BK01889469](https://ht-search.com/tender/208488) |
| 나라장터 용역 사전규격 | 999 | 987 | 987 | 2 | 1,986 | [R26BD00314063](https://ht-search.com/tender/199789) |
| 부산광역시 | 10 | 10 | 10 | 10 | 100 | [80868](https://ht-search.com/tender/203558) |
| 클린아이 지방공공기관 입찰 | 10 | 10 | 10 | 10 | 87 | [98742](https://ht-search.com/tender/205004) |
| LH 용역 | 10 | 10 | 10 | 8 | 78 | [2604499-00](https://ht-search.com/tender/207259) |
| 소상공인24 | 50 | 50 | 50 | 2 | 100 | [788](https://ht-search.com/tender/85930) |

- 나라장터 용역은 수집 중 발표 총수가 5,569에서 5,570으로 바뀌었다. 999건씩 5쪽과 마지막 575건을 합한 서로 다른 번호·차수 수가 최종 총수와 맞았다. 사전규격도 999건과 987건의 합이 최종 총수와 맞았다. 두 표본은 수집 응답과 하이서치의 번호·제목·기관·원문·게시일을 대조했다. 공식 상세 주소에 해당 번호가 들어 있고 브라우저에서 제목이 일치했다. 브라우저의 일반 텍스트에서는 번호와 기관을 따로 확인하지 못했다. 시험용 API 재호출은 하지 않았다.
- 부산과 클린아이는 실제 정기 수집의 쪽별 번호와 저장값을 확인하고, 표본의 제목·게시일은 보관한 공식 상세 응답과 대조했다. 클린아이는 100개 번호 중 13개가 기간 밖이었다. 클린아이의 첨부 호출 제한과 부산의 일부 상세 응답 지연은 남아 있다.
- LH와 K-Startup은 13시 동일 자료 재수집에서 각각 추가 0건이었다. 매회 LH 신규 상세는 최대 10건으로 제한하며 확인된 건의 게시일을 재사용한다. 한도에 도달하면 다음 쪽 미확인을 표시한다.

## 얼마나 더 찾았나

| 대상 | 조치 | 새로 저장 |
|---|---|---:|
| K-Startup | 마지막 6쪽까지 서로 다른 89건을 확인했다. 기존 15건은 유지했다. | 74 |
| 한국토지주택공사 용역 | 1~7쪽 10건씩과 마지막 8쪽 8건을 확인했다. 기존 10건은 유지했다. | 68 |
| 33개 게시판 과거 누락분 | 실제 둘째 쪽에서 수집해 둔 11월 23일~12월 10일 게시물 851건을 대조했다. 27건은 이미 있었다. | 824 |
| **오후 1시 정기 실행 전 합계** | 하이서치 저장 공고가 177,566건에서 178,532건으로 늘었다. | **966** |

- 824건은 일반 755건, 변경 39건, 재공고 17건, 결과 10건, 취소 3건이다. 기존 복구 한도인 21일 안에서 한 번 보완했다. 이 중 823건은 목록에 마감일이 표시되지 않아 별도 확인이 필요하다. 전체 966건이 현재 신청 가능한 사업 수를 뜻하지 않는다.
- 하이서치에서 [LH 경기북부 김포권 용역](https://ht-search.com/tender/207259)과 [K-Startup의 둘째 쪽 표본](https://ht-search.com/tender/207185)을 열어 원문 연결 주소를 확인했다. LH의 둘째 쪽 10건은 12월 9~10일 게시, 12월 15일~내년 1월 27일 마감이었다. 게시일만 따져 이전에 누락됐다.
- 소상공인24는 같은 번호와 공식 주소에서 제목이 바뀐 12건, 접수 시작일이 바뀐 6건을 확인했다. 1건이 겹쳐 17건이다. 두 쪽 100건 모두 저장된 번호·주소·제목·접수 날짜가 원자료와 일치했다. [수정 공고 표본](https://ht-search.com/tender/80387)
- LH 공고와 제목이 같은 163건을 검색 화면의 중복 기준에 넣었다. 같은 기관과 마감일의 알리오 공고 14건을 LH와 한 건씩 표시하고, 입찰 이전 단계인 사전규격 71건은 별도 이력으로 유지했다. 서로 다른 공고번호를 제목만으로 지우지 않았다.
- 전국테크노파크와 충남테크노파크가 공유한 스마트공장 원문은 공고번호와 차수까지 같아 추가 등록을 막았다. 전국테크노파크의 경남 공고 11135는 잘못된 접근 화면으로 연결됐다. 같은 날·같은 사업명의 11137이 정상 연결되는 [경남 원문 3871](https://www.gntp.or.kr/biz/applyInfoN/3871)을 확인해 [기존 공고](https://ht-search.com/tender/203404)를 유지하고 잘못된 주소는 보완 대상에서 뺐다. 기관의 잘못된 외부 링크 자체는 바뀌지 않았다.

## 원문과 첨부 점검

운영 자료를 보완하기 직전의 원문 오류 16건 중 4건은 같은 공고임을 확인했다. 경북도 [지역성별영향평가기관 공모](https://ht-search.com/tender/132742)와 [도보](https://ht-search.com/tender/133480)는 이전 번호가 새 원문에도 남아 있어 주소를 복원했다. 강원도와 고용노동부에서 각각 1건도 대조했다. 전북 2건은 이후 원래 주소가 다시 열려 제목을 확인했다. 한국산업인력공단의 빈 화면 2건, 한국지능정보사회진흥원의 원문 없음 1건, 중소벤처24의 개별 게시물 번호가 없는 화면 1건은 확인 성공으로 세지 않고 따로 구분했다.

처음에 확인이 필요했던 첨부 중 32건을 다시 읽었다. PDF는 한 쪽을 읽은 뒤 사용한 메모리를 바로 비워 진주교육청 19쪽 표본에서 최대 사용량이 약 260MB에서 64.7MB로 줄었다. 기관과 공고번호·연도가 다르면 제목이 비슷해도 첨부의 마감일을 가져오지 않는다. 첨부에서 8건, 경북테크노파크 원문에서 5건의 마감 날짜를 새로 확인했고, 날짜만 있던 1건은 시각까지 보완했다.

| 13시 14분 기준 | 수량 | 처리 |
|---|---:|---|
| 원문 오류 | 6 | 고용노동부 2건, 부산광역시 2건, 경상북도 1건, 경북테크노파크 1건 |
| 첨부 확인 | 118 | 제목·번호 충돌, 글자를 읽을 수 없는 문서, 응답 지연 등. 원문 목록 자체가 없다는 뜻은 아니다. |
| 제한·대기 | 87 | 클린아이 지방공공기관 입찰공고 59건, 부산광역시 28건 |
| 원문 순차 대기 | 6,470 | 새로 들어온 글과 이전 대기분을 포함한다. 15분마다 기관을 바꿔 회차당 최대 24건까지 확인한다. |

- 경북도 옛 글은 해당 날짜의 게시판에 같은 공고가 없어 보류했다. 경북테크노파크는 옛 번호 11801과 같은 제목의 후보 11808이 달라 변경하지 않았다. 제목만 같다는 이유로 연결하면 다른 공고의 날짜를 넣을 수 있다.
- 고용노동부와 부산시의 일시 장애는 45분 뒤 재확인한다. 재확인도 실패하면 최소 하루가 지나고 같은 기관·도메인의 다른 원문이 정상으로 확인될 때 한 번만 더 점검한다. 허용되지 않은 주소·권한 및 제목 불일치에는 적용하지 않는다.
- 첨부 호출 제한이 발생하면 해당 기관의 원문·첨부 자동 점검은 최소 하루 쉰다. 공식 목록 자체의 수집 상태와 따로 표시한다. 자동으로 풀 수 없는 경우에는 확인 필요 상태를 유지한다.

## 일반 게시판 52개

12월 14일 12시 31~33분에 51개 게시판의 실제 두 쪽을 읽었다. 전북은 이날 오전에 따로 보관한 두 쪽의 실제 응답을 사용했다. 그 뒤 2쪽에서 각각 한 건 이상을 골라 공식 원문 제목을 대조했다. 50곳은 공개 원문을 이번에 읽었고 전북과 전국 테크노파크의 대구 공고는 보관한 원문을 대조했다. 본문에 게시일이 별도로 보이지 않는 4곳은 목록 날짜를 썼다. 표본 대조이므로 모든 공고의 마감일과 첨부가 확인됐다는 의미는 아니다.

- 목록에 표시된 1쪽 1,245행과 2쪽 1,240행을 비교했다. 한 쪽 안의 반복과 두 쪽에 모두 나온 글을 빼면 1쪽 1,235개, 2쪽에서 처음 본 번호 1,223개다. 50개 게시판은 두 쪽이 겹치지 않았다. 포항테크노파크와 부산교육청의 겹친 글은 한 번만 셌다.
- 1쪽 번호 1,235개 중 1,217개는 해당 기관 번호로 저장됐고 18개는 같은 원문으로 연결됐다. 둘째 쪽에서 처음 본 번호 1,223개 중 1,062개는 기관 번호로 저장됐고 18개는 같은 사업의 다른 출처에서 찾았다. 143개는 기준일보다 오래돼 이번 보완에서 제외했다.
- 표의 ‘1쪽’과 ‘2쪽’은 쪽 안에서 중복을 뺀 번호 수다. ‘처음’은 2쪽에서 처음 본 번호 수다. ‘저장’과 ‘공유’, ‘기간 밖’은 이 번호의 처리 결과다. ‘복구’는 ‘저장’ 중 이번에 과거 누락분으로 추가한 건수다. ‘원문’은 기관 사이트로, 숫자는 하이서치에 저장한 상세 화면으로 연결된다. 하이서치 열람에는 로그인이 필요하다.

| 수집처 | 1쪽 | 2쪽 | 겹침 | 처음 | 저장 | 공유 | 기간 밖 | 복구 | 원문 및 저장 표본 | 특이 사항 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| K-Startup (kstartup) | 15 | 15 | 0 | 15 | 15 | 0 | 0 | 0 | [확인](https://www.k-startup.go.kr/web/contents/bizpbanc-ongoing.do?schM=view&pbancSn=179963) [207185](https://ht-search.com/tender/207185) | 게시일은 목록 기준 |
| 가평군 (gapyeong) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 0 | [확인](https://www.gp.go.kr/portal/selectGosiData.do?not_ancmt_mgt_no=57848&key=2148&not_ancmt_se_code=01) [205867](https://ht-search.com/tender/205867) | — |
| 강원특별자치도 (gangwon_notice) | 15 | 15 | 0 | 15 | 15 | 0 | 0 | 12 | [확인](https://state.gwd.go.kr/portal/bulletin/notification?articleSeq=273680) [204655](https://ht-search.com/tender/204655) | — |
| 강원특별자치도경제진흥원 (gwep) | 15 | 15 | 0 | 15 | 1 | 0 | 14 | 0 | [확인](https://www.gwep.or.kr/bbs/board.php?bo_table=gw_sub21&wr_id=3880) [204903](https://ht-search.com/tender/204903) | — |
| 경기도 (gg_notice) | 20 | 20 | 0 | 20 | 20 | 0 | 0 | 5 | [확인](https://www.gg.go.kr/bbs/boardView.do?bIdx=281156733&bsIdx=469&menuId=1547) [204467](https://ht-search.com/tender/204467) | — |
| 과천시 (gccity_eminwon) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 8 | [확인](https://www.gccity.go.kr/portal/saeol/gosi/view.do?notAncmtMgtNo=33259&mId=0301040000) [206792](https://ht-search.com/tender/206792) | — |
| 구미시 (gumi_eminwon) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 0 | [확인](https://www.gumi.go.kr/portal/saeol/gosi/view.do?notAncmtMgtNo=75293&mid=0401040000) [206724](https://ht-search.com/tender/206724) | — |
| 국가평생교육진흥원 공지사항 (nile_notice) | 10 | 10 | 0 | 10 | 0 | 0 | 10 | 0 | [확인](https://www.nile.or.kr/usr/wap/detail.do?app=11626&seq=2205792&lang=ko) 기간 밖 | — |
| 기업마당 (bizinfo) | 15 | 15 | 0 | 15 | 0 | 15 | 0 | 0 | [확인](https://www.bizinfo.go.kr/sii/siia/selectSIIA200Detail.do?pblancId=PBLN_000000000128344) [203380](https://ht-search.com/tender/203380) | — |
| 대전 동구 (donggu_eminwon) | 50 | 50 | 0 | 50 | 50 | 0 | 0 | 48 | [확인](https://eminwon.donggu.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=53184&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [206178](https://ht-search.com/tender/206178) | — |
| 대전광역시 고시 (daejeon_gosi) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 10 | [확인](https://www.daejeon.go.kr/drh/drhGosiView.do?gosigbn=N&sno=57776&menuSeq=1907) [207382](https://ht-search.com/tender/207382) | — |
| 대전광역시 공고 (daejeon_notice) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 8 | [확인](https://www.daejeon.go.kr/drh/drhGosiView.do?gosigbn=A&sno=57858&menuSeq=1908) [204491](https://ht-search.com/tender/204491) | — |
| 대전일자리경제진흥원 (djbea) | 10 | 5 | 0 | 5 | 5 | 0 | 0 | 0 | [확인](https://www.djbea.or.kr/mps/bizTskPbnc/view?menuKey=TOfnnvp207&tsk_pbnc_id=2026-0105) [204944](https://ht-search.com/tender/204944) | — |
| 보령시 (brcn_eminwon) | 50 | 50 | 0 | 50 | 50 | 0 | 0 | 48 | [확인](https://eminwon.brcn.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=58023&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [206402](https://ht-search.com/tender/206402) | — |
| 부산 기장군 (gijang_eminwon) | 50 | 50 | 0 | 50 | 50 | 0 | 0 | 49 | [확인](https://eminwon.gijang.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=53438&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [206079](https://ht-search.com/tender/206079) | — |
| 부산 서구 (bsseogu_eminwon) | 50 | 50 | 0 | 50 | 48 | 0 | 2 | 48 | [확인](https://eminwon.bsseogu.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=37302&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [207497](https://ht-search.com/tender/207497) | — |
| 부산광역시교육청 공고 (pen_board) | 13 | 13 | 4 | 9 | 9 | 0 | 0 | 9 | [확인](https://www.pen.go.kr/main/na/ntt/selectNttInfo.do?bbsId=2342&mi=30361&nttSn=1185652) [207545](https://ht-search.com/tender/207545) | 두 쪽에 공통 번호 4개 |
| 서울 마포구 (mapo_eminwon) | 50 | 50 | 0 | 50 | 38 | 0 | 12 | 38 | [확인](https://eminwon.mapo.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=21636&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [207554](https://ht-search.com/tender/207554) | — |
| 서울 서초구 (seocho_eminwon) | 50 | 50 | 0 | 50 | 50 | 0 | 0 | 48 | [확인](https://eminwon.seocho.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=46983&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [206892](https://ht-search.com/tender/206892) | — |
| 서울 영등포구 (ydp_eminwon) | 50 | 50 | 0 | 50 | 50 | 0 | 0 | 50 | [확인](https://eminwon.ydp.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=40413&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [207640](https://ht-search.com/tender/207640) | — |
| 서울 중랑구 (jungnang_eminwon) | 50 | 50 | 0 | 50 | 46 | 0 | 4 | 45 | [확인](https://eminwon.jungnang.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=16573&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [206843](https://ht-search.com/tender/206843) | — |
| 서울특별시 금천구 (geumcheon) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 9 | [확인](https://www.geumcheon.go.kr/portal/tblSeolGosiDetailView.do?notAncmtMgtNo=40258&key=294) [205847](https://ht-search.com/tender/205847) | — |
| 세종특별자치시 고시 (sejong_gosi) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 10 | [확인](https://www.sejong.go.kr/prog/publicNotice/kor/sub02_030302/C1_2/view.do?not_ancmt_mgt_no=72972) [207744](https://ht-search.com/tender/207744) | — |
| 세종특별자치시 일반공고 (sejong_notice) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 0 | [확인](https://www.sejong.go.kr/prog/publicNotice/kor/sub02_030301/C1_1/view.do?not_ancmt_mgt_no=73050) [204575](https://ht-search.com/tender/204575) | — |
| 세종특별자치시 입찰공고 (sejong_bid) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 9 | [확인](https://www.sejong.go.kr/prog/publicNotice/kor/sub02_0302/C2/view.do?not_ancmt_mgt_no=73016) [204712](https://ht-search.com/tender/204712) | — |
| 수원시 (suwon) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 0 | [확인](https://www.suwon.go.kr/web/saeallOfr/BD_ofrView.do?notAncmtMgtNo=159415) [205770](https://ht-search.com/tender/205770) | — |
| 안동시 (andong_eminwon) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 0 | [확인](https://www.andong.go.kr/portal/saeol/gosi/view.do?notAncmtMgtNo=65986&isLinkage=Y&mId=0401020100) [206762](https://ht-search.com/tender/206762) | — |
| 양주시 (yangju) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 0 | [확인](https://www.yangju.go.kr/www/selectEminwonView.do?not_ancmt_mgt_no=69000&key=4075) [205719](https://ht-search.com/tender/205719) | — |
| 연천군 (yeoncheon) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 8 | [확인](https://www.yeoncheon.go.kr/www/selectGosiData.do?not_ancmt_mgt_no=42227&key=3393&not_ancmt_se_code=01) [205856](https://ht-search.com/tender/205856) | — |
| 오산시 (osan_eminwon) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 7 | [확인](https://www.osan.go.kr/portal/saeol/gosi/view.do?notAncmtMgtNo=53421&mId=0302010000) [207771](https://ht-search.com/tender/207771) | — |
| 완주군 (wanju_eminwon) | 50 | 50 | 0 | 50 | 50 | 0 | 0 | 50 | [확인](https://eminwon.wanju.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=45266&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [207778](https://ht-search.com/tender/207778) | — |
| 용인시 (yongin_eminwon) | 50 | 50 | 0 | 50 | 50 | 0 | 0 | 19 | [확인](https://eminwon.yongin.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=150345&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [206223](https://ht-search.com/tender/206223) | — |
| 인천 계양구 (gyeyang_eminwon) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 0 | [확인](https://www.gyeyang.go.kr/open_content/main/eminwon/announce/eminwonDetail.do?seq=55528) [206564](https://ht-search.com/tender/206564) | — |
| 인천광역시 (incheon_notice) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 0 | [확인](https://www.incheon.go.kr/IC010307/view?sno=69037&gosigbn=A) [204503](https://ht-search.com/tender/204503) | — |
| 임실군 (imsil_eminwon) | 50 | 50 | 0 | 50 | 15 | 0 | 35 | 15 | [확인](https://eminwon.imsil.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=33526&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [207847](https://ht-search.com/tender/207847) | — |
| 전국 테크노파크 사업공고 (ktpa) | 10 | 10 | 0 | 10 | 7 | 3 | 0 | 7 | [보관](https://dgtp.or.kr/bbs/BoardControllView.do?bbsId=BBSMSTR_000000000003&nttId=15905) [206894](https://ht-search.com/tender/206894) | 대구 원문 확인. 경남 옛 링크 별도 대조 |
| 전남광주통합특별시 (jngj_notice) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 0 | [확인](https://sido.jeonnam.go.kr/citynet/jsp/sap/SAPGosiBizProcess.do?command=searchDetail&flag=gosiGL&svp=Y&sido=&sno=48882&gosiGbn=A) [204613](https://ht-search.com/tender/204613) | — |
| 전북특별자치도 (jeonbuk_notice) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 5 | [보관](https://www.jeonbuk.go.kr/board/view.jeonbuk?boardId=BBS_0000129&menuCd=DOM_000000102002003001&dataSid=674650) [204740](https://ht-search.com/tender/204740) | 오늘 보관한 목록과 원문 · 게시일은 목록 기준 |
| 정선군 (jeongseon_eminwon) | 50 | 50 | 0 | 50 | 30 | 0 | 20 | 29 | [확인](https://eminwon.jeongseon.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=39435&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [206303](https://ht-search.com/tender/206303) | — |
| 제주시 (jejusi_eminwon) | 50 | 50 | 0 | 50 | 50 | 0 | 0 | 50 | [확인](https://eminwon.jejusi.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=110543&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [207903](https://ht-search.com/tender/207903) | — |
| 제주특별자치도 (jeju_notice) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 0 | [확인](https://www.jeju.go.kr/news/news/law/jeju2.htm#A_68727) [204771](https://ht-search.com/tender/204771) | 게시일은 목록 기준 |
| 진천군 (jincheon_eminwon) | 50 | 50 | 0 | 50 | 50 | 0 | 0 | 49 | [확인](https://eminwon.jincheon.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=46907&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [206353](https://ht-search.com/tender/206353) | — |
| 창원시 (changwon_eminwon) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 0 | [확인](https://www.changwon.go.kr/cwportal/10310/10438/10439.web?amode=view&not_ancmt_mgt_no=214952&section=gosi) [206583](https://ht-search.com/tender/206583) | — |
| 충남테크노파크 입찰공고 (ctp_bid) | 10 | 10 | 0 | 10 | 0 | 0 | 10 | 0 | [확인](https://www.ctp.or.kr/community/biddetail.do?seq=2709630) 기간 밖 | — |
| 충청남도 (chungnam_notice) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 1 | [확인](https://www.chungnam.go.kr/cnportal/province/province/view.do?nttId=2187726&menuNo=500487) [204721](https://ht-search.com/tender/204721) | — |
| 충청북도 (chungbuk_notice) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 0 | [확인](https://www.chungbuk.go.kr/www/selectGosiPblancView.do?key=422&no=69919) [204668](https://ht-search.com/tender/204668) | — |
| 포항테크노파크 (ptp) | 12 | 20 | 11 | 9 | 1 | 0 | 8 | 1 | [확인](https://www.ptp.or.kr/main/board/view.do?menu_idx=116&manage_idx=15&board_idx=8243) [208003](https://ht-search.com/tender/208003) | 고정 공지 11개 |
| 한국문화예술위원회 공지사항 (arko_notice) | 10 | 10 | 0 | 10 | 0 | 0 | 10 | 0 | [확인](https://www.arko.or.kr/board/view/4053?cid=1811396) 기간 밖 | — |
| 한국수자원공사 전자조달 입찰공고 (kwater_bid) | 50 | 50 | 0 | 50 | 50 | 0 | 0 | 48 | [확인](https://ebid.kwater.or.kr/wq/index.do?w2xPath=/ui/index.xml&view=/bidpblanc/bidpblancsttus/BIDBD32000002.xml&tndrPbanno=B5202604318) [205308](https://ht-search.com/tender/205308) | 게시일은 목록 기준 |
| 홍천군 (hongcheon) | 10 | 10 | 0 | 10 | 10 | 0 | 0 | 1 | [확인](https://www.hongcheon.go.kr/www/selectEminwonView.do?not_ancmt_mgt_no=56392&key=278) [205829](https://ht-search.com/tender/205829) | — |
| 화순군 (hwasun_eminwon) | 50 | 50 | 0 | 50 | 32 | 0 | 18 | 31 | [확인](https://eminwon.hwasun.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=39651&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [206553](https://ht-search.com/tender/206553) | — |
| 화천군 (ihc_eminwon) | 50 | 50 | 0 | 50 | 50 | 0 | 0 | 49 | [확인](https://eminwon.ihc.go.kr/emwp/gov/mogaha/ntis/web/ofr/action/OfrAction.do?context=NTIS&jndinm=OfrNotAncmtEJB&method=selectOfrNotAncmt&methodnm=selectOfrNotAncmtRegst&not_ancmt_mgt_no=34456&homepage_pbs_yn=Y&subCheck=Y&not_ancmt_se_code=01%2C02%2C03%2C04%2C05) [206129](https://ht-search.com/tender/206129) | — |

## 점검 결과를 읽는 방법

1. [수집 기록](https://ht-search.com/logs)에서 실행 기록을 연다. 정상인 기관은 ‘자료를 읽은 수집처’를 펼치면 보인다.
2. ‘쪽별 공고 비교’를 펼쳐 첫 쪽과 뒤쪽에서 처음 나온 번호 수, 반복, 판독 실패, 기간 밖 행을 확인한다. 예전 기록에 쪽별 수치가 없으면 합계로 추정해 채우지 않는다.
3. 목록에서 읽은 공고 수와 원문·첨부를 대조한 공고 수는 다르다. 마감일이 없거나 수정·취소가 의심되면 하이서치의 원문 링크에서 최신 공고문을 확인한다.

## 개발 및 인수인계

- `AGENTS.md`에 두 쪽 이상 공고번호 비교, 중간·마지막 경계, 상세 원문과 저장 대조, 재입력 중복·관심·메모 검증을 추가했다. [운영 기준](product-contract.md) 제54절도 함께 변경했다.
- `python tools/check_notice_pages.py`는 별도 외부 요청 없이 공공 게시판 82개 경로의 최근 기록을 확인한다. `--recheck bizinfo kstartup`처럼 경로를 지정하면 기록이 있더라도 해당 공개 게시판의 첫 두 쪽만 직접 대조한다. 별도 호출 제한 경로는 제외한다. 나라장터의 쪽별 수치는 운영 요청에서만 얻는다.
- 운영 자료는 변경 전 사본에 먼저 적용했다. 851건을 다시 넣어 신규 0건을 검증했다. 관심공고 45건과 메모 120건은 내용까지 유지했다. 번호별 목록은 운영 서버의 `data/backup/notice-recovered-58-20261214.json`, 변경 전 사본은 `data/backup/before-58-20261214.db`에 보관했다.
- 최종 자동 시험 1,286건 통과, 경고 737건. 경고는 사용 중인 라이브러리 조합과 향후 지원 종료 예정인 호출 관련이다. 자바스크립트 문법과 변경 파일 공백 검사도 통과했다. 브라우저에서 폭 390픽셀의 수집 기록을 열어 가로 넘침이 없고 K-Startup 6쪽 비교가 보이는지 확인했다.
