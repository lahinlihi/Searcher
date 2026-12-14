"""첨부 요청, 가격입찰 단계 분리와 한 건 조회의 실패 조건을 검증한다."""
from datetime import datetime
import json
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock

from bs4 import BeautifulSoup
import pytest
import requests

from notice_agencies import cleaneye_file, jeju_detail, jejutp_detail, kwater_detail
from notice_documents import extract_evidence
from notice_origin import OriginError


_CE = 'https://www.cleaneye.go.kr/user/bidInfoDetail.do?num=98731'
_KW = ('https://ebid.kwater.or.kr/wq/index.do?w2xPath=/ui/index.xml'
       '&view=/bidpblanc/bidpblancsttus/BIDBD32000002.xml&tndrPbanno=B1202604364')
_FILE = ("javascript:fn_FileDown('20261214780246200_007011_2014000008.pdf',"
         "'(붙임) 공고문(운반 처리 용역).pdf','anynotice|biddingInfo|2026|12|','입찰정보');")


def anchor(href):
    tag = BeautifulSoup('<a>첨부파일</a>', 'html.parser').a
    tag['href'] = href
    return tag


def test_cleaneye_uses_the_public_document_link():
    link, label = cleaneye_file(_CE, anchor(_FILE))
    parts = urlsplit(link)
    assert (parts.scheme, parts.netloc, parts.path) == (
        'https', 'www.cleaneye.go.kr', '/file/FileDownload.do')
    assert label == '(붙임) 공고문(운반 처리 용역).pdf'
    assert parse_qs(parts.query) == {
        'UPLOAD_FILENAME': ['20261214780246200_007011_2014000008.pdf'],
        'ORIGINAL_FILENAME': [label],
        'FILE_PATH': ['anynotice|biddingInfo|2026|12|']}


@pytest.mark.parametrize('ext', ['.hwp.pdf', '.hwpx.pdf', '.xlsx.pdf'])
def test_cleaneye_converted_pdf_on_bid_board(ext):
    href = _FILE.replace('.pdf', ext).replace('입찰정보', '고시 및 공고')
    link, label = cleaneye_file(_CE, anchor(href))
    assert label.endswith(ext)
    assert parse_qs(urlsplit(link).query)['UPLOAD_FILENAME'][0].endswith(ext)


@pytest.mark.parametrize('url,href', [
    (_CE.replace('cleaneye', 'another'), _FILE),
    (_CE.replace('bidInfoDetail', 'other'), _FILE),
    (_CE, _FILE.replace('biddingInfo', 'wrong')),
    (_CE, _FILE.replace('20261214', '../../20261214')),
    (_CE, _FILE.replace('공고문', '../공고문')),
    (_CE, _FILE.replace('용역).pdf', '용역).hwp')),
    (_CE, _FILE + 'extra()'),
    (_CE, _FILE.replace('.pdf', '.exe')),
])
def test_other_files_are_not_requested(url, href):
    assert cleaneye_file(url, anchor(href)) is None


def stage(group='가격입찰', name='가격입찰서제출', end='202612181000'):
    return {'prgsDivKndnm': group, 'prgsDivNm': name, 'closDt': end, 'strtDt': '202612111500'}


def kwater_client(rows, title='관급 자재 구매', number='B1202604364'):
    payload = {'message': {'code': 'success'}, 'data': {
        'tndrPblanc': {'tndrPbanno': number, 'tndrPblancNm': title, 'tndrPblancDe': '20261211'},
        'tndrPrgsOrdrList': rows}}
    client = Mock()
    response = client.post.return_value
    response.status_code = 200
    response.headers = {}
    response.iter_content.return_value = [json.dumps(payload).encode()]
    return client


def test_kwater_only_uses_price_submission_stage():
    client = kwater_client([
        stage('입찰공고', '입찰공고', '202612281800'), stage(),
        stage('서류제출', '서류제출', '202612241700'), stage('예가추첨', '추첨', '202612181120')])
    result = kwater_detail(_KW, '관급자재 구매', client)
    assert result['match'] and result['files'] == []
    assert extract_evidence(result['text'])['deadline'] == datetime(2026, 12, 18, 10)
    assert client.post.call_count == 1
    args = client.post.call_args
    assert args.args == ('https://ebid.kwater.or.kr/bidpblanc/bidpblancsttus/selectBidPblancDtl.do',)
    assert args.kwargs['json'] == {'dmaSearchData': {'tndrPbanno': 'B1202604364', 'imtPblancYn': 'N'}}
    assert not args.kwargs['allow_redirects']
    client.post.return_value.close.assert_called_once()


@pytest.mark.parametrize('rows', [
    [], [stage('참가신청', '참가신청마감')], [stage(), stage(end='202612191000')],
    [stage(end='20261218120')], [stage(end='202612191260')], [stage(end='202612111000')]])
def test_kwater_does_not_infer_missing_or_ambiguous_deadline(rows):
    result = kwater_detail(_KW, '관급자재 구매', kwater_client(rows))
    assert result['match'] and not extract_evidence(result['text'])


@pytest.mark.parametrize('number,title', [('B1202604365', '관급자재 구매'), ('B1202604364', '다른 사업')])
def test_kwater_requires_both_id_and_title(number, title):
    result = kwater_detail(_KW, '관급자재 구매', kwater_client([stage()], title, number))
    assert not result['match'] and not result['text']


