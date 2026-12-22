"""정기 수집과 같은 트랜잭션에 신규 번호를 남긴다. 공고 추가 수집은 하지 않는다."""
from datetime import timedelta
import json
import logging

from flask import current_app, has_app_context
from sqlalchemy import text

from database import db


def crawl_times():
    """설정 화면과 뉴스 준비가 정기 수집기의 설정을 그대로 따른다."""
    worker = getattr(current_app, 'crawler_scheduler', None) if has_app_context() else None
    if worker:
        times = worker._get_crawl_times()
    else:
        from settings_manager import settings_manager
        times = settings_manager.get('crawl.times', []) or ['09:00', '13:00']
    return sorted({t.zfill(5) for t in times if isinstance(t, str)})


def record(log, slot, numbers):
    """부분 성공도 저장한다. 발송 준비 실패가 공고 저장 실패로 이어지지 않게 분리한다."""
    if not slot or not log.completed_at or log.status not in ('completed','partial'):
        return
    day = log.started_at.date()
    try:
        with db.session.begin_nested():
            db.session.execute(text("""
                INSERT INTO digest_batches(day,slot,crawl_id,completed_at,partial,new_numbers)
                VALUES(:day,:slot,:id,:finished,:partial,:numbers)
                ON CONFLICT(day,slot) DO NOTHING
            """), dict(day=str(day), slot=slot, id=log.id,
                       finished=log.completed_at.isoformat(' ',timespec='seconds'),
                       partial=log.status=='partial', numbers=json.dumps(sorted(numbers),ensure_ascii=False)))
            db.session.execute(text("DELETE FROM digest_batches WHERE day<:cutoff"),
                               dict(cutoff=str(day-timedelta(days=2))))
    except Exception as exc:
        logging.getLogger(__name__).warning('정기 수집 %s 메일 준비 실패 (%s)', log.id, type(exc).__name__)


def latest(c, now):
    """이전에 완료된 회차를 서버 재시작 뒤에도 조회하되 당일의 최신 회차만 처리한다."""
    return c.execute("""SELECT * FROM digest_batches WHERE day=? AND completed_at<=?
                        ORDER BY slot DESC LIMIT 1""",
                     (str(now.date()), now.isoformat(' ',timespec='seconds'))).fetchone()


def caption(batch):
    message = f"{batch['slot']} 정기 수집 · {batch['completed_at'][:16]} 저장 완료 (한국 시간)"
    if batch['partial']:
        message += ' · 일부 수집처에 오류가 있어 확인된 공고만 담았습니다.'
    return message
