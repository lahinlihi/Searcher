# -*- coding: utf-8 -*-
"""
뉴스레터 템플릿 + 발송

설계 근거
  - 전원 동일 1종 발송(2026-09-22 확정). 시사점은 공통으로 1회 생성하므로
    구독자가 늘어도 AI 호출은 하루 1회로 고정된다.
  - 승인된 시사점만 실린다. 검수 화면에서 approved 로 바뀐 것만 대상.
  - 참고 브리핑(2026-09-23 수령) 구조를 차용: 동향 / 시사점 2단,
    출처·날짜 명기, 말미 고지문.

저작권 경계 — 코드로 강제
  관련 기사는 insight/hr_news 의 render_for_newsletter() 가 반환하는
  제목·출처·링크·발행일만 싣는다. 패시지(본문 조각)는 이 모듈로 넘어오지 않는다.

Outlook 호환
  Outlook 은 flexbox·grid·외부 스타일시트를 무시한다. 표 기반 레이아웃과
  인라인 스타일만 쓰고, 폭은 width 속성으로도 함께 지정한다.

사용:
    python newsletter.py --preview               # HTML 파일로 미리보기 저장
    python newsletter.py --test you@example.com  # 테스트 발송
    python newsletter.py --subscribers           # 구독자 목록
"""
import argparse
import html as _html
import json
import os
import re
import secrets
import smtplib
import sys
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr

BASE = os.path.dirname(os.path.abspath(__file__))
KST = timezone(timedelta(hours=9))

SETTINGS_PATH = os.path.join(BASE, 'data', 'settings.json')

# 인증이 막혔을 때의 안내. 535 는 "아이디/비번이 틀렸다" 가 아니라
# "이 비밀번호로는 SMTP 를 열어주지 않는다" 인 경우가 대부분이라, 서비스마다
# 무엇을 발급받아야 하는지 화면에서 바로 알려준다.
AUTH_HINT = {
    'gmail': ('Gmail 은 계정 비밀번호가 아니라 앱 비밀번호가 필요합니다. '
              'Google 계정 → 보안 → 2단계 인증 → 앱 비밀번호'),
    'naver': ('네이버는 계정 비밀번호가 아니라 애플리케이션 비밀번호가 필요합니다. '
              '네이버 내정보 → 보안설정 → 2단계 인증 [관리] → 애플리케이션 '
              '비밀번호 관리에서 발급하세요. '
              '그리고 메일 환경설정 → POP3/IMAP 설정에서 '
              'POP3/SMTP 와 IMAP/SMTP 를 모두 "사용함" 으로 두어야 합니다.'),
    'daum':  ('다음은 메일 환경설정 → IMAP/POP3 에서 사용을 켜야 하고, '
              '2단계 인증을 쓰면 앱 비밀번호가 필요합니다.'),
    'outlook': 'Outlook 은 계정 비밀번호를 사용합니다. 조직 계정이면 관리자 정책을 확인하세요.',
}

SMTP_PRESETS = {
    'gmail':   {'server': 'smtp.gmail.com',        'port': 587, 'ssl': False},
    'naver':   {'server': 'smtp.naver.com',        'port': 587, 'ssl': False},
    'daum':    {'server': 'smtp.daum.net',         'port': 465, 'ssl': True},
    'outlook': {'server': 'smtp-mail.outlook.com', 'port': 587, 'ssl': False},
}

# 아이디만 적어도 되는 서비스가 있어 입력이 갈린다. 그대로 두면 보내는 메일의
# From 이 "오늘의 브리핑 <lahinlihi1>" 처럼 주소가 아닌 값이 되어 수신 서버가
# 거부한다. 로그인에는 아이디만 써도 되지만 From 에는 전체 주소가 필요하다.
SERVICE_DOMAIN = {'gmail': 'gmail.com', 'naver': 'naver.com', 'daum': 'daum.net'}


def normalize_user(user, service):
    """아이디만 들어오면 서비스 도메인을 붙여 전체 주소로 만든다."""
    user = (user or '').strip()
    dom = SERVICE_DOMAIN.get(service)
    if user and dom and '@' not in user:
        return f'{user}@{dom}'
    return user

# 말미 고지문 — 참고 브리핑이 책임을 한정한 방식.
# 행동 제안을 빼는 대신 자료의 성격을 명시한다.
DISCLAIMER = ('본 자료는 공개된 정부 발표 및 언론 보도를 바탕으로 '
              '경영 참고용으로 정리한 것입니다. 기사 본문은 포함하지 않으며 '
              '제목과 출처만 싣습니다.')


def esc(s):
    return _html.escape(str(s or ''), quote=True)