def test_kwater_rejects_unknown_urls_before_calling():
    client = Mock()
    with pytest.raises(OriginError):
        kwater_detail(_KW + '&tndrPbanno=2', '관급자재 구매', client)
    client.post.assert_not_called()


@pytest.mark.parametrize('status', [302, 403, 429, 503])
def test_kwater_does_not_repeat_failed_request(status):
    client = kwater_client([stage()])
    client.post.return_value.status_code = status
    with pytest.raises(OriginError, match=str(status)):
        kwater_detail(_KW, '관급자재 구매', client)
    assert client.post.call_count == 1
    client.post.return_value.close.assert_called_once()


def test_kwater_unreadable_or_oversized_response():
    client = kwater_client([stage()])
    client.post.return_value.iter_content.return_value = [b'x' * 2_500_001]
    with pytest.raises(OriginError):
        kwater_detail(_KW, '관급자재 구매', client)
    client.post.side_effect = requests.Timeout('response value')
    with pytest.raises(OriginError) as error:
        kwater_detail(_KW, '관급자재 구매', client)
    assert 'response value' not in str(error.value)


_JEJU = 'https://www.jeju.go.kr/news/news/law/jeju2.htm#A_68746'


def jeju_client(**kwargs):
    client = Mock()
    response = client.get.return_value
    response.status_code = 200
    response.headers = {}
    item = dict(gb='공고', no=None, gosiNo='2026-3823', title='제주문학관 모집',
                content='<p>접수 마감 2026.12.20. 16:00</p><script>제출 마감 2026.12.25</script>')
    response.iter_content.return_value = [json.dumps({'gosi': item | kwargs}).encode()]
    return client


def test_jeju_uses_one_public_view_and_matches_notice_number():
    client = jeju_client(gosiFiles=[{'fname': '공고문.hwp'}])
    page = jeju_detail(_JEJU, '제주문학관 모집', client, notice_number='2026-3823')
    assert page['match'] and page['files'] == []
    assert '2026.12.25' not in page['text']
    assert extract_evidence(page['text'])['deadline'] == datetime(2026, 12, 20, 16)
    assert client.get.call_count == 1
    assert client.get.call_args.args == ('https://www.jeju.go.kr/tool/sido/api.jsp?act=view&gb=A&no=68746',)


@pytest.mark.parametrize('overrides', [
    {'gb': '고시'}, {'title': '다른 모집'}, {'gosiNo': '2026-3824'}, {'no': 68747}])
def test_jeju_mismatch_is_not_used(overrides):
    page = jeju_detail(_JEJU, '제주문학관 모집', jeju_client(**overrides), notice_number='2026-3823')
    assert not page['match'] and not page['text'] and not page['files']


def test_jeju_no_id_or_ambiguous_url():
    assert not jeju_detail(_JEJU, '제주문학관 모집', jeju_client())['match']
    client = Mock()
    with pytest.raises(OriginError):
        jeju_detail(_JEJU + '&no=23', '제주문학관 모집', client)
    client.get.assert_not_called()


_JTP_ID = '72420930e7b04aba8585515a6c52ce38'
_JTP = 'https://www.jejutp.or.kr/board/business/detail/' + _JTP_ID


def jtp_client(**overrides):
    client = jeju_client()
    data = dict(annoId=_JTP_ID, annoName='제주 AI&amp;middot;빅데이터 개발 챌린지',
                receiptSDate='2026-10-26', receiptEDate='2026-11-20',
                receiptEHour='18', receiptEMinute='00', annoContents='&amp;lt;br&amp;gt;')
    client.get.return_value.iter_content.return_value = [json.dumps({'anno': data | overrides}).encode()]
    return client


def test_jejutp_only_reads_same_id_and_actual_receipt_date():
    client = jtp_client()
    item = jejutp_detail(_JTP, '제주 AI·빅데이터 개발 챌린지', client)
    assert item['match'] and item['files'] == []
    assert extract_evidence(item['text'])['deadline'] == datetime(2026, 11, 20, 18)
    assert client.get.call_count == 1
    assert client.get.call_args.args == (_JTP.replace('detail/', 'detail/json/'),)
    assert client.get.call_args.kwargs['headers']['Content-Type'] == 'application/json'
    assert client.get.call_args.kwargs['headers']['Referer'] == _JTP


@pytest.mark.parametrize('overrides', [{'annoId': '0' * 32}, {'annoName': '수정 공고'}])
def test_jejutp_disallows_a_different_id_or_title(overrides):
    item = jejutp_detail(_JTP, '제주 AI·빅데이터 개발 챌린지', jtp_client(**overrides))
    assert not item['match'] and not item['text']


def test_jejutp_bad_time_or_ambiguous_url():
    item = jejutp_detail(_JTP, '제주 AI·빅데이터 개발 챌린지', jtp_client(receiptEHour='26'))
    assert item['match'] and not item['text']
    client = jtp_client()
    with pytest.raises(OriginError):
        jejutp_detail(_JTP + '?id=22', '제주 AI·빅데이터 개발 챌린지', client)
    client.get.assert_not_called()


@pytest.mark.parametrize('status', [302, 403, 429])
def test_jejutp_never_repeats_redirects_or_restrictions(status):
    client = jtp_client()
    client.get.return_value.status_code = status
    client.get.return_value.headers = {'Location': '/board/business/'}
    with pytest.raises(OriginError):
        jejutp_detail(_JTP, '제주 AI·빅데이터 개발 챌린지', client)
    assert client.get.call_count == 1
