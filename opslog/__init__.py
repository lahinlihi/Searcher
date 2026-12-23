"""운영 로그 — 서버에서 일어나는 일을 시각·수준·출처와 함께 남긴다 (docs/product-contract.md 6부).

쓰는 법:
    import opslog, logging
    log = opslog.get_logger('crawl')
    log.info('시작')
    opslog.event(log, logging.INFO, 'crawl.done', '크롤 완료', found=9751, new=413)

원칙: 로그 쓰기가 실패해도 본 작업은 계속된다. 비밀값은 남기지 않는다(opslog.redact).
"""
import logging

from .setup import ROOT


def maintenance(now=None, log_dir='logs'):
    """날마다 한 번: 보관 기한이 지난 로그 파일과 운영 기록을 지운다.

    일반 로그 30일, 오류·감사·작업 기록 180일. 해결되지 않은 오류 묶음은 기한이 지나도 남긴다.
    반환: {'files', 'errors', 'audit', 'jobs'} — 지운 수.
    """
    from datetime import datetime, timedelta
    from . import setup, store
    now = now or datetime.now(setup.KST)
    out = {'files': 0, 'errors': 0, 'audit': 0, 'jobs': 0}
    try:
        out['files'] = setup.purge_old(log_dir, now=now.replace(tzinfo=None))
        cut = (now - timedelta(days=setup.KEEP_DAYS_ERROR)).isoformat(timespec='seconds')
        conn = store.connect()
        try:
            for key, table, where in (('errors', 'error_events', "status='resolved' AND last_seen < ?"),
                                      ('audit', 'audit_log', 'ts < ?'),
                                      ('jobs', 'job_runs_all', 'started_at < ?')):
                if store.has_table(conn, table):
                    out[key] = conn.execute(f'DELETE FROM {table} WHERE {where}', (cut,)).rowcount
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        try:
            get_logger('ops').warning(f'정리 작업 실패: {type(e).__name__}: {e}')
        except Exception:
            pass
    return out


def get_logger(name):
    return logging.getLogger(f'{ROOT}.{name}')


def event(logger, level, event, msg='', **fields):
    """사건 이름과 추가 값을 붙여 한 줄 남긴다. 추가 값은 JSON 줄의 extra 로 들어간다."""
    try:
        logger.log(level, msg or event, extra={'hs_event': event, 'hs_extra': fields})
    except Exception:
        pass
