from datetime import date, datetime
import pytest
from market import trends
from market.visibility import save_visibility


@pytest.fixture()
def coverage(monkeypatch):
    def example(prev, start, stop, today, eligible):
        chosen = sorted({'우리시'} & eligible)
        return dict(sources=chosen, dates=['2026-12-11', '2026-12-14'],
                    previous_dates=['2026-12-04', '2026-12-07'], reasons={}, recovered=[],
                    reason='' if chosen else '확인 가능한 출처가 없습니다.')
    monkeypatch.setattr(trends, 'comparison', example)


def test_same_days_scope_uses_same_records_for_fields_samples_and_bookmarks(
        make_tender, make_user, bookmark, coverage):
    user = make_user()
    for day, site in [(4,'우리시'),(11,'우리시'),(12,'우리시'),(14,'우리시'),(4,'다른시'),(14,'다른시')]:
        t = make_tender(source_site=site, title=f'{site} {day}일 돌봄서비스',
                        announced_date=datetime(2026,12,day))
        if day > 10:
            bookmark(user, t)

    def report(matched):
        return trends.build_trends(user.id,today=date(2026,12,18),matched=matched, mode='popular')
    raw, panel = report(False), report(True)
    assert (raw['total'],raw['previous']) == (4,2)
    assert (panel['total'],panel['previous']) == (2,1)
    assert panel['coverage']['raw_total'] == raw['total']
    assert raw['coverage'] is None
    assert [r['count'] for r in panel['daily']] == [1,1]
    assert sum(r['previous'] for r in panel['daily']) == 1
    assert panel['bookmarked'] == panel['topic_total'] == sum(f['count'] for f in panel['fields']) == 2
    save_visibility(user.id, {'fields': [],'keywords':['14일']})
    assert report(True)['total'] == 1
    assert report(False)['total'] == 2


def test_unavailable_never_fabricates_zero_growth(tenders_app, make_tender, make_user, login, client, coverage):
    login(make_user('admin'))
    make_tender(source_site='신규', title='신규 사업', announced_date=datetime(2026,12,11))
    path = '/api/trends?common=0&start=2026-12-11&end=2026-12-17'
    out = client.get(path+'&matched=1').get_json()
    assert out['coverage']['reason'] and not out['coverage']['applied']
    assert out['coverage']['total'] is None and out['total'] == 1
    assert client.get(path+'&matched=foo').status_code == 400
