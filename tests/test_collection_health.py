"""외부 호출 없이 불완전한 수집과 교차 게재를 재현한다."""
from datetime import datetime, timedelta
from unittest.mock import Mock
import json
import pytest
import requests

from crawlers.g2b_api_crawler import G2BApiCrawler
from crawlers.g2b_pre_spec_crawler import G2BPreSpecCrawler
from database import db, Tender, CrawlLog


def page(numbers, total=3):
    response = Mock(status_code=200)
    rows = [{'bidNtceNo': str(n), 'bfSpecRgstNo': str(n)} for n in numbers]
    response.json.return_value = {'response': {
        'header': {'resultCode': '00'}, 'body': {'items': rows, 'totalCount': str(total)}}}
    return response


@pytest.mark.parametrize('cls', [G2BApiCrawler, G2BPreSpecCrawler])
def test_new_numbers_logged_without_extra_api_calls_or_credentials(cls, monkeypatch):
    from scheduler import _site_report
    c = cls('조달', {'num_of_rows': 2, 'service_key': 'dummy_secret'})
    get = Mock(side_effect=[page([1, 2]), page([3])])
    monkeypatch.setattr(requests, 'get', get)
    c._fetch_api_data(datetime.now(), datetime.now())
    report = _site_report(c, dict(success=True, data=[{'tender_number': '3'}]), 1)
    assert get.call_count == 2 and 'dummy_secret' not in json.dumps(report)
    assert report['page_checks'][1]['sample_id'] == '3'
    assert report['page_checks'][1]['new'] == 1 and report['page_checks'][1]['repeated'] == 0


def test_second_page_evidence_is_tied_to_the_actual_row_when_titles_repeat():
    from crawlers.generic_crawler import GenericCrawler
    from scheduler import _site_report, _sample_digest
    crawler = GenericCrawler('부산광역시', {})
    first = dict(tender_number='부산광역시-12345', url='https://www.busan.go.kr/nbgosi/view?sno=11')
    second = dict(first, url='https://www.busan.go.kr/nbgosi/view?sno=10')
    crawler.record_page(1, 1, 0, sample=first)
    crawler.record_page(2, 1, 0, sample=second)
    checks = _site_report(crawler, dict(success=True, data=[first, second]), 1)['page_checks']
    assert checks[1]['sample_id'] == second['tender_number']
    assert checks[1]['sample_digest'] == _sample_digest(second) != _sample_digest(first)
    assert 'https' not in json.dumps(checks)


def test_board_recovery_count_survives_success_and_resets(monkeypatch):
    from crawlers.generic_crawler import GenericCrawler
    from scheduler import _site_report
    crawler = GenericCrawler('부산광역시', {})
    response = Mock(encoding='utf-8', text='<p>공고</p>')
    get = Mock(side_effect=[requests.ConnectionError('10054'), response])
    monkeypatch.setattr(crawler.session, 'get', get)
    assert crawler.fetch_page('https://example.org', retry_wait=0).p.text == '공고'
    report = _site_report(crawler, dict(success=True, data=[{}]), 2)
    assert report['retries'] == 1 and not report['errors']
    crawler.reset()
    assert crawler.page_retries == 0


@pytest.mark.parametrize('cls', [G2BApiCrawler, G2BPreSpecCrawler])
@pytest.mark.parametrize('last', ['empty', 'repeat', 'timeout'])
def test_read_all_pages_or_report_gap(cls, last, monkeypatch):
    crawler = cls('모의 조달', {'num_of_rows': 2, 'service_key': 'fake'})
    responses = [page([1, 2])]
    if last == 'timeout':
        responses.extend([requests.Timeout('잠시 지연'), page([3])])
    else:
        responses.append(page([] if last == 'empty' else [1, 2]))
    get = Mock(side_effect=responses)
    monkeypatch.setattr(requests, 'get', get)
    monkeypatch.setattr('time.sleep', lambda _: None)
    rows = crawler._fetch_api_data(datetime.now(), datetime.now())
    assert crawler.pages_read == (2 if last == 'timeout' else 1)
    if last == 'timeout':
        assert [c.kwargs['params']['pageNo'] for c in get.call_args_list] == [1, 2, 2]
        assert not crawler.errors and len(rows) == 3
    else:
        assert crawler.errors and len(rows) == 2
        assert get.call_count == 2


