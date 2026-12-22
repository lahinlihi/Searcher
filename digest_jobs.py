"""공용 편집실을 건드리지 않고 개인 메일용 뉴스 후보와 예약 발송을 관리한다."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
import logging
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import digest_store as store
import digest_freshness as freshness

log = logging.getLogger(__name__)
NEWS_DAILY_REQUESTS = 240  # 이 설치의 내부 상한. 실패 재시도 포함.


def initialize_mail(app):
    with app.app_context(), store.connect() as c:
        store.ensure_schema(c)
        c.executescript("""
            CREATE TABLE IF NOT EXISTS digest_news (
              id INTEGER PRIMARY KEY, original_link TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
              source TEXT, naver_link TEXT, pub_date TEXT NOT NULL, passages TEXT NOT NULL,
              tier INTEGER NOT NULL, is_noise INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_digest_news_date ON digest_news(pub_date);
        """)


def _keywords(prefs, slot):
    for word in prefs['news_keywords']:
        query = ' '.join(word.replace('+', ' ').split())
        yield sha256((slot + '|' + query.casefold()).encode()).hexdigest(), query


def _terms(c, now):
    """회원별 발송 시각을 받지 않는다. 다음 정기 수집 직전 한 시간부터 뉴스를 준비한다."""
    from digest_delivery import DAY_HISTORY, ELIGIBLE, due_slot
    rows = c.execute(ELIGIBLE).fetchall()
    if not rows:
        return {}
    batch = freshness.latest(c, now)
    history = {}
    for row in c.execute(DAY_HISTORY, (str(now.date()),)):
        history.setdefault(row['user_id'], {})[row['slot']] = row
    upcoming = []
    for slot in freshness.crawl_times():
        try:
            start = datetime.fromisoformat(f'{now.date()} {slot}')
        except ValueError:
            continue
        if now <= start <= now+timedelta(hours=1):
            upcoming.append(slot)
    terms = {}
    for row in rows:
        try:
            prefs = json.loads(row['prefs'])
            if now.weekday() not in prefs['weekdays'] or not prefs['news_keywords']:
                continue
            ready = due_slot(row, prefs, now, history.get(row['user_id'], {}), batch)
            for slot in upcoming + ([ready] if ready else []):
                for fingerprint, query in _keywords(prefs, slot):
                    terms.setdefault(fingerprint, query)
        except (AttributeError, KeyError, TypeError, ValueError):
            log.warning('뉴스 준비 중 잘못된 개인 메일 설정을 건너뜁니다.')
    return terms


def _lookup(term):
    # 공용 수집기의 오류 출력에는 요청어가 들어가므로 개인 검색어는 예외 원문을 기록하지 않는다.
    import hr_news
    params = urlencode(dict(query=term, display=50, sort='sim', start=1, format='json'))
    req = Request(f'{hr_news.HUB}/search/v1/news?{params}', headers=hr_news._keys())
    with urlopen(req, timeout=8) as result:
        return json.load(result)['items']


def _store_results(c, articles, now):
    import hr_news
    rows = hr_news._to_rows(articles, 'article', 'sim')
    for row in rows.values():
        if not row['pub_date'] or not row['passages'] or row['pub_date'] < str(now.date()-timedelta(days=7)):
            continue
        c.execute("""INSERT INTO digest_news
           (id,original_link,title,source,naver_link,pub_date,passages,tier,is_noise)
           VALUES((SELECT coalesce(min(id),0)-1 FROM digest_news),?,?,?,?,?,?,?,?)
           ON CONFLICT(original_link) DO UPDATE SET title=excluded.title,passages=excluded.passages,
              pub_date=excluded.pub_date,is_noise=excluded.is_noise""",
           (row['original_link'], row['title'], row['source'], row['naver_link'], row['pub_date'],
            json.dumps(row['passages'], ensure_ascii=False), hr_news.tier_of(row['source']),
            hr_news.is_noise(row['title'], row['source'])))


def refresh(c, now, *, lookup=_lookup):
    day = str(now.date())
    with c:
        c.execute('DELETE FROM digest_news WHERE pub_date<?', (str(now.date()-timedelta(days=8)),))
        c.execute('DELETE FROM digest_lookups WHERE day<?', (str(now.date()-timedelta(days=7)),))
        c.execute('DELETE FROM digest_codes WHERE expires<=?', (str(now),))
        c.execute('DELETE FROM digest_requests WHERE requested<?', (str(now-timedelta(days=1)),))
    prior = {r['fingerprint']: r for r in c.execute('SELECT * FROM digest_lookups WHERE day=?', (day,))}
    calls = 0
    for fingerprint, term in _terms(c, now).items():
        old = prior.get(fingerprint)
        if old and (old['status']=='ok' or old['attempts'] >= 2
                    or old['updated'] > str(now-timedelta(minutes=10))):
            continue
        with c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute('SELECT coalesce(sum(attempts),0) FROM digest_lookups WHERE day=?',
                         (day,)).fetchone()[0] >= NEWS_DAILY_REQUESTS:
                break
            claimed = c.execute("""INSERT INTO digest_lookups VALUES(?,?,1,?,'pending')
               ON CONFLICT(day,fingerprint) DO UPDATE SET attempts=attempts+1,
               status='pending',updated=excluded.updated
               WHERE status<>'ok' AND attempts<2 AND updated<=?""",
               (day, fingerprint, str(now), str(now-timedelta(minutes=10)))).rowcount
        if not claimed:
            continue
        calls += 1
        try:
            articles = lookup(term)
            with c:
                _store_results(c, articles, now)
                c.execute("UPDATE digest_lookups SET status='ok' WHERE day=? AND fingerprint=?",
                          (day, fingerprint))
        except (Exception, SystemExit) as exc:
            # hr_news._keys는 설정 누락 시 SystemExit를 발생시킨다.
            with c:
                c.execute("UPDATE digest_lookups SET status='error' WHERE day=? AND fingerprint=?",
                          (day, fingerprint))
            log.warning('개인 뉴스 보충 실패 (%s)', type(exc).__name__)
            break
        if calls >= 4:
            break
    return calls


def news_pending(c, prefs, now, batch):
    """뉴스 준비 지연으로 공고도 계속 밀리지 않도록 수집 완료 후 최대 10분 기다린다."""
    if not prefs['news_keywords'] or now.strftime('%H:%M') == '23:59':
        return False
    if now >= datetime.fromisoformat(batch['completed_at']) + timedelta(minutes=10):
        return False
    for fingerprint, _ in _keywords(prefs, batch['slot']):
        row = c.execute('SELECT status FROM digest_lookups WHERE day=? AND fingerprint=?',
                        (str(now.date()), fingerprint)).fetchone()
        if not row or row['status'] == 'pending':
            return True
    return False


def schedule_mail(app, scheduler):
    from digest_delivery import run_due
    from settings_manager import settings_manager

    def deliver():
        with app.app_context(), store.connect() as c:
            wait_for = news_pending if settings_manager.get('hr_news.enabled', True) else None
            run_due(c, now=store.now_kst(), waiting=wait_for)

    def collect():
        if settings_manager.get('hr_news.enabled', True):
            with app.app_context(), store.connect() as c:
                refresh(c, store.now_kst())

    # 개인 메일 작업은 공고를 수집하지 않는다. 정기 수집의 저장 완료 기록을 확인한다.
    for func, name in ((collect, 'digest_collect'), (deliver, 'digest_send')):
        scheduler.add_job(func, 'interval', minutes=1, id=name,
                          max_instances=1, coalesce=True, replace_existing=True)
    app.config['DIGEST_SCHEDULED'] = True
