from pathlib import Path
import subprocess
import sys

from database import db


def test_read_only_report_with_and_without_user(app, make_user, make_prefs, make_tender, tmp_path):
    user = make_user()
    make_prefs(user, interest=['공공'])
    make_tender(title='공공 리더십 과정 운영 용역')
    make_tender(title='공공 프린터 구매')
    make_tender(title='공공 행사 운영', is_duplicate=True)
    source = Path(db.engine.url.database)
    before = source.read_bytes()
    tool = Path(__file__).resolve().parents[1] / 'tools' / 'type_report.py'
    for args in [[], ['--user-id', str(user.id)]]:
        text = subprocess.check_output([sys.executable, '-B', str(tool), '--db', str(source), *args],
                                       cwd=tmp_path, text=True)
        assert '교육운영 1' in text and '구매 1' in text and '미분류 0 (0.00%)' in text
        assert ('공공 리더십 과정 운영 용역' in text) == bool(args)
        assert '공공 프린터 구매' not in text
        if args:
            assert 'kw=' in text and 'type=' in text and 'case=' in text
    assert source.read_bytes() == before


def test_report_and_dashboard_merge_only_confirmed_cross_posts(
        tenders_app, client, login, make_user, make_prefs, make_tender, tmp_path):
    from datetime import datetime, timedelta

    user = make_user()
    make_prefs(user, interest=['교원'])
    login(user)
    deadline = datetime.now() + timedelta(days=5)
    for site in ('나라장터 API (용역)', '알리오 공공기관 입찰공고'):
        make_tender(title='교원 직무연수 운영 용역', source_site=site, deadline_date=deadline)
    for status in ('사전규격', '일반'):
        make_tender(title='교원 국외연수 운영 용역', status=status, deadline_date=deadline)
    dashboard = client.get('/api/dashboard?fresh=1').json
    titles = [item['title'] for name in ('pre_tenders', 'urgent_tenders', 'recent_tenders')
              for item in dashboard[name]]
    tool = Path(__file__).resolve().parents[1] / 'tools' / 'type_report.py'
    report = subprocess.check_output([sys.executable, '-B', str(tool), '--db', db.engine.url.database,
                                      '--user-id', str(user.id)], cwd=tmp_path, text=True)
    for title, count in [('교원 직무연수 운영 용역', 1), ('교원 국외연수 운영 용역', 2)]:
        assert titles.count(title) == report.count(title) == count
