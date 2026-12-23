"""실서비스를 부르지 않는 나라장터 용역 자료."""
BIZ = '1088197749'
AGENCY = '기후에너지환경부 한강홍수통제소'
CORP = '[1^주계약업체^공동^(주)부린^비공개대표^대한민국^60^(주)부린^비공개전화^1088197749]'
PARTNER = '[2^공동계약업체^공동^동료사^다른대표^대한민국^40^동료사^^1234567890]'
DEMAND = f'[1^1482034^{AGENCY}^국가기관^담당자^전화^팩스]'
URL = 'https://www.g2b.go.kr/link/contract?id=C1'
BASE = 'R26TA02565923'
DETAIL = f'https://www.g2b.go.kr/link/contract?ctrtNo={BASE}&ctrtChgOrd=02'
MIXED = (CORP.replace('^60^', '^54.13^') + PARTNER.replace('^40^', '^11^')
         + '[3^공동계약업체^분담^분담사^^대한민국^0^분담사^^3333333333]'
         + '[4^공동계약업체^혼합방식^혼합사^^대한민국^34.87^혼합사^^4444444444]')


def contract(no='C1', **fields):
    return dict(dict(untyCntrctNo=no, cntrctNm='수위 관측', bsnsDivNm='용역',
                     cntrctCnclsMthdNm='일반경쟁', cntrctCnclsDate='2026-12-16',
                     cntrctPrd='1년', totCntrctAmt='0', thtmCntrctAmt='1,200',
                     ntceNo='N1', reqNo='Q1', cntrctInsttCd='K1', cntrctInsttNm='조달청',
                     cntrctInsttJrsdctnDivNm='국가', pubPrcrmntClsfcNo='10',
                     pubPrcrmntClsfcNm='관측', pubPrcrmntMidClsfcNm='중', pubPrcrmntLrgClsfcNm='대',
                     cmmnCntrctYn='Y', lngtrmCtnuDivNm='단년', cntrctDtlInfoUrl=URL,
                     rgstDt='2026-12-22 10:00:00', chgDt='', corpList=CORP+PARTNER,
                     dminsttList=DEMAND+'[2^A2^서울시^지방자치단체^^^]'), **fields)


def award(no='N1', **fields):
    return dict(dict(bidNtceNo=no, bidNtceOrd='000', bidClsfcNo='1', rbidNo='0',
                     bidNtceNm='수위 관측', bidwinnrNm='주식회사 부린', bidwinnrBizno=BIZ,
                     bidwinnrCeoNm='비공개대표', bidwinnrTelNo='비공개전화', fnlSucsfCorpOfcl='담당자',
                     sucsfbidAmt='1100', sucsfbidRate='91.4', prtcptCnum='5',
                     rlOpengDt='2026-12-12 10:00:00', dminsttCd='1482034', dminsttNm=AGENCY,
                     fnlSucsfDate='2026-12-14', rgstDt='2026-12-18 11:00:00'), **fields)
