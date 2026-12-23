"""실제 수집 없이 설정 화면의 전체 수집과 로그 화면의 선별 수집을 검증한다."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from routes import tenders


@pytest.fixture
def runner(tenders_app, login, make_user, monkeypatch):
    login(make_user(role='admin'))
    scheduler = Mock(crawlers={'gn': object(), 'gb': object()}, is_crawling=False)
    tenders_app.crawler_scheduler = scheduler
    # 백그라운드 실행 대신 모의 호출을 즉시 기록한다.
    monkeypatch.setattr(tenders, 'threading', SimpleNamespace(
        Thread=lambda target: SimpleNamespace(start=target)))
    return scheduler


@pytest.mark.parametrize('endpoint,options,expected', [
    ('/api/internal/crawl/start', {}, None),
    ('/api/search', {'json': {}}, None),
    ('/api/search', {'json': {'sites': ['gn']}}, ['gn']),
    ('/api/internal/crawl/start', {'json': {'sites': ['gn', 'gb']}}, ['gn', 'gb']),
])
def test_requested_scope_reaches_runner(client, runner, endpoint, options, expected):
    response = client.post(endpoint, **options)
    assert response.status_code == 200
    runner.run_manual_crawl.assert_called_once_with(expected)


@pytest.mark.parametrize('options', [
    {'query_string': {'sites': 'gn'}},
    {'query_string': {'sites': ''}, 'json': {}},
    {'query_string': {'sites': 'gb'}, 'json': {'sites': ['gn']}},
    {'data': {'sites': 'gn'}},
    {'data': {'sites': 'typo'}, 'content_type': 'multipart/form-data'},
    {'data': '{"sites":["gn"]}', 'content_type': 'text/plain'},
    {'data': '{"sites":', 'content_type': 'application/json'},
])
def test_ambiguous_scope_never_starts_crawl(client, runner, options):
    response = client.post('/api/search', **options)
    assert response.status_code == 400
    runner.run_manual_crawl.assert_not_called()