def _settings():
    try:
        with open(SETTINGS_PATH, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _cfg(path, default=None):
    cur = _settings()
    for part in path.split('.'):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur if cur not in (None, '') else default


# ════════════════════════════════════════════════════════════ 저장소

SCHEMA = """
CREATE TABLE IF NOT EXISTS newsletter_subscribers (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    email             TEXT NOT NULL UNIQUE,
    name              TEXT,
    company           TEXT,
    status            TEXT NOT NULL DEFAULT 'active',   -- active / unsubscribed
    consent_at        TEXT,       -- 수신동의 일시
    consent_source    TEXT,       -- 동의 경로 (신청폼/담당자등록 등)
    consent_ip        TEXT,       -- 동의 시점 IP
    unsubscribe_token TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    unsubscribed_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_subs_status ON newsletter_subscribers(status);

CREATE TABLE IF NOT EXISTS newsletter_sends (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date        TEXT NOT NULL,
    kind            TEXT NOT NULL,          -- test / real
    subject         TEXT NOT NULL,
    recipient_count INTEGER NOT NULL DEFAULT 0,
    success_count   INTEGER NOT NULL DEFAULT 0,
    fail_count      INTEGER NOT NULL DEFAULT 0,
    sent_by         TEXT,
    sent_at         TEXT NOT NULL,
    detail          TEXT
);
CREATE INDEX IF NOT EXISTS idx_sends_run ON newsletter_sends(run_date DESC);
"""


def ensure_schema(conn):
    conn.executescript(SCHEMA)
    conn.commit()


class Unsubscribed(Exception):
    """수신거부한 주소를 재동의 확인 없이 다시 등록하려 했다."""


def add_subscriber(conn, email, name=None, company=None,
                   consent_source='관리자 등록', consent_ip=None,
                   reconsent=False):
    """
    구독자 등록 — 수신동의 기록을 함께 남긴다(법적 근거).

    수신거부한 주소는 reconsent=True 일 때만 되살린다. 같은 주소를 다시
    등록하는 것만으로 조용히 활성화되면, 본인이 거부했는데 메일이 다시 간다.
    """
    ensure_schema(conn)
    prev = conn.execute(
        'SELECT status, unsubscribed_at FROM newsletter_subscribers '
        'WHERE email=?', (email.strip().lower(),)).fetchone()
    if prev is not None and prev['status'] == 'unsubscribed' and not reconsent:
        raise Unsubscribed(
            f"{(prev['unsubscribed_at'] or '')[:10]} 에 수신거부한 주소입니다. "
            "본인의 재동의를 받은 경우에만 다시 등록하세요.")
    now = datetime.now(KST).isoformat(timespec='seconds')
    token = secrets.token_urlsafe(24)
    conn.execute(
        """INSERT INTO newsletter_subscribers
           (email, name, company, status, consent_at, consent_source,
            consent_ip, unsubscribe_token, created_at)
           VALUES (?,?,?,'active',?,?,?,?,?)
           ON CONFLICT(email) DO UPDATE SET
             status='active', name=COALESCE(excluded.name, name),
             company=COALESCE(excluded.company, company),
             consent_at=excluded.consent_at,
             consent_source=excluded.consent_source,
             unsubscribed_at=NULL""",
        (email.strip().lower(), name, company, now, consent_source,
         consent_ip, token, now))
    conn.commit()
    return conn.execute('SELECT * FROM newsletter_subscribers WHERE email=?',
                        (email.strip().lower(),)).fetchone()


def unsubscribe(conn, token):
    ensure_schema(conn)
    now = datetime.now(KST).isoformat(timespec='seconds')
    cur = conn.execute(
        "UPDATE newsletter_subscribers SET status='unsubscribed', "
        "unsubscribed_at=? WHERE unsubscribe_token=? AND status='active'",
        (now, token))
    conn.commit()
    return cur.rowcount > 0


def remove_subscriber(conn, subscriber_id):
    """잘못 등록한 구독자를 지운다. 반환: 'deleted' / 'not_found' / 'unsubscribed'.

    수신거부한 주소는 지우지 않는다. 그 기록이 있어야 같은 주소를 재동의 확인 없이
    다시 등록하는 것을 막을 수 있다 (add_subscriber 의 Unsubscribed).
    """
    ensure_schema(conn)
    row = conn.execute('SELECT status FROM newsletter_subscribers WHERE id=?',
                       (subscriber_id,)).fetchone()
    if row is None:
        return 'not_found'
    if row['status'] == 'unsubscribed':
        return 'unsubscribed'
    conn.execute('DELETE FROM newsletter_subscribers WHERE id=?', (subscriber_id,))
    conn.commit()
    return 'deleted'


def active_subscribers(conn):
    ensure_schema(conn)
    return conn.execute(
        "SELECT * FROM newsletter_subscribers WHERE status='active' "
        "ORDER BY id").fetchall()


# ════════════════════════════════════════════════════════════ 발송 데이터 구성

def build(conn, run_date=None, statuses=('approved',)):
    """
    발송 데이터 구성.

    기본은 승인된(approved) 시사점만이다. 관련 기사는 제목·출처·링크만 싣는다.

    statuses 를 넓히는 것은 **미리보기 전용**이다. 승인 전 모습을 보려면
    화면에서 확인하고 싶은 것이 사람의 자연스러운 요구인데, 그것 때문에
    승인 게이트를 열 수는 없다. 그래서 인자로 분리하고 기본값을 좁게 두었다.
    send_test()·send_all() 은 이 인자를 넘기지 않으므로 발송 경로는 그대로
    승인분만 탄다.
    """
    import hr_news
    import insight
    insight.ensure_schema(conn)

    st = tuple(statuses) or ('approved',)
    ph = ','.join('?' * len(st))
    if not run_date:
        row = conn.execute(
            f"SELECT run_date FROM daily_insights WHERE status IN ({ph}) "
            f"ORDER BY run_date DESC LIMIT 1", st).fetchone()
        if not row:
            return None
        run_date = row['run_date']

    rows = conn.execute(
        f"SELECT * FROM daily_insights WHERE run_date=? AND status IN ({ph}) "
        f"ORDER BY id", (run_date, *st)).fetchall()
    if not rows:
        return None

    # 주제 설정을 켠 경우 노출 수만큼만 싣는다 (줄여도 지우지 않는다 — 늘리면 되돌아온다)
    try:
        import topic_focus
        _f = topic_focus.get_focus()
        if topic_focus.is_active(_f):
            rows = rows[:_f['count']]
    except Exception as e:
        print(f'[뉴스레터] 노출 수 제한 생략: {e}', flush=True)

    sections = []
    for r in rows:
        d = dict(r)
        points = json.loads(d.get('points') or '[]')
        # 근거 표기 [1,2] 는 내부 검증용 — 발송물에서는 제거한다
        points = [re.sub(r'\s*\[[\d,\s]+\]', '', p).strip() for p in points]
        synthesis = re.sub(r'\s*\[[\d,\s]+\]', '',
                           d.get('synthesis') or '').strip()
        closing = re.sub(r'\s*\[[\d,\s]+\]', '',
                         d.get('closing') or '').strip()

        # 관련 기사 = 이 시사점을 만들 때 실제로 읽힌 기사. 생성 당시 재료가
        # 없는 옛 데이터만 토픽 단어 검색으로 대신한다.
        articles = _articles_from_material(conn, d, hr_news, limit=4)
        if articles is None:
            articles = _articles_for(conn, d['topic'], hr_news, limit=4)
        sections.append({
            'category': d.get('category') or '',
            'headline': d.get('headline') or '',
            'points': [p for p in points if p],
            'synthesis': synthesis,
            'closing': closing,
            'articles': articles,
        })

    # 입찰동향 — 조건 설정기(tender_brief)의 활성 프리셋을 그대로 쓴다.
    # 실패해도 HR뉴스는 나가야 하므로 예외를 삼킨다.
    tenders = None
    try:
        import tender_brief
        # 저장본을 쓴다 — 미리보기·테스트 발송·정식 발송이 같은 목록을 싣는다
        tb = tender_brief.build_section_cached(conn)
        # '외 N건' 페이지에 보여 줄 구분별 전체 목록(all)이 없는 예전 저장본이면 다시 계산한다
        if any(x.get('available', 0) > len(x.get('items') or []) and 'all' not in x
               for x in (tb.get('sections') or [])):
            tb = tender_brief.build_section_cached(conn, force=True)
        if tb['items']:
            tenders = tb
    except Exception as e:
        print(f'[뉴스레터] 입찰동향 섹션 생략: {type(e).__name__}: {e}')

    return {'run_date': run_date, 'sections': sections, 'tenders': tenders}


def _articles_from_material(conn, row, hr_news, limit=4):
    """
    시사점의 근거가 된 기사 — 제목·출처·링크·날짜만.

    생성할 때 daily_insights.material 에 (번호, 출처, 제목, 본문 조각)을
    남겨 두었다. 그 출처·제목으로 hr_news 에서 링크를 되찾는다.
    토픽 단어로 다시 검색하면('AI 인재' → 제목에 'AI' 가 든 아무 기사) 시사점과
    무관한 기사가 '관련 기사'로 실리고, 열 때마다 목록이 바뀐다.

    본문에서 인용 표기 [1,5] 로 실제 쓰인 기사를 먼저 싣고, 남는 자리에
    나머지 재료를 싣는다. 재료가 저장되지 않은 옛 데이터면 None 을 돌려준다.
    """
    try:
        material = json.loads(row.get('material') or '[]')
    except Exception:
        material = []
    if not material:
        return None

    texts = []
    try:
        texts += json.loads(row.get('points') or '[]')
    except Exception:
        pass
    texts += [row.get('synthesis') or '', row.get('closing') or '']
    cited = []
    for t in texts:
        for grp in re.findall(r'\[([\d,\s]+)\]', t or ''):
            for n in re.findall(r'\d+', grp):
                if int(n) not in cited:
                    cited.append(int(n))

    by_n = {m.get('n'): m for m in material}
    ordered = [by_n[n] for n in cited if n in by_n]
    ordered += [m for m in material if m.get('n') not in cited]

    out, seen = [], set()
    for m in ordered:
        r = conn.execute(
            """SELECT title, source, original_link, pub_date, tier
               FROM hr_news WHERE title=? AND source=?
               ORDER BY pub_date DESC LIMIT 1""",
            (m.get('title'), m.get('source'))).fetchone()
        if r is None or r['original_link'] in seen:
            continue
        seen.add(r['original_link'])
        out.append(hr_news.render_for_newsletter(dict(r)))
        if len(out) >= limit:
            break
    return out


def _articles_for(conn, topic, hr_news, limit=4):
    """
    토픽 관련 기사 — 제목·출처·링크·날짜만. (재료가 없는 옛 데이터용)

    hr_news.render_for_newsletter() 를 거치므로 패시지는 반환되지 않는다.
    """
    terms = [t for t in re.split(r'\s+', topic or '') if len(t) >= 2]
    if not terms:
        return []
    where = ' OR '.join(['title LIKE ?'] * len(terms))
    rows = conn.execute(
        f"""SELECT title, source, original_link, pub_date, tier
            FROM hr_news
            WHERE is_noise=0 AND ({where})
            ORDER BY tier ASC, pub_date DESC LIMIT ?""",
        [f'%{t}%' for t in terms] + [limit]).fetchall()
    return [hr_news.render_for_newsletter(dict(r)) for r in rows]


# ════════════════════════════════════════════════════════════ 템플릿

# 사이트(static/css/hs-theme.css)와 같은 색 — 메일을 열면 하이서치가 보낸 것임이 보이게.
_BRAND = '#FF5B14'          # 주황: 띠·선 같은 면에 쓴다
_BRAND_INK = '#C2410C'      # 짙은 주황: 글자에 쓴다 (흰 바탕에서 읽히는 대비)
_BRAND_SOFT = '#FFF1EA'     # 옅은 주황: 바탕
_INK = '#1C1D21'
_SUB = '#666C77'
_LINE = '#E1E4E8'
_SURFACE = '#F4F5F7'
LOGO_W, LOGO_H = 220, 28    # 메일에 보이는 로고 크기 (파일은 2배 해상도)


def _section_html(i, s):
    points = ''.join(
        f'<tr><td valign="top" width="14" style="padding:3px 6px 3px 0;'
        f'color:{_SUB};font-size:13px;line-height:1.7;">·</td>'
        f'<td style="padding:3px 0;color:{_INK};font-size:13.5px;'
        f'line-height:1.75;">{esc(p)}</td></tr>'
        for p in s['points'])

    synth = ''
    if s['synthesis']:
        synth = (
            f'<tr><td style="padding:12px 0 0;">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
            f'<tr><td style="background:{_BRAND_SOFT};border-left:3px solid {_BRAND};'
            f'padding:11px 14px;color:{_INK};font-size:13.5px;line-height:1.75;">'
            f'<strong style="color:{_BRAND_INK};">시사점</strong><br>{esc(s["synthesis"])}'
            f'</td></tr></table></td></tr>')

    closing = ''
    if s['closing']:
        closing = (
            f'<tr><td style="padding:10px 0 0;color:{_SUB};font-size:12.5px;'
            f'line-height:1.7;">{esc(s["closing"])}</td></tr>')

    arts = ''
    if s['articles']:
        rows = ''.join(
            f'<tr><td style="padding:2px 0;font-size:12px;line-height:1.65;">'
            f'<a href="{esc(a["link"])}" style="color:{_INK};text-decoration:none;">'
            f'{esc(a["title"])}</a> '
            f'<span style="color:#8C99A5;">{esc(a["source"])}'
            f'{" · " + esc((a["pub_date"] or "")[:10]) if a.get("pub_date") else ""}</span>'
            f'</td></tr>'
            for a in s['articles'])
        arts = (
            f'<tr><td style="padding:12px 0 0;">'
            f'<div style="color:{_SUB};font-size:11px;font-weight:bold;'
            f'letter-spacing:0.06em;padding-bottom:5px;">관련 기사</div>'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
            f'{rows}</table></td></tr>')

    return f'''
<tr><td style="padding:20px 24px;border-top:1px solid {_LINE};">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
    <tr><td style="padding-bottom:4px;">
      <span style="display:inline-block;background:{_BRAND_SOFT};color:{_BRAND_INK};
        font-size:11px;font-weight:bold;padding:2px 7px;border-radius:3px;">
        {esc(s['category'])}</span>
    </td></tr>
    <tr><td style="padding:2px 0 10px;color:{_INK};font-size:16px;
      font-weight:bold;line-height:1.45;">{i}. {esc(s['headline'])}</td></tr>
    <tr><td>
      <div style="color:{_SUB};font-size:11px;font-weight:bold;
        letter-spacing:0.06em;padding-bottom:5px;">동향</div>
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
        {points}
      </table>
    </td></tr>
    {synth}
    {closing}
    {arts}
  </table>
</td></tr>'''


def _tender_rows(items):
    """공고 목록 행. 번호는 구분 안에서 1부터 다시 센다."""
    return ''.join(
        f'<tr><td valign="top" width="16" style="padding:5px 6px 5px 0;'
        f'color:{_SUB};font-size:12px;">{i}</td>'
        f'<td style="padding:5px 0;">'
        f'<div style="color:{_INK};font-size:13px;line-height:1.55;">'
        + (f'<a href="{esc(it["url"])}" style="color:{_INK};text-decoration:none;">'
           f'{esc(it["title"])}</a>' if it.get('url') else esc(it['title']))
        + f'</div>'
        f'<div style="color:#8C99A5;font-size:11.5px;padding-top:2px;">'
        f'{esc(it["agency"])}'
        + (f' &middot; {it["price"]}억' if it.get('price') else ' &middot; 금액 미공개')
        + (f' &middot; 마감 {esc(it["deadline"])}' if it.get('deadline') else '')
        + f'</div></td></tr>'
        for i, it in enumerate(items, 1))


# 구분별 한 줄 설명 — 받는 쪽이 '이게 나한테 뭔가' 를 바로 알게 한다.
_SECTION_NOTE = {
    'pre':     '발주 전 단계. 규격에 의견을 낼 수 있는 기간임',
    'normal':  '입찰이 열린 공고. 용역업체를 찾는 건임',
    'support': '기업이 직접 신청해 수혜자가 되는 사업임',
}


def tenders_list_url(run_date):
    """메일의 '외 N건' 이 가리키는 전체 목록 페이지 (로그인 없이 열린다, 7일 보관)."""
    base = (_cfg('newsletter.base_url') or 'https://ht-search.com').rstrip('/')
    return f'{base}/newsletter/tenders/{run_date}'


def archive_tenders(conn, data, kind):
    """보내는(또는 미리 보는) 메일의 입찰동향 전체 목록을 발행일로 보관한다. 실패해도 발송은 계속한다."""
    try:
        import tender_brief
        if data and data.get('tenders'):
            tender_brief.archive_brief(conn, data['run_date'], data['tenders'], kind=kind)
    except Exception as e:
        print(f'[뉴스레터] 입찰동향 전체 목록 보관 실패: {type(e).__name__}: {e}')


def _tenders_html(tb, more_url=None):
    """입찰동향 — 사전규격 / 일반공고 / 지원사업 세 구분.

    구분을 나누는 이유는 받는 쪽의 행동이 다르기 때문이다. 사전규격은
    의견 제출, 일반공고는 입찰 참여, 지원사업은 신청이다. 한 덩어리로
    섞으면 어느 것이 어느 경우인지 제목만 보고는 알 수 없다.

    각 구분 안에서는 적합도 점수(공고검색기와 동일한 scoring.py) 내림차순이다.
    공공 공고이므로 제목·기관·금액·마감을 그대로 실어도 저작권 제약이 없다.
    """
    if not tb or not tb.get('items'):
        return ''

    # 구분 정보가 없는 구버전 데이터는 한 덩어리로 렌더한다
    secs = [x for x in (tb.get('sections') or []) if x.get('items')]
    if not secs:
        secs = [{'label': '오늘의 입찰동향', 'key': None,
                 'items': tb['items'], 'available': tb.get('count', 0)}]

    blocks = []
    for sec in secs:
        note = _SECTION_NOTE.get(sec.get('key'), '')
        more = ''
        if sec.get('available', 0) > len(sec['items']):
            rest = f'외 {sec["available"] - len(sec["items"])}건'
            if more_url and sec.get('key'):
                # 누르면 그 구분의 전체 목록이 열린다 (보낸 날 그대로, 7일 보관)
                rest = (f'<a href="{esc(more_url)}?section={esc(sec["key"])}" '
                        f'style="color:{_BRAND_INK};text-decoration:underline;">{rest} 모두 보기</a>')
            more = (f'<tr><td colspan="2" style="padding:7px 0 0;color:{_SUB};'
                    f'font-size:11.5px;">{rest}</td></tr>')
        blocks.append(f"""
  <div style="padding-top:14px;">
    <div style="color:{_INK};font-size:13px;font-weight:bold;padding-bottom:2px;">
      {esc(sec['label'])}
      <span style="color:{_SUB};font-size:11.5px;font-weight:normal;">
        {len(sec['items'])}건</span></div>
    {f'<div style="color:{_SUB};font-size:11.5px;padding-bottom:6px;">{note}</div>' if note else ''}
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
      {_tender_rows(sec['items'])}{more}
    </table>
  </div>""")

    total = sum(len(x['items']) for x in secs)
    return f"""
<tr><td style="padding:20px 24px;border-top:1px solid {_LINE};">
  <div style="color:{_BRAND_INK};font-size:11.5px;font-weight:bold;
    letter-spacing:0.08em;padding-bottom:3px;">오늘의 입찰동향</div>
  <div style="color:{_SUB};font-size:11.5px;">
    관심 분야 적합도가 높은 순으로 {total}건</div>
  {''.join(blocks)}
</td></tr>"""


def render_html(data, unsubscribe_url=None, is_test=False, consent_at=None):
    """메일 HTML 생성 — 표 기반, 인라인 스타일 (Outlook 호환)"""
    d = datetime.strptime(data['run_date'], '%Y-%m-%d')
    week = '월화수목금토일'[d.weekday()]
    date_label = f"{d.year}년 {d.month}월 {d.day}일 {week}요일"

    sections = ''.join(_section_html(i, s)
                       for i, s in enumerate(data['sections'], 1))
    tenders_block = _tenders_html(data.get('tenders'), more_url=tenders_list_url(data['run_date']))
    base = (_cfg('newsletter.base_url') or 'https://ht-search.com').rstrip('/')
    carries = ' / '.join(x for x, on in (('HR 뉴스', sections), ('입찰동향', tenders_block)) if on) or '브리핑'

    test_banner = ''
    if is_test:
        test_banner = (
            '<tr><td style="background:#7A2E14;color:#ffffff;padding:9px 24px;'
            'font-size:12.5px;line-height:1.6;">'
            '<strong>테스트 발송</strong> — 실제 구독자에게는 발송되지 않았습니다.'
            '</td></tr>')

    unsub = ''
    if unsubscribe_url:
        unsub = (f' &middot; <a href="{esc(unsubscribe_url)}" '
                 f'style="color:{_SUB};text-decoration:underline;">수신거부</a>')
    consent = ''
    if consent_at:
        consent = f' &middot; 수신동의 {esc(consent_at[:10])}'

    return f'''<!DOCTYPE html>
<html lang="ko"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>HIGH-SEARCH {esc(data['run_date'])} {esc(carries)}</title>
</head>
<body style="margin:0;padding:0;background:{_SURFACE};">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
       style="background:{_SURFACE};">
<tr><td align="center" style="padding:20px 10px;">

<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"
       style="width:600px;max-width:600px;background:#ffffff;
              border:1px solid {_LINE};border-radius:4px;
              font-family:'Malgun Gothic','맑은 고딕',Arial,sans-serif;">

  {test_banner}

  <tr><td height="5" style="background:{_BRAND};height:5px;line-height:5px;font-size:0;">&nbsp;</td></tr>
  <tr><td style="background:#ffffff;padding:20px 24px 16px;border-bottom:1px solid {_LINE};">
    <a href="{esc(base)}" style="text-decoration:none;">
      <img src="{esc(base)}/static/img/logo-mail.png" alt="HIGH-SEARCH" width="{LOGO_W}" height="{LOGO_H}"
           style="display:block;border:0;outline:none;width:{LOGO_W}px;height:{LOGO_H}px;
                  color:{_INK};font-size:22px;font-weight:bold;font-style:italic;letter-spacing:0.02em;"></a>
    <div style="color:{_INK};font-size:14px;font-weight:bold;padding-top:12px;">
      {esc(date_label)}
      <span style="color:{_BRAND_INK};">&nbsp;{esc(carries)}</span></div>
    <div style="color:{_SUB};font-size:12.5px;padding-top:3px;">
      기업 인사담당자를 위한 일일 브리핑</div>
  </td></tr>

  {sections}
  {tenders_block}

  <tr><td style="background:{_SURFACE};padding:16px 24px;border-top:1px solid {_LINE};">
    <div style="color:{_SUB};font-size:11.5px;line-height:1.75;">
      {esc(DISCLAIMER)}
    </div>
    <div style="color:#8C99A5;font-size:11px;line-height:1.7;padding-top:8px;">
      이 메일은 <a href="{esc(base)}" style="color:#8C99A5;text-decoration:underline;">HIGH-SEARCH</a>가 수신을 신청하신 분께 보냅니다{consent}{unsub}
    </div>
  </td></tr>

</table>
</td></tr></table>
</body></html>'''


def subject_for(data):
    """제목은 누가(HIGH-SEARCH) 언제 무엇을 보내는지만 적는다 — 받는 사람이 발신처를 바로 알아보게.

    예: "[HIGH-SEARCH] 2026.11.26. HR 뉴스 / 입찰동향". 실리지 않은 것은 적지 않는다.
    """
    d = datetime.strptime(data['run_date'], '%Y-%m-%d')
    parts = []
    if data.get('sections'):
        parts.append('HR 뉴스')
    if (data.get('tenders') or {}).get('items'):
        parts.append('입찰동향')
    return f'[HIGH-SEARCH] {d.year}.{d.month:02d}.{d.day:02d}. ' + ' / '.join(parts or ['브리핑'])


# ════════════════════════════════════════════════════════════ 발송

def smtp_config():
    """settings.json 의 newsletter.smtp 우선, 없으면 email 설정 폴백."""
    svc = _cfg('newsletter.smtp.service') or _cfg('email.service') or 'gmail'
    preset = SMTP_PRESETS.get(svc, SMTP_PRESETS['gmail'])
    return {
        'service': svc,
        'server': _cfg('newsletter.smtp.server') or preset['server'],
        'port': int(_cfg('newsletter.smtp.port') or preset['port']),
        'ssl': bool(_cfg('newsletter.smtp.ssl', preset['ssl'])),
        'user': _cfg('newsletter.smtp.user') or _cfg('email.sender'),
        'password': _cfg('newsletter.smtp.password') or _cfg('email.password'),
        'from_name': _cfg('newsletter.from_name') or 'HIGH-SEARCH',
        'base_url': (_cfg('newsletter.base_url') or 'https://ht-search.com').rstrip('/'),
    }


def _send_one(cfg, to_email, subject, html):
    msg = MIMEMultipart('alternative')
    msg['Subject'] = subject
    # 한글 이름을 f-string 으로 붙이면 "이름 <주소>" 전체가 base64 로 인코딩되어
    # 주소가 사라진다 → 네이버가 553 5.7.2 (not a valid RFC-5322 address) 로 거부.
    # formataddr 는 이름만 인코딩하고 <주소> 는 그대로 둔다.
    msg['From'] = formataddr(
        (cfg['from_name'], normalize_user(cfg['user'], cfg['service'])), 'utf-8')
    msg['To'] = to_email
    msg.attach(MIMEText(html, 'html', 'utf-8'))

    if cfg['ssl']:
        with smtplib.SMTP_SSL(cfg['server'], cfg['port'], timeout=30) as s:
            s.login(cfg['user'], cfg['password'])
            s.send_message(msg)
    else:
        with smtplib.SMTP(cfg['server'], cfg['port'], timeout=30) as s:
            s.starttls()
            s.login(cfg['user'], cfg['password'])
            s.send_message(msg)


def _log_send(conn, run_date, kind, subject, total, ok, fail, sent_by, detail):
    ensure_schema(conn)
    conn.execute(
        """INSERT INTO newsletter_sends
           (run_date, kind, subject, recipient_count, success_count,
            fail_count, sent_by, sent_at, detail)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (run_date, kind, subject, total, ok, fail, sent_by,
         datetime.now(KST).isoformat(timespec='seconds'),
         json.dumps(detail, ensure_ascii=False)))
    conn.commit()


def send_test(conn, to_email, run_date=None, sent_by=None):
    """테스트 발송 — 실제 구독자에게 나가지 않는다."""
    data = build(conn, run_date)
    if not data:
        return {'error': '승인된 시사점이 없습니다. 검수 화면에서 먼저 승인하세요.'}
    cfg = smtp_config()
    if not (cfg['user'] and cfg['password']):
        return {'error': 'SMTP 설정이 없습니다. settings.json 의 newsletter.smtp 를 채우세요.'}

    subject = '[테스트] ' + subject_for(data)
    archive_tenders(conn, data, 'test')         # 테스트 메일의 '외 N건' 링크도 열리게
    html = render_html(data, is_test=True)
    try:
        _send_one(cfg, to_email, subject, html)
    except Exception as e:
        _log_send(conn, data['run_date'], 'test', subject, 1, 0, 1, sent_by,
                  {'error': f'{type(e).__name__}: {e}'})
        return {'error': f'발송 실패: {type(e).__name__}: {e}'}
    _log_send(conn, data['run_date'], 'test', subject, 1, 1, 0, sent_by,
              {'to': to_email})
    return {'ok': True, 'to': to_email, 'subject': subject,
            'sections': len(data['sections'])}


# 진행 중으로 표시된 발송이 이 시간 넘게 갱신되지 않으면 중단된 것으로 본다.
SEND_STALE_SEC = 600


def real_send_state(conn, run_date):
    """
    이 발행일의 실발송 기록 요약.

    sent        이미 받은 주소 (소문자)
    trackable   모든 기록에 받은 사람 목록이 있는가 (없으면 이어 보내기 불가)
    in_progress 지금 다른 발송이 돌고 있는가
    """
    rows = conn.execute(
        "SELECT * FROM newsletter_sends WHERE run_date=? AND kind='real' "
        "ORDER BY id", (run_date,)).fetchall()
    sent, trackable, in_progress = set(), True, False
    now = datetime.now(KST)
    for r in rows:
        try:
            det = json.loads(r['detail'] or '{}')
        except Exception:
            det = {}
        if 'sent' not in det:
            trackable = False
            continue
        sent.update(e.lower() for e in det['sent'])
        if det.get('state') == 'sending':
            try:
                age = (now - datetime.fromisoformat(det['updated_at'])).total_seconds()
            except Exception:
                age = SEND_STALE_SEC + 1
            if age < SEND_STALE_SEC:
                in_progress = True
    return {'count': len(rows), 'sent': sent, 'trackable': trackable,
            'in_progress': in_progress}


def _update_send(conn, send_id, ok, fail, detail):
    detail['updated_at'] = datetime.now(KST).isoformat(timespec='seconds')
    conn.execute(
        'UPDATE newsletter_sends SET success_count=?, fail_count=?, detail=? '
        'WHERE id=?', (ok, fail, json.dumps(detail, ensure_ascii=False), send_id))
    conn.commit()


def send_all(conn, run_date=None, sent_by=None, mode=None):
    """
    구독자 전체 발송 — 수신거부 링크를 개인별로 넣는다.

    같은 발행일을 두 번 보내지 않는다. 받는 쪽에서 가장 눈에 띄는 사고가
    중복 수신이고, 한 번 나간 메일은 되돌릴 수 없다.

      mode=None      이미 보낸 발행일이면 보내지 않고 상태만 알려준다
      mode='resume'  아직 받지 않은 구독자에게만 보낸다 (중간에 끊겼을 때,
                     발송 뒤에 구독자가 늘었을 때)
      mode='force'   전원에게 다시 보낸다

    기록은 보내기 **전에** 만들고 한 명 보낼 때마다 갱신한다. 끝난 뒤에 한 번만
    적으면, 도중에 서버가 죽거나 요청이 끊겼을 때 누가 받았는지 알 수 없어
    다시 누르는 순간 전원이 한 번 더 받는다.
    """
    data = build(conn, run_date)
    if not data:
        return {'error': '승인된 시사점이 없습니다. 검수 화면에서 먼저 승인하세요.'}
    subs = active_subscribers(conn)
    if not subs:
        return {'error': '활성 구독자가 없습니다.'}
    cfg = smtp_config()
    if not (cfg['user'] and cfg['password']):
        return {'error': 'SMTP 설정이 없습니다. settings.json 의 newsletter.smtp 를 채우세요.'}

    subject = subject_for(data)
    run = data['run_date']
    ensure_schema(conn)
    if conn.in_transaction:
        conn.commit()

    # 확인과 기록 생성을 한 트랜잭션으로 묶는다. 두 사람이 동시에 눌러도
    # 뒤에 온 쪽은 앞쪽이 만든 기록을 보고 멈춘다.
    conn.execute('BEGIN IMMEDIATE')
    try:
        st = real_send_state(conn, run)
        targets = list(subs)
        refuse = None
        if st['in_progress']:
            refuse = {'error': '이 발행일의 발송이 지금 진행 중입니다. 끝난 뒤 다시 확인하세요.',
                      'in_progress': True}
        elif st['count']:
            remaining = [s for s in subs if s['email'].lower() not in st['sent']]
            if mode == 'resume':
                if not st['trackable']:
                    refuse = {'error': '이전 발송에 받은 사람 기록이 없어 이어 보낼 수 없습니다.',
                              'already_sent': True}
                elif not remaining:
                    refuse = {'error': '아직 받지 않은 구독자가 없습니다.',
                              'already_sent': True, 'remaining': 0}
                else:
                    targets = remaining
            elif mode != 'force':
                refuse = {
                    'error': f'{run} 발행분은 이미 발송됐습니다. 다시 보내면 중복 수신됩니다.',
                    'already_sent': True, 'sent': len(st['sent']),
                    'remaining': len(remaining) if st['trackable'] else None}
        if refuse:
            conn.rollback()
            return refuse

        detail = {'state': 'sending', 'mode': mode or 'first', 'sent': [],
                  'errors': [],
                  'updated_at': datetime.now(KST).isoformat(timespec='seconds')}
        cur = conn.execute(
            """INSERT INTO newsletter_sends
               (run_date, kind, subject, recipient_count, success_count,
                fail_count, sent_by, sent_at, detail)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (run, 'real', subject, len(targets), 0, 0, sent_by,
             detail['updated_at'], json.dumps(detail, ensure_ascii=False)))
        send_id = cur.lastrowid
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    archive_tenders(conn, data, 'real')         # 보낸 날의 전체 목록 — 메일의 '외 N건' 이 이것을 연다

    ok, fail = 0, 0
    for s in targets:
        url = f"{cfg['base_url']}/newsletter/unsubscribe/{s['unsubscribe_token']}"
        html = render_html(data, unsubscribe_url=url,
                           consent_at=s['consent_at'])
        try:
            _send_one(cfg, s['email'], subject, html)
            ok += 1
            detail['sent'].append(s['email'])
        except Exception as e:
            fail += 1
            detail['errors'].append(
                {'email': s['email'], 'error': f'{type(e).__name__}: {e}'})
        _update_send(conn, send_id, ok, fail, detail)   # 한 명마다 기록
    detail['state'] = 'done'
    _update_send(conn, send_id, ok, fail, detail)
    return {'ok': True, 'run_date': run, 'subject': subject, 'mode': mode or 'first',
            'total': len(targets), 'success': ok, 'fail': fail,
            'skipped': len(subs) - len(targets), 'errors': detail['errors'][:5]}


def send_history(conn, limit=20):
    ensure_schema(conn)
    return [dict(r) for r in conn.execute(
        'SELECT * FROM newsletter_sends ORDER BY id DESC LIMIT ?', (limit,))]


# ════════════════════════════════════════════════════════════ CLI

def main():
    ap = argparse.ArgumentParser(description='뉴스레터 템플릿·발송')
    ap.add_argument('--preview', action='store_true', help='HTML 미리보기 저장')
    ap.add_argument('--test', metavar='EMAIL', help='테스트 발송')
    ap.add_argument('--send', action='store_true', help='구독자 전체 발송')
    ap.add_argument('--subscribers', action='store_true', help='구독자 목록')
    ap.add_argument('--add', metavar='EMAIL', help='구독자 추가')
    ap.add_argument('--name', default=None)
    ap.add_argument('--company', default=None)
    ap.add_argument('--date', default=None, help='발행일 YYYY-MM-DD')
    ap.add_argument('--out', default='newsletter_preview.html')
    args = ap.parse_args()

    import hr_news
    conn = hr_news.connect()
    ensure_schema(conn)
    try:
        if args.add:
            try:
                r = add_subscriber(conn, args.add, args.name, args.company)
            except Unsubscribed as e:
                print(f'등록하지 않음: {e}')
                return
            print(f'등록: {r["email"]} (동의 {r["consent_at"]})')
            return
        if args.subscribers:
            rows = conn.execute(
                'SELECT * FROM newsletter_subscribers ORDER BY id').fetchall()
            print(f'구독자 {len(rows)}명')
            for r in rows:
                print(f'  [{r["status"]}] {r["email"]:<34} {r["name"] or "":<10} '
                      f'동의 {(r["consent_at"] or "")[:10]}')
            return

        data = build(conn, args.date)
        if not data:
            print('승인된 시사점이 없습니다. 검수 화면에서 승인하세요.')
            return

        if args.preview:
            html = render_html(data, unsubscribe_url='#', is_test=True,
                               consent_at='2026-09-01')
            path = os.path.join(BASE, args.out)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(html)
            print(f'미리보기 저장: {path} ({len(html):,} bytes)')
            print(f'  발행일 {data["run_date"]} / 섹션 {len(data["sections"])}개')
            print(f'  제목: {subject_for(data)}')
            return
        if args.test:
            print(send_test(conn, args.test, args.date, sent_by='cli'))
            return
        if args.send:
            print(send_all(conn, args.date, sent_by='cli'))
            return
        ap.print_help()
    finally:
        conn.close()


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()


# ════════════════════════════════════════════════════════════ 계정 설정

def _save_settings(patch):
    """settings.json 의 newsletter 항목을 부분 갱신한다. (쓰기는 settings_manager 가 맡는다)"""
    from settings_manager import settings_manager

    def _apply(d):
        nl = d.get('newsletter') or {}
        smtp = nl.get('smtp') or {}
        for k in ('from_name', 'base_url'):
            if k in patch and patch[k] is not None:
                nl[k] = patch[k]
        for k in ('service', 'user', 'password', 'server', 'port', 'ssl'):
            if k in patch and patch[k] is not None:
                smtp[k] = patch[k]
        nl['smtp'] = smtp
        d['newsletter'] = nl

    settings_manager.modify(_apply)
    return True


def mail_settings(masked=True):
    """
    현재 메일 설정 조회.

    비밀번호는 절대 평문으로 반환하지 않는다. 설정 여부와 길이만 알린다.
    화면에 값을 되돌려 보내면 브라우저 캐시·확장·스크린샷으로 새어나간다.
    """
    cfg = smtp_config()
    pw = cfg.get('password') or ''
    return {
        'service': cfg['service'],
        'server': cfg['server'],
        'port': cfg['port'],
        'ssl': cfg['ssl'],
        'user': cfg['user'] or '',
        'password_set': bool(pw),
        'password_hint': ('*' * min(len(pw), 12)) if (masked and pw) else '',
        'from_name': cfg['from_name'],
        'base_url': cfg['base_url'],
        'presets': list(SMTP_PRESETS.keys()),
    }


def update_mail_settings(patch):
    """
    설정 저장. password 가 빈 문자열이면 기존 값을 유지한다.

    (화면에서 비밀번호를 비워 두고 다른 항목만 고치는 경우를 위해)
    """
    p = dict(patch)
    svc = p.get('service')
    if svc in SMTP_PRESETS and not p.get('server'):
        p['server'] = SMTP_PRESETS[svc]['server']
        p['port'] = SMTP_PRESETS[svc]['port']
        p['ssl'] = SMTP_PRESETS[svc]['ssl']
    if p.get('user'):
        p['user'] = normalize_user(p['user'], svc)
    if not p.get('password'):
        p.pop('password', None)
    _save_settings(p)
    return mail_settings()


def test_connection(user=None, password=None, service=None):
    """
    SMTP 로그인만 시도하고 끊는다. 메일은 보내지 않는다.

    저장 전에 계정이 맞는지 확인할 수 있어야 하므로, 전달받은 값으로도
    시험할 수 있게 했다(저장된 값이 없어도 테스트 가능).
    """
    cfg = smtp_config()
    svc = service or cfg['service']
    preset = SMTP_PRESETS.get(svc, SMTP_PRESETS['gmail'])
    # 저장(update_mail_settings)과 같은 규칙으로 보정 — 테스트한 계정과 저장될 계정이 같아야 한다
    user = normalize_user(user or cfg['user'], svc)
    password = password or cfg['password']
    if not (user and password):
        return {'ok': False, 'error': '계정과 비밀번호가 필요합니다.'}
    try:
        if preset['ssl']:
            with smtplib.SMTP_SSL(preset['server'], preset['port'], timeout=20) as s:
                s.login(user, password)
        else:
            with smtplib.SMTP(preset['server'], preset['port'], timeout=20) as s:
                s.starttls()
                s.login(user, password)
        return {'ok': True, 'server': preset['server'], 'port': preset['port'],
                'user': user}
    except smtplib.SMTPAuthenticationError as e:
        # 서버가 준 설명을 버리면 화면에 '535.' 만 남아 원인을 알 수 없다.
        detail = e.smtp_error
        if isinstance(detail, bytes):
            detail = detail.decode('utf-8', 'replace')
        return {'ok': False,
                'error': f'인증 실패 {e.smtp_code} — {detail}',
                'hint': AUTH_HINT.get(svc, ''),
                'user_tried': user}
    except smtplib.SMTPException as e:
        return {'ok': False, 'error': f'SMTP 오류: {e}',
                'hint': AUTH_HINT.get(svc, '')}
    except Exception as e:
        return {'ok': False, 'error': f'{type(e).__name__}: {e}'}
