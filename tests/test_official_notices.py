"""모든 공식 API 요청을 가짜 응답으로 격리한다."""
import json
import sqlite3
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from crawlers import official_notices as api


@pytest.fixture(autouse=True)
def transport(monkeypatch):
    for source in ('KSTARTUP', 'LH'):
        for suffix in ('ENABLED', 'KEY'):
            monkeypatch.delenv(f'HIGHSEARCH_{source}_API_{suffix}', raising=False)
    get = Mock()
    monkeypatch.setattr(api.requests, 'get', get)
    return get


def enable(monkeypatch, source):
    monkeypatch.setenv(f'HIGHSEARCH_{source}_API_ENABLED', '1')
    monkeypatch.setenv(f'HIGHSEARCH_{source}_API_KEY', 'fake/token+%')


def response(data, status=200):
    if isinstance(data, dict):
        data = json.dumps(data)
    return SimpleNamespace(content=data.encode(), status_code=status)


def krow(i, title='AI 지원', deadline='20261231'):
    return dict(pbanc_sn=i, biz_pbanc_nm=title, pbanc_rcpt_end_dt=deadline)


def lh_page(items, code='00'):
    rows = ''.join(
        f'<item><bidNum>2604501</bidNum><bidDegree>{rev}</bidDegree>'
        f'<bidnmKor>{title}</bidnmKor><tndrdocAcptEndDtm>202612221000</tndrdocAcptEndDtm>'
        '<openDtm>202612221100</openDtm></item>' for rev, title in items)
    return f'<response><header><resultCode>{code}</resultCode></header><body>{rows}</body></response>'


def test_opt_in_and_distinct_credentials(monkeypatch, transport):
    monkeypatch.setenv('HIGHSEARCH_LH_API_ENABLED', '1')
    monkeypatch.setenv('HIGHSEARCH_KSTARTUP_API_KEY', 'other-secret')
    assert api.compare_official('kstartup', [])['status'] == 'disabled'
    assert api.compare_official('lh_service', [])['status'] == 'missing_key'
    assert api.official_status() == {
        'lh_service': {'enabled': True, 'configured': False},
        'kstartup': {'enabled': False, 'configured': True}}
    transport.assert_not_called()


def test_lh_match_by_number_and_revision_not_title(monkeypatch, transport):
    enable(monkeypatch, 'LH')
    transport.return_value = response(lh_page([(0, '위탁 용역'), (1, '위탁 용역'), ('', '위탁 용역')]))
    row = SimpleNamespace(tender_number='FEED:lh_service:2604501-00', title='위탁용역',
                          deadline_date=datetime(2026,12,22,10))
    result = api.compare_official('lh_service', [row], today=date(2026,12,14))
    assert result['status'] == 'compared' and result['count'] == 3
    assert result['matched'] == 1 and result['conflicts'] == 1 and result['ambiguous'] == 1
    assert result['deadline_conflicts'] == 0
    assert transport.call_count == 1
    assert transport.call_args.args[0] == 'https://apis.data.go.kr/B552555/OpenBidInfoList/getOpenBidInfo'
    opts = transport.call_args.kwargs
    assert not opts['allow_redirects'] and opts['timeout']
    assert opts['params']['pageNo'] == 1 and opts['params']['tndrbidRegDtEnd'] == '20261214'
    assert 'fake' not in str(result)


@pytest.mark.parametrize('nested', [False, True])
def test_kstartup_compare_does_not_mutate_rows(monkeypatch, transport, nested):
    enable(monkeypatch, 'KSTARTUP')
    data = [krow(123), krow(124,'다른 제목'), krow(125), krow(126)]
    transport.return_value = response({'data': {'item':data} if nested else data, 'currentCount':4})
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    rows = list(conn.execute("""select 'FEED:kstartup:123' tender_number, 'AI 지원' title,
        '2026-12-31 18:00:00' deadline_date
        union all select 'FEED:kstartup:124','AI 지원',null
        union all select 'FEED:kstartup:125','AI 지원','2026-12-30'
        union all select 'FEED:another:126','AI 지원','2026-12-31'"""))
    result = api.compare_official('kstartup', rows)
    conn.close()
    assert transport.call_count == 1 and result['status']=='compared'
    assert (result['matched'],result['deadline_conflicts'],result['local_count']) == (2,1,3)
    assert result['api_only'] == 1 and result['conflicts'] == 1
    assert transport.call_args.args[0] == 'https://apis.data.go.kr/B552735/kisedKstartupService02/getAnnouncementInformation02'
    params = transport.call_args.kwargs['params']
    assert params['returnType'] == 'json' and params['page'] == 1