def test_rate_limit_shared_by_api_and_prespec(monkeypatch):
    get = Mock(return_value=Mock(status_code=429))
    monkeypatch.setattr(requests, 'get', get)
    for cls in (G2BApiCrawler, G2BPreSpecCrawler):
        crawler = cls('모의', {'service_key': 'isolated-limit-test'})
        assert not crawler._fetch_api_data(datetime.now(), datetime.now())
        assert '429' in str(crawler.errors)
    assert get.call_count == 1


def test_unknown_deadline_search_and_similar_titles(
        tenders_app, make_tender, make_user, login, client, fake_model):
    login(make_user())
    found = [make_tender(title='공기업 공동사업', agency=agency, deadline_date=None)
             for agency in ('서울교통공사', '다른 기관', '서울교통공사')]
    make_tender(title='일반 사업')
    assert client.get('/api/tenders').get_json()['total'] == 1
    data = client.get('/api/tenders?unknown_deadline=1').get_json()
    assert {r['id'] for r in data['tenders']} == {t.id for t in found}
    assert client.get('/api/tenders?unknown_deadline=1&announced_date_to=2000-01-01').get_json()['total'] == 0


def test_history_search_identifies_superseded_rows(tenders_app, client, login, make_user, make_tender, fake_model):
    login(make_user())
    data = dict(title='교육사업', source_site='나라장터 API (용역)',
                deadline_date=datetime(2099, 1, 1), announced_date=datetime(2026, 12, 10))
    make_tender(**data, tender_number='R26BK00000001', status='등록공고')
    make_tender(**data, tender_number='R26BK00000001-001', status='취소공고')
    items = client.get('/api/tenders?announced_date_from=2026-12-01').get_json()['tenders']
    assert len(items) == 2 and all(t['inactive_reason'] == '취소' for t in items)
    assert client.get('/api/tenders').get_json()['total'] == 0


def test_revision_keeps_original_business_number():
    crawler = G2BApiCrawler('나라장터 API (용역)', {})
    item = {'bidNtceNo': 'R26BK01900730', 'bidNtceNm': '공고'}
    original, revision = [crawler._convert_to_tender(dict(item, bidNtceOrd=o)) for o in ('000', '001')]
    assert original['tender_number'] == 'R26BK01900730'
    assert revision['tender_number'] == 'R26BK01900730-001'
    assert original['business_number'] == revision['business_number'] == '01900730'


def test_timeout_stops_after_one_retry_and_hides_keys(monkeypatch):
    crawler = G2BApiCrawler('나라장터 API (용역)', {'service_key':'do-not-log', 'num_of_rows':2})
    get = Mock(side_effect=[page([1,2]), requests.Timeout('do-not-log'), requests.Timeout('do-not-log')])
    monkeypatch.setattr(requests, 'get', get)
    monkeypatch.setattr('time.sleep', lambda _: None)
    assert len(crawler._fetch_api_data(datetime.now(), datetime.now())) == 2
    assert get.call_count == 3 and 'do-not-log' not in str(crawler.errors)


def test_partial_and_duplicate_counts(app, monkeypatch):
    import scheduler
    monkeypatch.setattr(scheduler.CrawlScheduler, '_load_crawlers', lambda self: None)
    runner = scheduler.CrawlScheduler(app)
    monkeypatch.setattr(scheduler, '_store_new_vectors', lambda: None)
    monkeypatch.setattr(runner, '_fix_smb24_agencies', lambda: None)
    row = dict(tender_number='N1', agency='업체', title='광장 관리', source_site='기관',
               announced_date=datetime.now(), bid_method='일반')
    runner.crawlers = {'ok': Mock(site_name='기관', driver=None), 'empty': Mock(site_name='테스트', driver=None)}
    def simulate(key, obj):
        data = [dict(row)] if key == 'ok' else []
        return dict(success=True, count=len(data), data=data, errors=[]), 'ok'
    monkeypatch.setattr(runner, '_run_crawler_with_timeout', simulate)
    for expected in (1, 0):
        result = runner.run_manual_crawl(['ok', 'empty'])
        db.session.expire_all()
        log = CrawlLog.query.order_by(CrawlLog.id.desc()).first()
        assert log.status == 'partial'
        assert result['new_tenders'] == expected
        assert result['site_results']['ok']['new_count'] == expected
        assert result['site_results']['ok']['duplicate_count'] == 1 - expected
        assert json.loads(log.site_results)['empty']['warning']
    assert Tender.query.count() == 1


