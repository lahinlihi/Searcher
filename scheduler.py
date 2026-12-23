"""
자동 크롤링 스케줄러
APScheduler를 사용하여 정해진 시간에 자동으로 크롤링을 실행합니다.
"""

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlsplit
from crawlers.base_crawler import _sample_digest
import json
import re
import threading
import git_sync

from crawlers.generic_crawler import GenericCrawler
from crawlers.g2b_api_crawler import G2BApiCrawler
from crawlers.g2b_pre_spec_crawler import G2BPreSpecCrawler
from crawlers.smb24_api_crawler import SMB24ApiCrawler
from crawlers.kosmes_crawler import KosmesCrawler
from crawlers.sbiz24_crawler import Sbiz24Crawler
from crawlers.rss_crawler import RSSCrawler
from crawlers.regional_boards import RegionalBoardCrawler, SITE_CONFIGS as REGIONAL_SITES
from crawlers.public_enterprise import PublicEnterpriseCrawler, SITE_CONFIGS as ENTERPRISE_SITES
from crawlers.notice_feed import NoticeCrawler
from crawlers.province_sources import FEEDS as PROVINCES
from crawlers.grant_sources import FEEDS as GRANTS
from crawlers.enterprise_sources import FEEDS as ENTERPRISES
from crawlers.community_sources import FEEDS as COMMUNITY
from crawlers.town_sources import FEEDS as TOWNS
from deduplication import mark_duplicates_in_db
from database import db, Tender, CrawlLog
from settings_manager import settings_manager



# crawler_type 값 → 전용 구현체가 있는 목록
NOTICE_FEEDS = {**PROVINCES, **GRANTS, **ENTERPRISES, **COMMUNITY, **TOWNS}
SUPPORTED_CRAWLER_TYPES = {
    'notice_feed',
    'regional_board', 'public_enterprise',
    'api',          # G2BApiCrawler
    'pre_spec',     # G2BPreSpecCrawler
    'smb24_api',    # SMB24ApiCrawler
    'kosmes',       # KosmesCrawler
    'sbiz24',       # Sbiz24Crawler
    'rss',          # RSSCrawler
    'generic',      # GenericCrawler (범용)
    'list',         # GenericCrawler (리스트형)
}

# 레거시 크롤러: 항상 구현됨 (site_id 기준)
LEGACY_CRAWLERS = {'sung-dong-gu'}


def collection_sites(crawl):
    """설정 파일은 변경하지 않고 관리 화면과 실제 수집에 같은 경로를 쓴다."""
    sites = dict(crawl.get('sites_config') or crawl.get('sites') or {})
    for key, defaults in {**REGIONAL_SITES, **ENTERPRISE_SITES}.items():
        if key not in sites and key not in ENTERPRISE_SITES:
            continue
        old = sites.get(key, {})
        sites[key] = {**defaults, **old, 'url': defaults['url'], 'name': defaults['name'],
                      'crawler_type': defaults['crawler_type']}
        if key in REGIONAL_SITES:
            sites[key]['board'] = key
    for key, feed in NOTICE_FEEDS.items():
        sites[key] = {'enabled': True, **sites.get(key, {}), 'name': feed.name,
                      'url': feed.url, 'crawler_type': 'notice_feed'}
    return sites


def enabled_notice_sites(sites):
    """초기 수집분은 기관명 대신 등록 키를 저장한 경우가 있다."""
    return {alias for key, site in sites.items() if site.get('enabled', True)
            for alias in (key, site.get('name')) if alias}


def _restore_lh_dates(crawler):
    """서버 재시작 직후에도 LH 상세 확인 한도를 미확인 공고에만 쓴다."""
    if hasattr(crawler, '_lh_dates'):
        return
    prefix = 'FEED:lh_service:'
    rows = Tender.query.filter(
        Tender.source_site == crawler.site_name,
        Tender.tender_number.op('GLOB')(prefix + '*'),
        Tender.announced_date.isnot(None),
        Tender.deadline_date.isnot(None),
    ).order_by(Tender.id.desc()).limit(128).all()
    crawler._lh_dates = {
        (row.tender_number[len(prefix):], row.title, row.deadline_date,
         row.status if row.status in ('취소공고', '변경공고') else ''): row.announced_date
        for row in reversed(rows)
    }


def _refresh_notice(ex, td):
    """번호·출처가 일치한 행만 갱신한다. 동일 사용자의 메모와 관심 표시는 유지된다."""
    key = td['_site_key']
    fields = {'agency', 'opening_date', 'status', 'deadline_date'}
    if key == 'sbiz24':
        # 소상공인24는 같은 공고번호로 접수기간·제목을 수정한다. 상세번호까지 대조한다.
        number = re.fullmatch(r'SBIZ24-([0-9]+)', td.get('tender_number') or '')
        if (not number or td['tender_number'] != ex.tender_number
                or ex.source_site != '소상공인24' or td.get('source_site') != ex.source_site
                or ex.url != td.get('url') or ex.url != f'https://www.sbiz24.kr/#/pbanc/{number[1]}'):
            return False
        fields.update(('title', 'announced_date'))
    if ex.source_site == '서울특별시 입찰공고' and key == 'g2b_api':
        # 뒤늦게 도착한 같은 나라장터 차수에서 확인된 시각만 보완한다.
        changed = False
        for field in ('deadline_date', 'opening_date'):
            if td.get(field) and getattr(ex, field) != td[field]:
                setattr(ex, field, td[field])
                changed = True
        return changed
    if not ex.extra_data:
        fields.add('extra_data')
    if not ex.business_number:
        fields.add('business_number')
    if not ex.url or key in REGIONAL_SITES or key in ('kosmes', 'dgtp', 'msit', 'smb24_api'):
        fields.add('url')
    if key in ('seoul-city', 'kocca', 'msit', 'fanfandaero'):
        fields.add('announced_date')
    if key == 'hrdkorea' and ex.url == td.get('url'):
        fields.add('title')
    updates = {field: td[field] for field in fields if td.get(field)}
    if key in NOTICE_FEEDS or key == 'fanfandaero':
        updates.update({field: td.get(field) for field in ('title', 'url', 'bid_method', 'extra_data', 'deadline_date')})
        from notice_titles import retain_title
        retain_title(ex, td, updates)
    if ex.extra_data and '"notice_verification"' in ex.extra_data:
        from notice_audit import preserve_review
        preserve_review(ex, updates)
    if key == 'seoul-city' and ex.opening_date and updates.get('opening_date'):
        if ex.opening_date.date() == td['opening_date'].date() and td['opening_date'].time() == datetime.min.time():
            del updates['opening_date']
    if key == 'kocca' and ex.deadline_date and updates.get('deadline_date'):
        from deduplication import date_only_deadline
        if (ex.deadline_date.date() == td['deadline_date'].date()
                and ex.deadline_date.time() != datetime.min.time()
                and date_only_deadline({**td, 'source_site': ex.source_site})):
            del updates['deadline_date']
    changed = False
    for field, value in updates.items():
        if getattr(ex, field) != value:
            setattr(ex, field, value)
            changed = True
    return changed


def _source_groups(selected):
    """기존 수집기는 단독 실행한다. 신규 목록은 서로 다른 호스트 3곳까지만 함께 읽는다."""
    pending = []
    for key, crawler in selected.items():
        if isinstance(crawler, NoticeCrawler):
            pending.append((key, crawler))
        else:
            yield [(key, crawler)]
    while pending:
        hosts, group, later = set(), [], []
        for key, crawler in pending:
            host = urlsplit(crawler.base_url).hostname
            if host in hosts or len(group) == 3:
                later.append((key, crawler))
            else:
                hosts.add(host)
                group.append((key, crawler))
        yield group
        pending = later


def _recent_successes(keys):
    """특정 기관만 다시 읽은 회차가 다른 기관의 복구 기준을 덮지 않게 한다."""
    dates = {}
    rows = (CrawlLog.query.with_entities(CrawlLog.started_at, CrawlLog.site_results)
            .filter(CrawlLog.status.in_(('completed', 'partial')))
            .order_by(CrawlLog.id.desc()).limit(90).all())
    for started, raw in rows:
        try:
            results = json.loads(raw or '{}')
        except (ValueError, TypeError):
            continue
        if not isinstance(results, dict):
            continue
        for key in keys - dates.keys():
            info = results.get(key, {})
            # 이 두 곳은 이전 한 쪽/구 게시판의 성공 기록이 실제 조회 기간을 보장하지 않는다.
            if key in ('gn', 'gwangjin-gu') and not info.get('since'):
                continue
            if info.get('success') and info.get('count') and (
                    not info.get('warning') or info.get('range_complete')):
                dates[key] = started.date()
        if len(dates) == len(keys):
            break
    return dates


