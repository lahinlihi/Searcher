from datetime import datetime


def format_deadline(deadline, now=None):
    """표시만 달력 날짜 기준으로 계산한다. 정렬·필터는 기존 days_left를 쓴다."""
    if not deadline:
        return ''
    days = (deadline.date() - (now or datetime.now()).date()).days
    if days < 0:
        return f'마감 {-days}일 지남'
    return '오늘 마감' if days == 0 else f'D-{days}'