def test_selected_crawl_rejects_bad_input_instead_of_running_everything(tenders_app, client):
    runner = Mock(crawlers={'gn': object()}, is_crawling=False)
    tenders_app.crawler_scheduler = runner
    for payload in ({'sites': []}, {'sites':None}, {'sites':['typo']}, {'site':'gn'}, ['gn']):
        assert client.post('/api/internal/crawl/start', json=payload).status_code == 400
    runner.run_manual_crawl.assert_not_called()


def test_warning_preserves_progress_only_for_verified_range(app):
    from scheduler import _recent_successes
    now = datetime.now()
    db.session.add(CrawlLog(started_at=now, status='partial', site_results=json.dumps({
        'a':dict(count=5, success=True, warning='일부 과거 미확인', range_complete=True),
        'b':dict(count=5, success=True, warning='과거 자료 반복'),
        'c':dict(count=5, success=False)})))
    db.session.commit()
    assert _recent_successes({'a','b','c'}) == {'a': now.date()}
    old = CrawlLog(started_at=now, status='completed', site_results='{"a":{"count":0,"success":true}}')
    assert old.to_dict()['status'] == 'partial' and old.status == 'completed'


def test_effective_config_keeps_user_settings():
    from scheduler import collection_sites
    old = {'enabled':False, 'max_pages':2, 'url':'old', 'note':'keep'}
    sites = collection_sites({'sites_config': {'gn':old, 'alio_bid':old}})
    for site in (sites['gn'], sites['alio_bid']):
        assert site['enabled'] is False and site['max_pages'] == 2
        assert site['note'] == 'keep' and site['url'] != 'old'
    assert old['url'] == 'old'
    assert sites['gg_notice']['enabled'] and sites['gg_notice']['crawler_type'] == 'notice_feed'


def test_old_one_page_log_does_not_hide_a_gap(app):
    from scheduler import _recent_successes
    today = datetime.now()
    db.session.add(CrawlLog(started_at=today, status='completed', site_results=json.dumps({
        k:dict(success=True, count=10) for k in ('gn','gb','gwangjin-gu')})))
    db.session.commit()
    assert _recent_successes({'gn','gb','gwangjin-gu'}) == {'gb':today.date()}


def test_missing_report_follows_representative(tenders_app, make_user, make_prefs, make_tender, fake_model):
    from missed_diagnosis import diagnose
    now = datetime.now()
    vals = dict(title='시설 운영자 공모', agency='한국도로공사', deadline_date=now + timedelta(days=5),
                announced_date=now - timedelta(hours=2), created_at=now - timedelta(hours=9))
    rep = make_tender(**vals)
    other = make_tender(**vals, source_site='알리오 공공기관 입찰공고')
    user = make_user()
    make_prefs(user, interest=['시설'])
    report = diagnose(other, user.id)
    assert report['verdict'] == '묶임' and str(rep.id) in report['reasons'][0], report


def test_trends_api_is_scoped(tenders_app, make_tender, make_user, bookmark, login, client):
    assert client.get('/api/trends').status_code in (401,403)
    owner, other = make_user('admin'), make_user('admin')
    bookmark(owner, make_tender(announced_date=datetime.now() - timedelta(days=1)))
    for user, n in [(owner,1), (other,0)]:
        login(user)
        response = client.get('/api/trends?days=7&common=0&user_id=' + str(owner.id))
        assert response.get_json()['bookmarked'] == n
        assert 'no-store' in response.headers['Cache-Control']
    assert client.get('/api/trends?days=90').status_code == 400