def test_duplicate_rows_are_not_counted_as_confirmed(monkeypatch, transport):
    enable(monkeypatch,'KSTARTUP')
    transport.return_value = response({'data':[krow(123), krow(123)]})
    row = dict(tender_number='FEED:kstartup:123',title='AI 지원',deadline_date=None)
    result = api.compare_official('kstartup',[row])
    assert result['matched'] == 0 and result['ambiguous'] == 2
    assert row['deadline_date'] is None


def test_invalid_date_does_not_hide_other_comparisons(monkeypatch, transport):
    enable(monkeypatch, 'KSTARTUP')
    transport.return_value = response({'data': [krow(123), krow(124, deadline='20260230')]})
    rows = [dict(tender_number=f'FEED:kstartup:{i}', title='AI 지원', deadline_date=None)
            for i in (123, 124)]
    result = api.compare_official('kstartup', rows)
    assert result['status'] == 'compared' and result['matched'] == 1
    assert result['ambiguous'] == result['deadline_candidates'] == 1
    assert all(row['deadline_date'] is None for row in rows)


def test_lh_deadline_difference_is_checked_to_the_minute(monkeypatch, transport):
    enable(monkeypatch, 'LH')
    transport.return_value = response(lh_page([(0, '용역 공고')]))
    row = dict(tender_number='FEED:lh_service:2604501-00', title='용역 공고',
               deadline_date=datetime(2026, 12, 22, 11))
    result = api.compare_official('lh_service', [row], today=date(2026, 1, 1))
    assert result['matched'] == result['deadline_conflicts'] == 1
    assert transport.call_args.kwargs['params']['tndrbidRegDtStart'] == '20251226'
    assert row['deadline_date'].hour == 11


@pytest.mark.parametrize('code', [302, 403, 429, 500])
def test_http_error_does_not_repeat_or_disclose_response(monkeypatch, transport, code):
    enable(monkeypatch, 'LH')
    transport.return_value = response('private fake/token+',code)
    result = api.compare_official('lh_service',[])
    assert transport.call_count == 1 and result['status']=='error'
    assert str(code) in result['message'] and 'private' not in str(result)


def test_timeout_no_secret(monkeypatch, transport, caplog):
    enable(monkeypatch,'LH')
    transport.side_effect = requests.Timeout('serviceKey=fake/token+')
    result = api.compare_official('lh_service',[])
    assert result['status']=='error' and transport.call_count == 1
    assert 'fake' not in str(result)+caplog.text


@pytest.mark.parametrize('site,data,expected', [
    ('lh_service',lh_page([],code='30'),'error'),
    ('lh_service','<html>blocked</html>','error'),
    ('lh_service','<OpenAPI_ServiceResponse><cmmMsgHeader/></OpenAPI_ServiceResponse>','error'),
    ('kstartup',{'currentCount':0,'data':[]},'empty'),
    ('kstartup',{'data':[{'x':1}]},'error'),
    ('kstartup',{'data':[],'currentCount':2},'error'),
    ('kstartup',{'data':[],'currentCount':0,'totalCount':1},'error'),
    ('kstartup',{'message':'access denied'},'error'),
    ('kstartup','<xml>Permission denied</xml>','error')])
def test_envelope_checked_before_reporting_success(monkeypatch,transport,site,data,expected):
    enable(monkeypatch,'LH' if site=='lh_service' else 'KSTARTUP')
    transport.return_value = response(data)
    result=api.compare_official(site,[])
    assert transport.call_count == 1 and result['status']==expected