def _error_text(error):
    # 인증키가 들어간 요청과 응답 전문을 운영 로그로 복사하지 않는다.
    text = re.sub(r'https?://[^\s]+', '[요청 주소 생략]', str(error))
    return re.sub(r'(?i)(service_?key|token|api_?key)=[^&\s]+', r'\1=***', text)[:400]


def _site_report(crawler, result, elapsed):
    rows = result.get('data') or []
    dates = [r['announced_date'].date() for r in rows if isinstance(r.get('announced_date'), datetime)]
    warning = result.get('warning')
    old_posts = bool(dates and max(dates) < datetime.now().date() - timedelta(days=45))
    active_kocca = (old_posts and result['success'] and isinstance(crawler, GenericCrawler)
                    and crawler.site_name == '한국콘텐츠진흥원'
                    and any(isinstance(r.get('deadline_date'), datetime) and r['deadline_date'] >= datetime.now()
                            for r in rows))
    if result['success'] and not rows:
        warning = warning or '읽은 공고가 없습니다. 게시 여부와 목록을 확인하세요.'
    elif old_posts and not active_kocca and not isinstance(crawler, NoticeCrawler):
        warning = warning or '가장 최근 게시일이 45일 이상 지났습니다. 원문을 확인하세요.'
    info = dict(success=bool(result['success']), count=len(rows), name=crawler.site_name,
                new_count=0, duplicate_count=0, elapsed_sec=elapsed,
                errors=[_error_text(e) for e in result.get('errors', [])[:3]])
    if dates:
        info['latest_date'] = max(dates).isoformat()
    if warning:
        info['warning'] = warning
    if active_kocca:
        info['activity_note'] = '최근 게시일이 45일 지났습니다. 접수 기한이 남은 공고를 확인했습니다.'
    if isinstance(crawler, PublicEnterpriseCrawler) and result['success']:
        info['since'] = crawler.checked_since.isoformat()
        info['range_complete'] = True
    pages = getattr(crawler, 'pages_read', None)
    if type(pages) is int:
        info['pages_read'] = pages
    checks = getattr(crawler, 'page_checks', None)
    if isinstance(checks, list) and checks:
        # 2쪽 표본은 실제 저장 후 제목·기관·원문·게시일을 다시 대조할 수 있게 한다.
        info['page_checks'] = [dict(check) for check in checks]
        for check in info['page_checks'][1:2]:
            if 'sample_digest' in check:
                continue
            number = check.get('sample_id')
            sample = next((r for r in rows if number and r.get('tender_number') == number), None)
            if sample:
                check['sample_digest'] = _sample_digest(sample)
    if isinstance(crawler, NoticeCrawler):
        if getattr(crawler, 'unlinked_expired', 0):
            info['unlinked_expired'] = crawler.unlinked_expired
        if old_posts:
            info['activity_note'] = '최근 45일간 게시물이 없습니다. 원문에서 최신 여부를 확인하세요.'
    retries = getattr(crawler, 'page_retries', 0)
    if isinstance(retries, int):
        info['retries'] = retries
    if isinstance(crawler, (G2BApiCrawler, G2BPreSpecCrawler)):
        info['expected_count'] = getattr(crawler, 'expected_count', None)
    return info


# ── 예약 작업 실행 기록 ────────────────────────────────────────────────────
#
# 예약 작업의 결과는 지금까지 print 뿐이었다. 그 출력은 서버를 재시작할 때마다
# 덮어써지는 로그 파일로 가므로, 어느 날 수집이 빠졌을 때 '실패했는지, 아예
# 안 돌았는지'를 나중에 알 방법이 없었다. 작업마다 한 줄씩 DB 에 남긴다.
# 이 기록은 '오늘 이미 돌았는가' 판정(기동 시 보충 실행)에도 쓴다.
# 기록 자체가 실패해도 작업은 계속돼야 하므로 예외는 전부 삼킨다.

_JOB_RUNS_SCHEMA = """
CREATE TABLE IF NOT EXISTS job_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job         TEXT NOT NULL,
    run_date    TEXT NOT NULL,      -- YYYY-MM-DD (서버 현지 시각)
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL,      -- running / ok / partial / empty / failed
    detail      TEXT
);
CREATE INDEX IF NOT EXISTS idx_job_runs ON job_runs(job, run_date);
"""


def _job_conn():
    import hr_news
    conn = hr_news.connect()
    conn.executescript(_JOB_RUNS_SCHEMA)
    return conn


def job_run_start(job):
    try:
        conn = _job_conn()
        try:
            now = datetime.now()
            cur = conn.execute(
                'INSERT INTO job_runs (job, run_date, started_at, status) '
                'VALUES (?,?,?,?)',
                (job, now.strftime('%Y-%m-%d'),
                 now.isoformat(timespec='seconds'), 'running'))
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()
    except Exception as e:
        print(f"[실행기록] 시작 기록 실패 (무시): {type(e).__name__}: {e}")
        return None


def job_run_finish(run_id, status, detail=''):
    if run_id is None:
        return
    try:
        conn = _job_conn()
        try:
            conn.execute(
                'UPDATE job_runs SET finished_at=?, status=?, detail=? WHERE id=?',
                (datetime.now().isoformat(timespec='seconds'), status,
                 (detail or '')[:2000], run_id))
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        print(f"[실행기록] 종료 기록 실패 (무시): {type(e).__name__}: {e}")


def job_runs_on(job, run_date):
    """그날 이 작업의 상태 목록. 조회 실패 시 None."""
    try:
        conn = _job_conn()
        try:
            return [r['status'] for r in conn.execute(
                'SELECT status FROM job_runs WHERE job=? AND run_date=? ORDER BY id',
                (job, run_date))]
        finally:
            conn.close()
    except Exception as e:
        print(f"[실행기록] 조회 실패 (무시): {type(e).__name__}: {e}")
        return None


def _store_new_vectors():
    """크롤 뒤 벡터가 없는 공고의 제목 벡터를 저장한다 (사례 점수용, 최대 5분).
    저장한 건수를 돌려준다. 실패하면 로그만 남기고 None — 크롤 성패·로그 상태는 바꾸지 않는다."""
    try:
        import tender_vectors
        n = tender_vectors.encode_missing(max_seconds=300, newest_first=True)
        print(f"  - [벡터] 새 공고 {n}건 저장")
        return n
    except Exception as e:
        print(f"  - [벡터] 저장 실패 (크롤 결과에는 영향 없음): {type(e).__name__}: {e}")
        return None


