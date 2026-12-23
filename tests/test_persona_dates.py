"""화면의 금액과 대체 일정은 저장값·정렬용 마감을 바꾸지 않는다."""
from datetime import datetime
import json

from bs4 import BeautifulSoup
import pytest

from tests.test_pages_render import full_app  # noqa: F401


@pytest.fixture
def detail(full_app, client, login, make_user, make_tender):
    full_app.jinja_env.globals['now'] = lambda: datetime(2026, 2, 17, 13, 30)
    login(make_user())

    def render(extra=None, **fields):
        tender = make_tender(extra_data=json.dumps(extra or {}), **fields)
        response = client.get(f'/tender/{tender.id}')
        assert response.status_code == 200
        return tender.to_dict(), BeautifulSoup(response.data, 'html.parser')

    return render


def test_budget_and_price_are_distinct_and_tax_is_not_recalculated(detail):
    data, page = detail({'asignBdgtAmt': '745934000', 'presmptPrce': '672727273', 'VAT': '67272727'},
                        estimated_price=672727273)
    card = page.select_one('.hs-dfacts .hs-kpi')
    assert '배정예산' in card.text and '745,934,000원' in card.text
    rows = [[c.get_text(strip=True) for c in tr.select('th, td')] for tr in page.select('#tender-prices tr')]
    assert rows == [['배정예산', '745,934,000원'], ['추정가격', '672,727,273원'], ['부가세', '67,272,727원']]
    assert data['headline_price'] == 745934000 and data['estimated_price'] == 672727273
    assert 'headline_price: 745934000' in str(page)


@pytest.mark.parametrize('extra,stored,label,won', [
    ({'asignBdgtAmt': '0', 'presmptPrce': '12,345,000'}, 0, '추정가격', 12345000),
    ({'asignBdgtAmt': '100000000'}, None, '배정예산', 100000000),
    ({}, 75400000, '금액', 75400000),
    ({'notice_verification': {'budget': 75400000}}, None, '공고 예산', 75400000),
])
def test_one_headline_with_no_invented_tax(detail, extra, stored, label, won):
    data, page = detail(extra, estimated_price=stored)
    assert data['headline_price'] == won
    assert label in page.select_one('.hs-dfacts .hs-kpi').text
    assert f'{won:,}원' in page.select_one('#tender-prices').text
    assert '부가세' not in page.select_one('#tender-prices').text


@pytest.mark.parametrize('stamp,expected', [
    ('2025-12-31T13:30', '2025/12/31 13:30'),
    ('2026-08-17T13:30', '08/17 13:30'),
    ('2026-08-18T13:30', '2026/08/18 13:30'),
    ('2027-02-17T13:30', '2027/02/17 13:30'),
])
def test_year_in_summary_applies_to_all_dates(detail, stamp, expected):
    dt = datetime.fromisoformat(stamp)
    _, page = detail(deadline_date=dt, opening_date=dt)
    assert [c.get_text(strip=True) for c in page.select('.hs-dfacts .hs-kpi-value')[1:3]] == [expected, expected]
    _, page = detail(deadline_date=dt, opening_date=None, announced_date=dt)
    assert page.select('.hs-dfacts .hs-kpi-value')[2].get_text(strip=True) == expected.split()[0]


def test_opening_replaces_missing_summary_without_becoming_deadline(detail):
    row, page = detail({'tpEvalApplClseDt': '2027-01-03 10:00:00'},
                       deadline_date=None, opening_date=datetime(2027, 2, 17, 13, 30))
    facts = page.select('.hs-dfacts .hs-kpi')
    assert '개찰' in facts[1].text and '2027/02/17 13:30' in facts[1].text
    assert '개찰' not in facts[2].text and '공고일' in facts[2].text
    assert 'deadlineIso: ""' in str(page)
    assert row['deadline_date'] is row['days_left'] is None
    assert row['alternate_date'] == {'label': '개찰', 'date': '2027-02-17T13:30:00'}


def test_verified_proposal_precedes_opening_and_date_only_stays_date_only(detail):
    proof = {'deadline_evidence': '제안서 제출 기한 2027년 2월 10일까지',
             'deadline': '2027-02-10 23:59:59', 'date_only': True}
    row, page = detail({'notice_verification': proof}, deadline_date=None,
                       opening_date=datetime(2027, 2, 17, 13, 30))
    facts = page.select('.hs-dfacts .hs-kpi')
    assert '제안서 마감' in facts[1].text and '2027/02/10' in facts[1].text
    assert '23:59' not in facts[1].text and '개찰' in facts[2].text
    assert row['alternate_date'] == {'label': '제안서 마감', 'date': '2027-02-10'}
    assert row['deadline_date'] is None


@pytest.mark.parametrize('site', ['중소벤처 24', '판판대로(중소벤처기업부)', '중소벤처기업진흥공단'])
def test_application_start_is_never_a_bid_opening(detail, site):
    row, page = detail(source_site=site, deadline_date=None, opening_date=datetime(2027, 2, 17))
    assert '개찰' not in page.select_one('.hs-dfacts').text
    assert not row.get('alternate_date')


def test_application_schedule_uses_business_start_for_sbiz24(detail):
    row, page = detail(source_site='소상공인24', deadline_date=None, opening_date=datetime(2027, 2, 17))
    assert not row.get('alternate_date')
    facts = page.select_one('.hs-dfacts')
    assert '사업 시작' in facts.text and '00:00' not in facts.text
    assert '개찰' not in page.select_one('.js-timeline').text


def test_verified_proposal_is_labeled_when_also_saved_as_the_notice_deadline(detail):
    dt = datetime(2027, 2, 10, 13, 30)
    proof = {'deadline_evidence': '제안서 접수 기한 2027년 2월 10일 13시 30분까지',
             'deadline': dt.isoformat(' '), 'date_only': False}
    _, page = detail({'notice_verification': proof}, deadline_date=dt)
    first = page.select('.hs-dfacts .hs-kpi')[1]
    assert '제안서 마감' in first.text and '2027/02/10 13:30' in first.text
    assert '입찰서 제출' not in page.select_one('.js-timeline').text
    _, page = detail({'notice_verification': proof, 'bidClseDt': dt.isoformat(' ')}, deadline_date=dt)
    assert '입찰 마감' in page.select('.hs-dfacts .hs-kpi')[1].text
