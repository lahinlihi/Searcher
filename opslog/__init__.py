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


def get_logger(name):
    return logging.getLogger(f'{ROOT}.{name}')


def event(logger, level, event, msg='', **fields):
    """사건 이름과 추가 값을 붙여 한 줄 남긴다. 추가 값은 JSON 줄의 extra 로 들어간다."""
    try:
        logger.log(level, msg or event, extra={'hs_event': event, 'hs_extra': fields})
    except Exception:
        pass