class CrawlScheduler:
    """크롤링 스케줄러"""

    def __init__(self, app):
        self.app = app
        self.scheduler = BackgroundScheduler(timezone='Asia/Seoul')

        # 크롤링 중지 제어
        self._stop_event = threading.Event()   # set() 하면 크롤러 루프 중단
        self._crawl_thread = None              # 현재 실행 중인 크롤 스레드 (참고용, 진행 여부 판단에는 미사용)
        self._is_crawling = False              # 명시적 진행 상태 플래그.
        # 예약 크롤과 수동 크롤이 겹치지 않게 하는 잠금. 겹치면 두 크롤이 같은
        # 크롤러 인스턴스·Selenium 드라이버·중지 신호·진행률 변수를 함께 쓴다.
        self._crawl_lock = threading.Lock()
        self._workers = {}
        self._since = {}
        # 주의: is_crawling 판정에 스레드의 is_alive()를 쓰지 않는다.
        # APScheduler(BlockingScheduler)는 내부적으로 스레드 풀을 재사용해 잡을 실행하므로,
        # run_crawl_job()이 이미 끝나도 그 잡을 실행했던 풀 스레드 자체는 계속 살아있어
        # is_alive()가 계속 True를 반환하는 버그가 있었다(실제 확인됨: 크롤링은 9분 만에
        # 끝났는데 UI에는 55분 넘게 "진행 중"으로 표시됨). 그래서 시작/종료 시점에
        # 직접 True/False로 설정하는 플래그로 판단한다.

        # 진행 상황 추적 (진행률/현재 사이트/경과 시간 표시용)
        self._current_site = None
        self._current_site_started_at = None
        self._sites_done = 0
        self._sites_total = 0

        # 원격 sync 모드 여부 (팀원 인스턴스)
        self._remote_sync = None
        sync_cfg = settings_manager.get('sync', {})
        if sync_cfg.get('enabled') and sync_cfg.get('server_url') and sync_cfg.get('token'):
            from remote_sync import RemoteSync
            self._remote_sync = RemoteSync(
                server_url=sync_cfg['server_url'],
                token=sync_cfg['token']
            )
            print(f"[스케줄러] 원격 Sync 모드: {sync_cfg['server_url']}")
        else:
            # 레거시 크롤러 (하드코딩) — SungDongGuCrawler는 더미 샘플이므로 제거,
            # settings.json의 GenericCrawler 설정을 사용
            self.legacy_crawlers = {}
            # 동적 크롤러는 설정에서 로드
            self.crawlers = {}
            self._load_crawlers()

    def _add_ops_jobs(self):
        """운영 로그: 1분마다 생존 신호, 날마다 03:30 보관 기한 지난 로그 정리.

        생존 신호는 서버 밖의 감시(tools/watchdog.py)가 본다. 스케줄러 스레드가 쓰므로
        프로세스는 살아 있는데 스케줄러가 멈춘 경우도 신호가 끊겨 드러난다.
        등록이 실패해도 크롤 일정은 등록돼야 하므로 예외를 삼킨다.
        """
        try:
            import os
            import opslog
            from opslog import heartbeat
            log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')
            heartbeat.beat(log_dir)
            self.scheduler.add_job(func=lambda: heartbeat.beat(log_dir), trigger='interval', minutes=1,
                                   id='ops_heartbeat', name='생존 신호 (매 1분)', replace_existing=True,
                                   misfire_grace_time=30, coalesce=True)
            self.scheduler.add_job(func=lambda: opslog.maintenance(log_dir=log_dir),
                                   trigger=CronTrigger(hour=3, minute=30),
                                   id='ops_maintenance', name='로그 정리 (매일 03:30)', replace_existing=True,
                                   misfire_grace_time=3600)
        except Exception as e:
            print(f"[운영로그] 생존 신호·정리 작업 등록 실패 (무시): {type(e).__name__}: {e}")

    def start(self):
        """스케줄러 시작"""
        self._add_ops_jobs()
        if self._remote_sync:
            # 팀원 모드: 원격 서버에서 공고 동기화
            sync_cfg = settings_manager.get('sync', {})
            interval = int(sync_cfg.get('interval_minutes', 60))
            self.scheduler.add_job(
                func=self.run_remote_sync_job,
                trigger='interval',
                minutes=interval,
                id='remote_sync',
                name=f'원격 공고 동기화 (매 {interval}분)',
                replace_existing=True,
                next_run_time=datetime.now()  # 시작하자마자 1회 실행
            )
            self.scheduler.start()
            print(f"[스케줄러] 원격 Sync 스케줄러 시작 (매 {interval}분)")
            return

        # 크롤러 모드: settings.json의 crawl.times (기본 09:00, 17:00)에 맞춰 등록
        # misfire_grace_time: APScheduler 기본값(1초)이 너무 짧아 스케줄러 스레드가
        # 트리거 시점에 잠깐만 지연돼도(다른 작업 충돌, GC 등) 그날 실행이 조용히 스킵되는
        # 문제가 반복됐음. 여유 있게 잡아 트리거 시점이 지나도 그날 안에는 늦게라도 실행되게 함.
        # (단, 이 값은 서버가 켜져 있을 때만 통한다. 서버가 예정 시각 뒤에 켜진 날은
        #  아래 _schedule_catch_up 이 보충한다.)
        self._add_crawl_jobs()
        self._add_hr_news_job()
        self.scheduler.add_job(func=self.run_award_backfill, trigger='cron', hour=1, minute=30,
                               id='award_backfill', name='수주 이력 보충', coalesce=True,
                               max_instances=1, replace_existing=True, misfire_grace_time=1800)
        self.scheduler.add_job(func=self.run_notice_audit, trigger='cron', minute='*/2',
                               id='notice_audit', name='공고 원문 분산 점검', coalesce=True,
                               max_instances=1, replace_existing=True, misfire_grace_time=90)

        self.scheduler.start()
        print("[스케줄러] 자동 크롤링 스케줄러가 시작되었습니다.")
        for t in self._get_crawl_times():
            print(f"[스케줄러] - {t}")

        self._schedule_catch_up()

    def run_notice_audit(self):
        """한 서버는 한 번에 한 건씩 점검하며 예약·수동 수집에 우선권을 준다."""
        if self._crawl_lock.locked() or self._remote_sync:
            return
        from contextlib import closing
        from notice_audit import run_batch
        import sqlite3
        import hr_news
        sites = collection_sites(settings_manager.get('crawl', {}))
        enabled = enabled_notice_sites(sites)
        with closing(sqlite3.connect(hr_news.DB_PATH, timeout=10)) as conn:
            conn.row_factory = sqlite3.Row
            checked = run_batch(conn, enabled, self._crawl_lock)
            print(f'[원문 점검] 이번 회차 {checked}건 확인')

    def _schedule_catch_up(self):
        """
        서버가 예정 시각보다 늦게 켜진 날, 놓친 작업을 한 번 보충한다.

        위의 misfire_grace_time 은 서버가 **켜져 있는 동안** 실행이 늦어진 경우만
        구제한다. 서버가 꺼져 있던 시각의 실행은 '놓친 실행'으로 잡히지도 않는다.
        스케줄러는 켜진 시점 이후의 첫 시각(= 내일)만 예약하기 때문이다.
        실제로 07:30 이후에 PC 가 켜진 날(11-06, 11-13, 11-16)은 HR뉴스가 0건이었다.

        이 서버는 재시작이 잦으므로 '오늘 이미 돌았는지'를 반드시 확인한다.
        확인 없이 보충하면 재시작할 때마다 네이버·LLM·나라장터 호출이 반복된다.
        """
        from datetime import timedelta
        now = datetime.now()
        hr_scheduled = False

        try:
            if settings_manager.get('hr_news.enabled', True):
                h, m = (int(x) for x in self._get_hr_news_time().split(':'))
                due = now.replace(hour=h, minute=m, second=0, microsecond=0)
                if now > due and not self._hr_news_ran_today(now):
                    self.scheduler.add_job(
                        func=self.run_hr_news_job, trigger='date',
                        run_date=now + timedelta(seconds=120),
                        id='hr_news_catchup', name='HR뉴스 수집 (보충)',
                        replace_existing=True, misfire_grace_time=3600)
                    hr_scheduled = True
                    print(f"[스케줄러] 오늘 {h:02d}:{m:02d} HR뉴스 수집을 놓쳤습니다 "
                          "— 2분 뒤 보충 실행합니다.")
        except Exception as e:
            print(f"[스케줄러] HR뉴스 보충 판정 실패 (무시): {type(e).__name__}: {e}")

        try:
            dues = []
            for t in self._get_crawl_times():
                try:
                    h, m = (int(x) for x in t.split(':'))
                except (ValueError, AttributeError):
                    continue
                d = now.replace(hour=h, minute=m, second=0, microsecond=0)
                if d < now:
                    dues.append(d)
            if dues:
                last_due = max(dues)        # 여러 번 놓쳐도 가장 최근 한 번만 보충
                with self.app.app_context():
                    ran = CrawlLog.query.filter(
                        CrawlLog.started_at >= last_due).first() is not None
                if not ran:
                    # HR뉴스 보충과 겹치지 않게 띄운다 (둘 다 같은 DB 에 쓴다)
                    delay = 600 if hr_scheduled else 120
                    self.scheduler.add_job(
                        func=self.run_crawl_job, trigger='date',
                        kwargs={'scheduled_slot': last_due.strftime('%H:%M')},
                        run_date=now + timedelta(seconds=delay),
                        id='crawl_catchup', name='크롤링 (보충)',
                        replace_existing=True, misfire_grace_time=3600)
                    print(f"[스케줄러] 오늘 {last_due:%H:%M} 크롤링을 놓쳤습니다 "
                          f"— {delay // 60}분 뒤 보충 실행합니다.")
        except Exception as e:
            print(f"[스케줄러] 크롤링 보충 판정 실패 (무시): {type(e).__name__}: {e}")

    def _hr_news_ran_today(self, now):
        """오늘 HR뉴스 작업이 이미 돌았는가 (보충 실행 여부 판정)."""
        today = now.strftime('%Y-%m-%d')
        runs = job_runs_on('hr_news', today)
        if runs is None:
            return True                 # 기록을 읽지 못하면 보충하지 않는다(안전한 쪽)
        if 'ok' in runs or 'running' in runs or len(runs) >= 2:
            return True                 # 성공했거나, 돌고 있거나, 이미 두 번 시도했다
        try:
            import hr_news
            conn = hr_news.connect()
            try:
                # 실행 기록이 생기기 전에 돈 날(또는 수동 수집)도 '돌았다'로 본다
                n = conn.execute(
                    'SELECT COUNT(*) FROM hr_news WHERE collected_at LIKE ?',
                    (today + '%',)).fetchone()[0]
            finally:
                conn.close()
            return n > 0
        except Exception as e:
            print(f"[스케줄러] HR뉴스 수집 여부 조회 실패: {type(e).__name__}: {e}")
            return True

    def _get_crawl_times(self):
        """settings.json의 crawl.times를 읽어 ['HH:MM', ...] 반환 (없으면 기본값)"""
        times = settings_manager.get('crawl.times', ['09:00', '17:00'])
        if not times:
            times = ['09:00', '17:00']
        return times

    def _add_crawl_jobs(self):
        """현재 설정된 crawl.times에 맞춰 크롤링 잡을 등록 (job id: crawl_0, crawl_1, ...)"""
        for idx, t in enumerate(self._get_crawl_times()):
            try:
                hour, minute = t.split(':')
                hour, minute = int(hour), int(minute)
            except (ValueError, AttributeError):
                print(f"[스케줄러] 잘못된 시간 형식 무시: {t}")
                continue
            self.scheduler.add_job(
                func=self.run_crawl_job,
                kwargs={'scheduled_slot': f'{hour:02d}:{minute:02d}'},
                trigger=CronTrigger(hour=hour, minute=minute),
                id=f'crawl_{idx}',
                name=f'크롤링 {idx + 1} ({t})',
                replace_existing=True,
                misfire_grace_time=3600
            )

    # ── HR뉴스 수집 ────────────────────────────────────────────────────────
    #
    # hr_news 모듈은 tenders 크롤러와 무관한 독립 파이프라인이다(NAVER API HUB).
    # 임포트를 잡 실행 시점으로 늦추고 예외를 삼켜, 이 기능의 문제가
    # 서버 기동이나 기존 크롤링 스케줄을 깨뜨리지 않게 한다.

    def _get_hr_news_time(self):
        """settings.json의 hr_news.time (기본 07:30 — 당일 발행에 맞추려면 아침)"""
        return settings_manager.get('hr_news.time', '07:30') or '07:30'

    def run_hr_news_job(self):
        """HR뉴스 작업 실행 + 실행 기록. 본문은 _run_hr_news_job_inner."""
        run_id = job_run_start('hr_news')
        self._hr_notes = []
        self._hr_collected = None
        status, detail = 'ok', ''
        try:
            self._run_hr_news_job_inner()
            if self._hr_collected == 0:
                # 수집 0건은 조용한 날이 아니라 API 실패일 가능성이 높다
                # (hr_news.search 는 실패를 빈 목록으로 돌려준다)
                status = 'empty'
            elif any('실패' in n for n in self._hr_notes):
                # 수집은 됐지만 시사점 생성이나 분류가 실패했다. 'ok' 로 두면
                # 그날 뉴스레터 재료가 없는데도 기록상 정상으로 보인다.
                status = 'partial'
            detail = ' / '.join(self._hr_notes)
        except BaseException as e:
            # SystemExit 도 잡는다 — hr_news._keys() 는 키가 없으면 sys.exit 한다.
            status = 'failed'
            detail = ' / '.join(self._hr_notes + [f'{type(e).__name__}: {e}'])
            print(f"[HR뉴스] 작업 실패로 기록: {type(e).__name__}: {e}")
            if not isinstance(e, (Exception, SystemExit)):
                raise
        finally:
            job_run_finish(run_id, status, detail)

    def _run_hr_news_job_inner(self):
        """HR뉴스 수집 → 토픽 선정 → 상위 토픽 다각도 심화"""
        try:
            import hr_news
        except Exception as e:
            print(f"[HR뉴스] 모듈 임포트 실패 — 건너뜁니다: {type(e).__name__}: {e}")
            raise

        try:
            deep_n = int(settings_manager.get('hr_news.deep_topics', 3) or 3)
            days = int(settings_manager.get('hr_news.days', 3) or 3)

            merged, calls = hr_news.collect(days=days, quiet=True)
            conn = hr_news.connect()
            try:
                new, upd = hr_news.upsert(conn, list(merged.values()))
                print(f"[HR뉴스] 수집 {len(merged)}건 (신규 {new} 갱신 {upd}), API {calls}회")
                self._hr_collected = len(merged)
                self._hr_notes.append(f'수집 {len(merged)}건(신규 {new})')

                topics, _ = hr_news.rank_topics(conn, days=days, top_n=10)
                # 시사점 생성(insight.generate_daily)과 같은 기준으로 고른다. 여기서는
                # excluded 만 보고 off_domain(HR 어휘 비율 미달)은 보지 않아, 시사점에서
                # 어차피 버릴 토픽('퇴사 MBC', '조문' 등)을 심화 수집하고 정작 시사점을
                # 쓰는 토픽은 심화 재료 없이 생성되고 있었다.
                targets = [t for t in topics
                           if not t['metrics']['excluded']
                           and not t['metrics'].get('off_domain')][:deep_n]
                for t in targets:
                    dm, dc, _ = hr_news.deepen(t['query'], days=days + 3, quiet=True)
                    n, u = hr_news.upsert(conn, list(dm.values()))
                    calls += dc
                    print(f"[HR뉴스] 심화 '{t['query']}' → {len(dm)}건 "
                          f"(신규 {n} 갱신 {u})")
                # 시사점 생성 — 수집·심화가 끝난 뒤 같은 커넥션으로 이어간다.
                # 실패해도 수집 결과는 이미 저장됐으므로 여기서만 예외를 삼킨다.
                try:
                    import insight
                    n_top = int(settings_manager.get('hr_news.insight_topics',
                                                     deep_n) or deep_n)
                    # 운영자가 주제를 정해 두었으면 그 검색어로 새로 모으고 노출 수만큼 만든다 (계약서 48부)
                    import topic_focus
                    focus = topic_focus.get_focus()
                    if topic_focus.is_active(focus):
                        try:
                            fc, fnew, fcalls = topic_focus.collect(conn, focus, days=days + 1)
                            print(f"[HR뉴스] 주제 수집 {fc}건 (신규 {fnew}), API {fcalls}회")
                            self._hr_notes.append(f'주제 수집 {fc}건(신규 {fnew})')
                        except Exception as e:
                            print(f"[HR뉴스] 주제 수집 실패: {type(e).__name__}: {e}")
                            self._hr_notes.append(f'주제 수집 실패: {type(e).__name__}: {e}')
                        n_top = focus['count']
                    else:
                        focus = None
                    results, _ = insight.generate_daily(
                        conn, days=days, top_n=n_top, quiet=True, focus=focus)
                    saved, run_date = insight.save_daily(conn, results)
                    if focus:
                        topic_focus.attach_closeness(conn, run_date, results)
                    ok = sum(1 for r in results if r['ok'])
                    print(f"[HR뉴스] 시사점 {saved}건 저장 "
                          f"(검사 통과 {ok}, run_date={run_date}, 검수 대기)")
                    self._hr_notes.append(f'시사점 {saved}건(검사 통과 {ok})')
                    for r in results:
                        if not r['ok']:
                            labels = ', '.join(b['label']
                                               for b in r['lint']['blocking'][:3])
                            print(f"[HR뉴스]   ⚠ '{r['topic']}' 차단 — {labels}")
                except Exception as e:
                    import traceback
                    print(f"[HR뉴스] 시사점 생성 실패: {type(e).__name__}: {e}")
                    traceback.print_exc()
                    self._hr_notes.append(f'시사점 생성 실패: {type(e).__name__}: {e}')

                # 입찰동향 A/B/C 분류 — 메일에 '지원사업' 구분을 채우려면
                # 분류가 먼저 있어야 한다. 사전규격·중소벤처24 는 status 로
                # 구분이 끝나므로 '등록공고/일반/재공고/변경공고' 만 분류한다.
                # 실패해도 시사점은 이미 저장됐으므로 여기서만 예외를 삼킨다.
                try:
                    import tender_brief as tb
                    tb.ensure_schema(conn)
                    preset = tb.get_preset(conn)
                    rows = tb.candidates(conn, preset, days=days)
                    need = [r for r in rows
                            if (r['status'] or '').strip() in tb.STATUS_NORMAL]
                    if need:
                        saved_c, api_c = tb.classify(conn, need, quiet=True)
                        print(f"[HR뉴스] 입찰동향 분류 {saved_c}건 "
                              f"(후보 {len(rows)} 중 분류대상 {len(need)}, "
                              f"API {api_c}회)")
                    else:
                        print("[HR뉴스] 입찰동향 분류 대상 없음")
                    # 메일용 입찰동향을 미리 계산해 저장한다 (발송 화면이 바로 뜨도록)
                    snap = tb.build_section_cached(conn, force=True)
                    print(f"[HR뉴스] 메일용 입찰동향 저장 {len(snap['items'])}건"
                          + (" (임베딩 미준비 — 저장 생략)" if snap.get('degraded') else ""))
                except Exception as e:
                    print(f"[HR뉴스] 입찰동향 분류 실패: {type(e).__name__}: {e}")
                    self._hr_notes.append(f'입찰동향 분류 실패: {type(e).__name__}: {e}')
            finally:
                conn.close()
            print(f"[HR뉴스] 완료 — 총 API {calls}회")
        except Exception as e:
            import traceback
            print(f"[HR뉴스] 작업 실패: {type(e).__name__}: {e}")
            traceback.print_exc()
            raise       # 바깥 run_hr_news_job 이 실패로 기록한다

    def _add_hr_news_job(self):
        """HR뉴스 수집 잡 등록 (job id: hr_news)"""
        if not settings_manager.get('hr_news.enabled', True):
            print("[스케줄러] HR뉴스 수집 비활성 (hr_news.enabled=false)")
            return
        t = self._get_hr_news_time()
        try:
            hour, minute = (int(x) for x in t.split(':'))
        except (ValueError, AttributeError):
            print(f"[스케줄러] 잘못된 HR뉴스 시간 형식 무시: {t}")
            return
        self.scheduler.add_job(
            func=self.run_hr_news_job,
            trigger=CronTrigger(hour=hour, minute=minute),
            id='hr_news',
            name=f'HR뉴스 수집 ({t})',
            replace_existing=True,
            misfire_grace_time=3600
        )
        print(f"[스케줄러] HR뉴스 수집 등록 ({t})")

    def reload_schedule(self):
        """
        settings.json의 crawl.times가 바뀐 뒤 호출 — 기존 크롤링 잡을 전부 지우고
        새 시간으로 재등록한다. 서버 재시작 없이 스케줄 변경을 즉시 반영하기 위함.
        """
        if self._remote_sync:
            return  # 원격 sync 모드는 이 스케줄과 무관
        for job in list(self.scheduler.get_jobs()):
            if job.id.startswith('crawl_'):
                self.scheduler.remove_job(job.id)
        self._add_crawl_jobs()
        print("[스케줄러] 크롤링 시간 재설정 완료:", ', '.join(self._get_crawl_times()))

    def stop(self):
        """스케줄러 중지"""
        self.scheduler.shutdown()
        print("[스케줄러] 스케줄러가 중지되었습니다.")

    @property
    def is_crawling(self):
        """현재 크롤링이 진행 중인지 여부"""
        return self._is_crawling

    @property
    def crawl_progress(self):
        """현재 크롤링 진행 상황 (진행 중이 아니면 None)"""
        if not self.is_crawling:
            return None
        elapsed = 0
        if self._current_site_started_at:
            elapsed = int((datetime.now() - self._current_site_started_at).total_seconds())
        percent = round(self._sites_done / self._sites_total * 100, 1) if self._sites_total else 0
        return {
            'current_site': self._current_site,
            'current_site_elapsed_sec': elapsed,
            'sites_done': self._sites_done,
            'sites_total': self._sites_total,
            'percent': percent,
        }

    def stop_crawl(self):
        """
        실행 중인 크롤링을 즉시 중지.
        현재 처리 중인 크롤러의 완료를 기다리지 않고 바로 반환한다.
        Selenium 크롤러는 driver.quit()으로 대기 중인 페이지 로드를 강제 종료하며,
        그 외 크롤러는 백그라운드 스레드가 자체 타임아웃(약 30초) 내에 조용히 소멸한다.
        """
        if not self.is_crawling:
            return False
        self._stop_event.set()
        print("[수동 크롤링] 강제 중지 요청됨 — 즉시 중단합니다.")
        return True

    def run_remote_sync_job(self):
        """
        팀원 인스턴스용 — 중앙 서버에서 공고 데이터를 동기화.
        크롤링 없이 원격 API를 호출하여 로컬 DB를 최신 상태로 유지.
        """
        print(f"\n[RemoteSync] 동기화 시작: {datetime.now()}")
        git_sync.pull()  # 최신 코드도 반영

        with self.app.app_context():
            try:
                result = self._remote_sync.sync(days_back=30)
                if result['errors']:
                    print(f"[RemoteSync] 오류 {len(result['errors'])}건:")
                    for e in result['errors'][:5]:
                        print(f"  - {e}")
                print(
                    f"[RemoteSync] 완료 — "
                    f"신규: {result['new']}건, 업데이트: {result['updated']}건"
                )
            except Exception as e:
                print(f"[RemoteSync] 실패: {e}")

    def _run_crawler_with_timeout(self, site_name, crawler, timeout_sec=200):
        """
        크롤러를 타임아웃과 함께 실행.
        타임아웃은 '문제 감지 도구'이며, 발생 시 원인 힌트와 함께 로그를 남기고
        해당 크롤러를 건너뛴다. 정상 실행이 목표이며 타임아웃은 최후의 안전망.

        강제 중지(_stop_event)가 설정되면 현재 크롤러의 완료를 기다리지 않고
        즉시 제어를 반환한다. 백그라운드 스레드는 자체 타임아웃(페이지 로드 30초,
        HTTP 요청 30초) 내에 스스로 종료되며, 결과는 이미 버려지므로 무해하다.

        주의: 여기서 crawler._close_selenium_driver()를 크로스스레드로 호출하면 안 된다.
        아직 작업 스레드가 같은 driver 객체로 driver.get() 등을 실행 중일 수 있어,
        동시에 quit()이 끼어들면 chromedriver/chrome 프로세스가 정상 종료되지 못하고
        좀비로 남는 문제가 실제로 발생했다(수십~백여 개 누적 확인). 반드시 작업 스레드
        자신이 크롤러 종료 시점에 정리하도록 두고, 여기서는 손대지 않는다.

        Returns:
            (result_dict, status): status는 'ok' | 'timeout' | 'stopped'
        """
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
        import time

        start_time = time.time()
        crawler_type = type(crawler).__name__
        poll_interval = 0.5

        prior = self._workers.get(site_name)
        if prior and not prior.done():
            return {'success': False, 'count': 0, 'data': [],
                    'errors': ['이전 수집이 끝나지 않아 중복 실행을 보류했습니다.']}, 'timeout'
        crawler.cancel_event = threading.Event()
        params = {}
        if isinstance(crawler, (RegionalBoardCrawler, PublicEnterpriseCrawler, NoticeCrawler)):
            params['since'] = self._since.get(site_name)
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(crawler.crawl, **params)
        self._workers[site_name] = future
        executor.shutdown(wait=False)

        while True:
            if self._stop_event.is_set():
                elapsed = int(time.time() - start_time)
                print(f'[{site_name}] ■ 강제 중지 요청 수신 ({elapsed}초 진행 중) — 대기하지 않고 즉시 중단합니다.')

                # 스레드 종료를 기다리지 않고 반환 (wait=False) — 백그라운드에서 자체 타임아웃 시 조용히 소멸
                # (driver.quit()을 여기서 호출하지 않음 — 작업 스레드와의 경합으로 크롬 프로세스가
                #  좀비로 남는 문제가 있었음. 작업 스레드 자신이 나중에 정리하도록 둔다)
                crawler.cancel_event.set()

                return {
                    'success': False,
                    'count': 0,
                    'data': [],
                    'errors': ['사용자 강제 중지'],
                }, 'stopped'

            try:
                result = future.result(timeout=poll_interval)
                self._workers.pop(site_name, None)
                return result, 'ok'
            except FuturesTimeout:
                if future.done():
                    return future.result(), 'ok'
                elapsed = time.time() - start_time
                if elapsed < timeout_sec:
                    continue  # 짧은 폴링 간격으로 재시도, stop_event 재확인

                elapsed = int(elapsed)
                # 타임아웃 원인 힌트 추론
                use_selenium = getattr(crawler, 'use_selenium', False)
                if use_selenium:
                    hint = 'Selenium(Chrome) 드라이버가 응답하지 않음 — Chrome/ChromeDriver 버전 확인 또는 headless 환경 문제'
                else:
                    hint = '네트워크 응답 없음 — 대상 사이트 점검 또는 방화벽·IP 차단 여부 확인'

                msg = (
                    f'[{site_name}] ⚠ 크롤러 타임아웃 ({elapsed}초 경과 / 한도 {timeout_sec}초)\n'
                    f'  크롤러 유형: {crawler_type}\n'
                    f'  원인 힌트: {hint}\n'
                    f'  조치: 해당 크롤러를 건너뛰고 다음 크롤러 계속 실행. 유지보수 필요.'
                )
                print(msg)

                # driver.quit()을 여기서 호출하지 않음 — 위 stop 분기와 동일한 이유
                # (작업 스레드와의 경합으로 크롬 프로세스가 좀비로 남는 문제가 있었음)
                crawler.cancel_event.set()

                return {
                    'success': False,
                    'count': 0,
                    'data': [],
                    'errors': [f'타임아웃 {elapsed}초 — {hint}'],
                }, 'timeout'

    def _run_awards(self, *, night=False):
        """호출자가 수집 잠금을 보유한다. 수주 이력 오류는 기존 수집 결과에 영향을 주지 않는다."""
        try:
            import award_store
            if night:
                award_store.backfill()
            else:
                award_store.daily()
        except Exception as exc:
            print(f"[수주 이력] 실행 중단 ({type(exc).__name__})")

    def run_award_backfill(self):
        if not settings_manager.get('awards.backfill_enabled', True):
            return
        if not self._crawl_lock.acquire(blocking=False):
            return
        try:
            self._run_awards(night=True)
        finally:
            self._crawl_lock.release()

    def run_crawl_job(self, scheduled_slot=None):
        """예약 크롤 진입점. 이미 크롤이 돌고 있으면 이번 회차는 건너뛴다."""
        if not self._crawl_lock.acquire(blocking=False):
            print(f"[스케줄러] 다른 크롤링이 진행 중 — 이번 예약 실행은 건너뜁니다: {datetime.now()}")
            return
        try:
            git_sync.pull()          # 크롤 전: 최신 코드 받기 (크롤 자체와는 무관)
            self._run_crawl_job_locked(scheduled_slot)
            if scheduled_slot == '09:00' and self.scheduler.running and not self._stop_event.is_set():
                self._run_awards()
        finally:
            self._crawl_lock.release()
        git_sync.push()              # 크롤 후: 코드 변경 자동 커밋·업로드. 크롤 성패와 무관하게 돈다

    def run_manual_crawl(self, sites=None):
        """수동 크롤 진입점. 이미 크롤이 돌고 있으면 시작하지 않는다."""
        if not self._crawl_lock.acquire(blocking=False):
            print("[수동 크롤링] 다른 크롤링이 진행 중 — 시작하지 않습니다.")
            return {'success': False, 'error': '이미 크롤링이 진행 중입니다.'}
        try:
            return self._run_manual_crawl_locked(sites)
        finally:
            self._crawl_lock.release()

    def _mark_crawl_failed(self, crawl_log, e):
        """
        크롤 실패를 로그에 남긴다.

        저장 도중 DB 오류(잠금, 무결성)로 실패했다면 세션에 깨진 트랜잭션이
        남아 있다. 되돌리지 않고 commit 하면 그 commit 도 실패해, 로그가
        영원히 'running' 으로 남고 화면에는 크롤이 끝나지 않은 것처럼 보인다.
        """
        try:
            db.session.rollback()
            crawl_log.completed_at = datetime.now()
            crawl_log.status = 'failed'
            crawl_log.error_message = _error_text(e)
            db.session.commit()
        except Exception as e2:
            db.session.rollback()
            print(f"[스케줄러] 실패 로그 기록도 실패: {type(e2).__name__}: {e2}")

    def _close_finished_drivers(self, site_results):
        """
        이번 크롤에서 **끝까지 돈** 사이트의 Selenium 브라우저를 닫는다.

        닫지 않으면 헤드리스 크롬이 다음 크롤까지 몇 시간씩 떠 있고, 그 사이
        서버를 재시작하면 주인 없는 프로세스로 남는다(2026-11-17 확인: 09시
        크롤이 띄운 크롬·드라이버 18개, 약 1GB 가 서버 재시작 뒤에도 남아 있었다).

        타임아웃·강제 중지로 끝난 사이트는 건드리지 않는다. 작업 스레드가 아직
        같은 드라이버를 쓰고 있을 수 있고, 그때 quit() 이 끼어들면 크롬이 좀비로
        남는다(_run_crawler_with_timeout 의 주의 참고). 그런 드라이버는 지금까지
        처럼 다음 크롤 시작 때 정리된다.
        """
        for site_name, res in site_results.items():
            if site_name in self._workers and not self._workers[site_name].done():
                continue
            errs = ' '.join(str(x) for x in (res.get('errors') or []))
            if '타임아웃' in errs or '강제 중지' in errs:
                continue
            crawler = self.crawlers.get(site_name)
            if crawler is not None and getattr(crawler, 'driver', None):
                try:
                    crawler._close_selenium_driver()
                except Exception as e:
                    print(f"[{site_name}] 드라이버 종료 실패 (무시): {e}")

    def _enabled_crawlers(self, sites_config):
        """설정에서 켜져 있는 사이트의 크롤러만 (등록 순서 유지)."""
        out = {}
        for site_name, crawler in self.crawlers.items():
            if sites_config.get(site_name, {}).get('enabled', True):
                out[site_name] = crawler
            else:
                print(f"[{site_name}] 설정에서 비활성화됨 - 건너뜀")
        return out

    def _source_jobs(self, selected):
        """접속만 병행한다. 결과 판독과 DB 저장은 호출 스레드에 남긴다."""
        with ThreadPoolExecutor(max_workers=3) as pool:
            for group in _source_groups(selected):
                if self._stop_event.is_set():
                    return
                self._current_site_started_at = datetime.now()
                self._current_site = ', '.join(key for key, _ in group)
                if len(group) == 1:
                    yield *group[0], None
                    continue
                jobs = {pool.submit(self._run_crawler_with_timeout, key, c): (key, c)
                        for key, c in group}
                for job in as_completed(jobs):
                    yield *jobs[job], job

    def _crawl_and_save(self, crawlers_to_run, crawl_log, label, *, scheduled_slot=None):
        """
        사이트 순회 → 중복 제거 → 저장 → 로그 갱신 → 후처리.

        예약 크롤(_run_crawl_job_locked)과 수동 크롤(_run_manual_crawl_locked)이 함께 쓴다.
        이 본문은 두 함수에 170줄씩 복사돼 있었고, 한쪽만 고쳐진 채 어긋나 있었다
        (묵은 Selenium 드라이버 정리가 예약 쪽에만 있었다). 고칠 곳을 한 군데로 둔다.
        앱 컨텍스트 안에서, 크롤 잠금을 잡은 상태로 불러야 한다.
        """
        all_tenders = []
        site_results = {}

        # Selenium 드라이버를 매 크롤 실행 전 초기화
        # — 이전 실행에서 열어둔 드라이버가 오래 유지되면(16시간 등) stale 상태가 되어
        #   driver.get()에서 무한대기가 발생함. 실행마다 새 드라이버를 사용해 방지.
        for key, crawler in self.crawlers.items():
            if key in self._workers and not self._workers[key].done():
                continue
            if hasattr(crawler, '_close_selenium_driver'):
                crawler._close_selenium_driver()

        # 진행률 초기화
        self._sites_done = 0
        self._sites_total = len(crawlers_to_run)
        last_success = _recent_successes(set(crawlers_to_run))
        today = datetime.now().date()
        self._since = {}
        for key, crawler in crawlers_to_run.items():
            last = last_success.get(key)
            if key == 'lh_service' and isinstance(crawler, NoticeCrawler):
                _restore_lh_dates(crawler)
            if isinstance(crawler, (RegionalBoardCrawler, NoticeCrawler)):
                # 짧은 주말 공백과 마지막 정상일을 포함한다. 옛 광진구 RSS의 성공은 무시한다.
                if key in ('gwangjin-gu', 'gn') and not last:
                    last = today - timedelta(days=7)
                self._since[key] = max(today - timedelta(days=21),
                                       min(last or today, today - timedelta(days=3)))
            elif isinstance(crawler, PublicEnterpriseCrawler):
                self._since[key] = last

        for site_name, crawler, job in self._source_jobs(crawlers_to_run):
            # 강제 중지 신호 확인
            if self._stop_event.is_set():
                print(f"[{label}] 중지 신호 수신 — 나머지 크롤러를 건너뜁니다.")
                break

            try:
                result, status = (job.result() if job is not None
                                  else self._run_crawler_with_timeout(site_name, crawler))
                site_elapsed = int((datetime.now() - self._current_site_started_at).total_seconds())

                # 불완전한 한 행이 다른 모든 기관의 저장까지 취소시키지 않도록 걸러 낸다.
                data = result.get('data') or []
                valid = [t for t in data if isinstance(t, dict) and t.get('tender_number')
                         and t.get('title') and t.get('source_site') and t.get('agency') is not None]
                if len(valid) != len(data):
                    result = {**result, 'data': valid, 'success': False,
                              'errors': [f'필수 정보가 없는 {len(data) - len(valid)}건 제외',
                                         *result.get('errors', [])]}
                info = _site_report(crawler, result, site_elapsed)
                site_results[site_name] = info
                if site_name in last_success:
                    info['last_success'] = last_success[site_name].isoformat()
                if isinstance(crawler, (RegionalBoardCrawler, NoticeCrawler)) and self._since.get(site_name):
                    info['since'] = self._since[site_name].isoformat()
                    if site_name in last_success and self._since[site_name] > last_success[site_name]:
                        info['warning'] = '조회 한도 이전의 미확인 기간이 있습니다.'
                        info['range_complete'] = info['success']
                if isinstance(crawler, (G2BApiCrawler, G2BPreSpecCrawler)):
                    since = today - timedelta(days=crawler.days_range)
                    info['since'] = since.isoformat()
                    if site_name in last_success and last_success[site_name] < since:
                        info['warning'] = '자동 조회 기간 이전에 공백이 있습니다. 과거 원문을 확인하세요.'
                        info['range_complete'] = info['success']

                if status == 'stopped':
                    break
                if status == 'timeout':
                    continue

                # 데이터가 있으면 오류가 있어도 저장 (부분 수집 허용)
                if result['data']:
                    for row in result['data']:
                        row['_site_key'] = site_name
                    all_tenders.extend(result['data'])
                if not result['success']:
                    print(f"[{site_name}] 경고 (부분 수집): {info['errors']}")

            except Exception as e:
                print(f"[{site_name}] 크롤링 실패: {_error_text(e)}")
                site_results[site_name] = {
                    'success': False,
                    'count': 0,
                    'errors': [_error_text(e)],
                }
            finally:
                self._sites_done += 1

        # 끝까지 돈 사이트의 브라우저를 닫는다 (다음 크롤까지 띄워 두지 않는다)
        self._close_finished_drivers(site_results)

        # 중복 제거
        unique_tenders, duplicate_count = mark_duplicates_in_db(
            self.app, all_tenders)

        # 기존 공고를 다시 읽지 않는다. 제목 확인 실패로 목록 저장까지 중단하지 않는다.
        if unique_tenders and not self._stop_event.is_set():
            from notice_intake import prepare_new_titles
            prepare_new_titles(db.engine, unique_tenders, site_results, self._stop_event.is_set)

        # DB에 저장 (신규 INSERT + 기존 UPDATE)
        new_count = 0
        update_count = 0
        all_by_number = {}
        for row in all_tenders:
            number = row.get('duplicate_of')
            if number and (number not in all_by_number or row['_site_key'] == 'g2b_api'):
                all_by_number[number] = row
        unique_numbers = {t['tender_number'] for t in unique_tenders if t.get('tender_number')}

        # 1) 신규 공고 INSERT
        for tender_data in unique_tenders:
            site_results[tender_data['_site_key']]['new_count'] += 1
            tender = Tender(
                title=tender_data['title'],
                agency=tender_data['agency'],
                demand_agency=tender_data.get('demand_agency'),
                tender_number=tender_data['tender_number'],
                announced_date=tender_data.get('announced_date'),
                deadline_date=tender_data.get('deadline_date'),
                opening_date=tender_data.get('opening_date'),
                estimated_price=tender_data.get('estimated_price'),
                bid_method=tender_data.get('bid_method'),
                status=tender_data.get('status', '일반'),
                is_sme_only=tender_data.get('is_sme_only', False),
                source_site=tender_data['source_site'],
                url=tender_data.get('url'),
                is_duplicate=tender_data.get('is_duplicate', False),
                extra_data=tender_data.get('extra_data'),
                business_number=tender_data.get('business_number'),
            )
            db.session.add(tender)
            new_count += 1

        # 2) 기존 공고 UPDATE — 주요 필드 갱신 (extra_data 유무와 무관하게 적용)
        update_numbers = [num for num, td in all_by_number.items()
                           if num not in unique_numbers]
        if update_numbers:
            existing_records = Tender.query.filter(
                Tender.tender_number.in_(update_numbers)).all()
            existing_map = {t.tender_number: t for t in existing_records}
            for num in update_numbers:
                td = all_by_number[num]
                ex = existing_map.get(num)
                if not ex:
                    continue
                if _refresh_notice(ex, td):
                    update_count += 1

        # 크롤링 로그 업데이트
        for info in site_results.values():
            info['duplicate_count'] = info['count'] - info.get('new_count', 0)
        crawl_log.completed_at = datetime.now()
        crawl_log.total_found = len(all_tenders)
        crawl_log.new_tenders = new_count
        crawl_log.site_results = json.dumps(
            site_results, ensure_ascii=False)
        if self._stop_event.is_set():
            crawl_log.status = 'stopped'
        elif not site_results or (not all_tenders and all(not s['success'] for s in site_results.values())):
            crawl_log.status = 'failed'
            crawl_log.error_message = '수집에 성공한 경로가 없습니다.'
        elif any(not s['success'] or s.get('warning') for s in site_results.values()):
            crawl_log.status = 'partial'
        else:
            crawl_log.status = 'completed'
        if scheduled_slot:
            # 확정된 정기 수집 회차에 한해 이번에 삽입한 공고번호를 동일 트랜잭션으로 남긴다.
            from digest_freshness import record
            record(crawl_log, scheduled_slot, unique_numbers)
        db.session.commit()

        if self._stop_event.is_set():
            print(f"[{label}] 크롤링 강제 중지됨")
        else:
            print(f"[{label}] 크롤링 결과 {crawl_log.status}")
        print(f"  - 총 수집: {len(all_tenders)}건")
        print(f"  - 새 공고: {new_count}건")
        print(f"  - 업데이트: {update_count}건")
        print(f"  - 중복 제거: {duplicate_count}건")

        # 크롤링 후 smb24 기관명 보정
        if 'smb24_api' in site_results:
            self._fix_smb24_agencies()

        # 새 공고 제목 벡터 저장 (사례 점수용). 실패해도 크롤 결과에는 영향이 없다
        _store_new_vectors()

        return {
            'status': crawl_log.status,
            'total_found': len(all_tenders),
            'new_tenders': new_count,
            'updated_tenders': update_count,
            'duplicate_count': duplicate_count,
            'site_results': site_results,
        }


    def _run_crawl_job_locked(self, scheduled_slot=None):
        """
        크롤링 작업 실행
        모든 사이트를 크롤링하고 결과를 DB에 저장
        """
        import threading as _threading
        self._stop_event.clear()
        self._crawl_thread = _threading.current_thread()
        self._is_crawling = True

        print(f"\n[스케줄러] 자동 크롤링 시작: {datetime.now()}")

        with self.app.app_context():
            # 크롤링 로그 생성
            crawl_log = CrawlLog(
                started_at=datetime.now(),
                status='running'
            )
            db.session.add(crawl_log)
            db.session.commit()

            try:

                # 설정에서 활성화된 사이트만 크롤링
                sites_config = collection_sites(settings_manager.get('crawl', {}))
                crawlers_to_run = self._enabled_crawlers(sites_config)
                self._crawl_and_save(crawlers_to_run, crawl_log, '스케줄러', scheduled_slot=scheduled_slot)

            except Exception as e:
                # 크롤링 실패
                self._mark_crawl_failed(crawl_log, e)

                print(f"[스케줄러] 크롤링 실패: {str(e)}")

            finally:
                self._is_crawling = False
                self._current_site = None

    def _run_manual_crawl_locked(self, sites=None):
        """
        수동 크롤링 실행

        Args:
            sites (list): 크롤링할 사이트 리스트 (None이면 전체)

        Returns:
            dict: 크롤링 결과
        """
        import threading as _threading
        self._stop_event.clear()
        self._crawl_thread = _threading.current_thread()
        self._is_crawling = True

        print(f"[수동 크롤링] 시작: {datetime.now()}")

        with self.app.app_context():
            crawl_log = CrawlLog(
                started_at=datetime.now(),
                status='running'
            )
            db.session.add(crawl_log)
            db.session.commit()

            try:

                # 설정에서 활성화된 사이트 가져오기
                sites_config = collection_sites(settings_manager.get('crawl', {}))

                # 크롤링할 사이트 결정
                crawlers_to_run = self._enabled_crawlers(sites_config)
                if sites is not None:
                    crawlers_to_run = {s: crawlers_to_run[s] for s in sites if s in crawlers_to_run}

                summary = self._crawl_and_save(crawlers_to_run, crawl_log, '수동 크롤링')
                return {'success': summary['status'] == 'completed', **summary}

            except Exception as e:
                self._mark_crawl_failed(crawl_log, e)

                print(f"[수동 크롤링] 실패: {str(e)}")

                return {
                    'success': False,
                    'error': str(e)
                }

            finally:
                self._is_crawling = False
                self._current_site = None

    def _load_crawlers(self):
        """설정에서 크롤러 동적 로드"""
        # sites_config 또는 sites 키 사용 (둘 다 확인)
        sites_config = collection_sites(settings_manager.get('crawl', {}))

        print(f"[스케줄러] 설정에서 로드된 사이트 수: {len(sites_config)}")
        print(f"[스케줄러] 사이트 목록: {list(sites_config.keys())}")

        for site_id, site_info in sites_config.items():
            # 레거시 크롤러가 있으면 우선 사용
            if site_id in self.legacy_crawlers:
                self.crawlers[site_id] = self.legacy_crawlers[site_id]
                print(f"[스케줄러] {site_id}: 레거시 크롤러 사용")
            else:
                # crawler_type에 따라 적절한 크롤러 생성
                crawler_type = site_info.get('crawler_type', 'generic')

                try:
                    if site_id in NOTICE_FEEDS:
                        self.crawlers[site_id] = NoticeCrawler(site_id, NOTICE_FEEDS[site_id])
                    elif site_id in REGIONAL_SITES:
                        self.crawlers[site_id] = RegionalBoardCrawler(site_info['name'], site_info)
                    elif site_id in ENTERPRISE_SITES:
                        self.crawlers[site_id] = PublicEnterpriseCrawler(site_info['name'], site_info)
                    elif crawler_type == 'api':
                        # API 크롤러 (나라장터 API 등)
                        crawler = G2BApiCrawler(
                            site_info.get('name', site_id), site_info)
                        self.crawlers[site_id] = crawler
                        print(f"[스케줄러] {site_id}: API 크롤러 생성")
                    elif crawler_type == 'pre_spec':
                        # 사전규격 API 크롤러 (나라장터 사전규격)
                        crawler = G2BPreSpecCrawler(
                            site_info.get('name', site_id), site_info)
                        self.crawlers[site_id] = crawler
                        print(f"[스케줄러] {site_id}: 사전규격 API 크롤러 생성")
                    elif crawler_type == 'smb24_api':
                        # 중소벤처 24 API 크롤러
                        crawler = SMB24ApiCrawler(site_info)
                        self.crawlers[site_id] = crawler
                        print(f"[스케줄러] {site_id}: 중소벤처 24 API 크롤러 생성")
                    elif crawler_type == 'rss':
                        # RSS 피드 크롤러
                        crawler = RSSCrawler(site_info.get('name', site_id), site_info)
                        self.crawlers[site_id] = crawler
                        print(f"[스케줄러] {site_id}: RSS 크롤러 생성")
                    elif crawler_type == 'kosmes':
                        # 중소벤처기업진흥공단 크롤러
                        crawler = KosmesCrawler(site_info)
                        self.crawlers[site_id] = crawler
                        print(f"[스케줄러] {site_id}: 중소벤처기업진흥공단 크롤러 생성")
                    elif crawler_type == 'sbiz24':
                        # 소상공인24 크롤러
                        crawler = Sbiz24Crawler(site_info)
                        self.crawlers[site_id] = crawler
                        print(f"[스케줄러] {site_id}: 소상공인24 크롤러 생성")
                    else:
                        # GenericCrawler 사용 (일반 웹 크롤링)
                        crawler = GenericCrawler(
                            site_info.get('name', site_id), site_info)
                        self.crawlers[site_id] = crawler
                        print(f"[스케줄러] {site_id}: 범용 크롤러 생성")
                except Exception as e:
                    print(f"[스케줄러] {site_id}: 크롤러 생성 실패 - {str(e)}")

        print(f"[스케줄러] 총 {len(self.crawlers)}개 크롤러 로드됨")

    def _fix_smb24_agencies(self):
        """
        중소벤처 24 공고 중 기관명이 비어있는 건을 bizinfo 페이지 스크래핑으로 보정.
        크롤링 완료 후 자동 실행되며, 수동 크롤링 후에도 호출됨.
        - 대상: source_site='중소벤처 24', agency='', url에 'bizinfo' 포함
        - ThreadPoolExecutor(15 workers)로 병렬 처리
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        try:
            from crawlers.smb24_api_crawler import SMB24ApiCrawler

            with self.app.app_context():
                targets = Tender.query.filter(
                    Tender.source_site == '중소벤처 24',
                    Tender.agency == '',
                    Tender.url.like('%bizinfo%')
                ).all()

                if not targets:
                    print("[SMB24 기관명 보정] 보정 대상 없음")
                    return

                print(f"[SMB24 기관명 보정] 보정 대상: {len(targets)}건 — 병렬 스크래핑 시작")

                _crawler = SMB24ApiCrawler({'service_key': ''})
                # 15개 동시 요청에 맞게 커넥션 풀 확장 (기본값 10 → 15)
                from requests.adapters import HTTPAdapter
                _adapter = HTTPAdapter(pool_connections=1, pool_maxsize=15)
                _crawler.session.mount('http://', _adapter)
                _crawler.session.mount('https://', _adapter)

                def _scrape(tender_id, url):
                    try:
                        return tender_id, _crawler._scrape_agency(url)
                    except Exception:
                        return tender_id, ''

                # 병렬 스크래핑
                id_to_agency = {}
                done = 0
                with ThreadPoolExecutor(max_workers=15) as executor:
                    futures = {
                        executor.submit(_scrape, t.id, t.url): t.id
                        for t in targets
                    }
                    for future in as_completed(futures):
                        tender_id, agency = future.result()
                        id_to_agency[tender_id] = agency
                        done += 1
                        if done % 30 == 0:
                            print(f"  [{done}/{len(targets)}] 스크래핑 중...")

                # DB 일괄 업데이트
                fixed = 0
                for tender in targets:
                    agency = id_to_agency.get(tender.id, '')
                    if agency:
                        tender.agency = agency[:100]
                        fixed += 1

                db.session.commit()
                print(f"[SMB24 기관명 보정] 완료: {fixed}/{len(targets)}건 보정")

        except Exception as e:
            print(f"[SMB24 기관명 보정] 실패: {e}")
            import traceback
            traceback.print_exc()

    def reload_crawlers(self):
        """크롤러 재로드 (설정 변경 시)"""
        print("[스케줄러] 크롤러 재로드 중...")
        self.crawlers = {}
        self._load_crawlers()
