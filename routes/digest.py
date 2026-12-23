"""회원 본인의 구독, 발송 이력 확인과 최고관리자 전용 집계."""
from datetime import timedelta
from functools import wraps
import hmac
import json
import re
import secrets

from flask import (Blueprint, abort, current_app, g, jsonify, redirect, render_template,
                   request, session)

from database import db
from access import sharing_scope
from decorators import login_required, role_forbidden
import digest_store as store
import newsletter

bp = Blueprint('digest', __name__)


@bp.after_request
def private(response):
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    return response


def member(func):
    @wraps(func)
    @login_required
    def protected(*args, **kwargs):
        if request.path.startswith(('/api/admin/', '/admin/')) and (
                g.user.status != 'active' or g.user.role != 'admin'):
            return role_forbidden('admin')
        if g.user.status != 'active':
            reason = '활성 계정으로 로그인해 주세요.'
            if request.path.startswith('/api/'):
                return jsonify(error=reason), 403
            return render_template('403.html', reason=reason), 403
        return func(*args, **kwargs)
    return protected


def _payload():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _ready():
    smtp = newsletter.smtp_config()
    return bool(current_app.config.get('DIGEST_SCHEDULED') and smtp.get('user') and smtp.get('password'))


@bp.get('/digest')
@member
def preferences_page():
    return render_template('digest.html')


@bp.get('/admin/digest')
@member
def report_page():
    return render_template('digest_report.html')


@bp.route('/api/digest', methods=['GET', 'POST'])
@member
def preferences():
    data = _payload()
    try:
        with store.connect() as c:
            if request.method == 'POST':
                if not isinstance(data.get('enabled'), bool):
                    return jsonify(error='구독 여부를 확인해 주세요.'), 400
                prefs = store.validate(data.get('prefs'), data['enabled'])
                store.save(c, g.user.id, prefs, data['enabled'], data.get('consent'),
                           start=data.get('start') is True)
            result = store.settings(c, g.user.id)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    from digest_freshness import crawl_times
    return jsonify(**result, ready=_ready(), crawl_times=crawl_times())


@bp.post('/api/digest/stop')
@member
def disable():
    with store.connect() as c:
        store.stop(c, uid=g.user.id)
    return jsonify(message='개인 메일 수신을 중단했습니다.')


@bp.post('/api/digest/preview')
@member
def preview():
    from digest_selection import select_items
    try:
        prefs = store.validate(_payload().get('prefs'))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    with store.connect() as c:
        selected = select_items(c, prefs, store.now_kst())
    return jsonify({kind: items[:10] for kind, items in selected.items()})


def _email(raw):
    if not isinstance(raw, str):
        return ''
    value = raw.strip().lower()
    if (len(value) > 120 or '..' in value or value.startswith('.') or '.@' in value
            or not re.fullmatch(r"[a-z0-9._%+'-]{1,64}@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
                                r"(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+", value)):
        return ''
    return value


def _proof(text):
    return hmac.digest(current_app.secret_key.encode(), text.encode(), 'sha256').hex()


def _used(c, uid, email):
    return c.execute('SELECT 1 FROM users WHERE lower(email)=? AND id<>?', (email, uid)).fetchone()


@bp.post('/api/digest/verify')
@member
def verify():
    email = _email(_payload().get('email'))
    if not email:
        return jsonify(error='올바른 이메일 주소를 입력해 주세요.'), 400
    cfg = newsletter.smtp_config()
    if not cfg.get('user') or not cfg.get('password'):
        return jsonify(error='공용 발송 설정을 확인해 주세요.'), 503
    uid, now = g.user.id, store.now_kst()
    code = f'{secrets.randbelow(1000000):06}'
    proof = _proof(f'{uid}|{email}|{code}')
    with store.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        single = sharing_scope(uid, conn=c).covers_site(c)
        used = _used(c, uid, email)
        if single and used:
            return jsonify(error='다른 계정에서 사용하는 주소입니다.'), 409
        message = ('인증번호를 보냈습니다. 10분 안에 입력해 주세요.' if single else
                   '사용 가능한 주소라면 인증번호가 발송됩니다. 10분 안에 입력해 주세요.')
        c.execute('DELETE FROM digest_requests WHERE requested<?', (str(now-timedelta(days=1)),))
        # 사용 중인 주소의 가입 여부를 알리거나 그 회원의 인증 한도를 소모하지 않는다.
        recipient = _proof(f'blocked|{uid}' if used else email)
        row = c.execute("""SELECT count(*),max(requested) FROM digest_requests
                           WHERE user_id=? OR recipient=?""", (uid, recipient)).fetchone()
        if (row[0] >= 5 or (row[1] and row[1] > str(now-timedelta(minutes=1)))
                or c.execute('SELECT count(*) FROM digest_requests').fetchone()[0] >= 60):
            return jsonify(error='인증 요청 간격은 1분이며 24시간에 최대 5회까지 가능합니다.'), 429
        c.execute('INSERT INTO digest_requests VALUES (?,?,?)', (uid, recipient, str(now)))
        c.execute('INSERT OR REPLACE INTO digest_codes VALUES(?,?,?,?,0)',
                  (uid, email, '' if used else proof, str(now+timedelta(minutes=10))))
    if used:
        # 응답과 재시도 동작은 동일하되 빈 증명값은 어떤 인증번호와도 일치하지 않는다.
        session['digest_email'] = email
        return jsonify(message=message)
    try:
        newsletter._send_one(cfg, email, '[HIGH-SEARCH] 본인 이메일 인증',
            f'<p>하이서치 인증번호입니다. 10분 안에 입력해 주세요.</p><p><b>{code}</b></p>'
            '<p>직접 요청하지 않으셨다면 인증번호를 전달하지 말고 무시해 주세요.</p>')
    except Exception as exc:
        with store.connect() as c:
            c.execute('DELETE FROM digest_codes WHERE user_id=? AND proof=?', (uid, proof))
        current_app.logger.warning('개인 메일 인증 발송 실패 (%s)', type(exc).__name__)
        return jsonify(error='인증번호 발송에 실패했습니다. 잠시 후 다시 시도해 주세요.'), 502
    session['digest_email'] = email
    return jsonify(message=message)


@bp.post('/api/digest/confirm')
@member
def confirm():
    data, uid, now = _payload(), g.user.id, store.now_kst()
    email, code = _email(data.get('email', session.get('digest_email'))), data.get('code')
    if not email or not isinstance(code, str) or not re.fullmatch('[0-9]{6}', code):
        return jsonify(error='인증을 요청한 주소와 숫자 6자리를 확인해 주세요.'), 400
    with store.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT * FROM digest_codes WHERE user_id=?', (uid,)).fetchone()
        if not row or row['expires'] <= str(now) or row['failures'] >= 5:
            c.execute('DELETE FROM digest_codes WHERE user_id=?', (uid,))
            return jsonify(error='인증번호를 다시 요청해 주세요.'), 400
        if not hmac.compare_digest(row['proof'], _proof(f'{uid}|{email}|{code}')):
            c.execute('UPDATE digest_codes SET failures=failures+1 WHERE user_id=?', (uid,))
            return jsonify(error='인증번호 또는 이메일이 일치하지 않습니다.'), 400
        if _used(c, uid, email):
            error = ('다른 계정에서 사용하는 주소입니다.' if sharing_scope(uid, conn=c).covers_site(c)
                     else '사용할 수 없는 주소입니다.')
            return jsonify(error=error), 409
        c.execute("""UPDATE users SET email=?,email_verify_code=NULL,email_verify_expiry=NULL
                     WHERE id=? AND status='active'""", (email, uid))
        c.execute("""INSERT INTO digest_subscriptions(user_id,verified_email,prefs,stop_token,updated_at)
            VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET verified_email=excluded.verified_email,
            updated_at=excluded.updated_at""",
            (uid, email, json.dumps(store.defaults()), secrets.token_urlsafe(32), str(now)))
        c.execute('DELETE FROM digest_codes WHERE user_id=?', (uid,))
    db.session.expire_all()
    session.pop('digest_email', None)
    return jsonify(message='본인 이메일 인증을 마쳤습니다.')


@bp.get('/api/admin/digest')
@member
def admin_report():
    days = request.args.get('days', '7')
    if days not in ('7', '30', '90'):
        return jsonify(error='7일, 30일, 90일 중 선택해 주세요.'), 400
    with store.connect() as c:
        c.execute('BEGIN')
        result = store.report(c, int(days), scope=sharing_scope(g.user.id, conn=c))
    from digest_delivery import DAILY_LIMIT
    return jsonify(**result, ready=_ready(), daily_limit=DAILY_LIMIT)


@bp.route('/digest/stop/<token>', methods=['GET','POST'])
def unsubscribe(token):
    # 메일 검사기의 자동 방문만으로 구독을 해지하지 않는다.
    with store.connect() as c:
        # 로그인하지 않은 수신자의 기존 해지 링크는 유효하다.
        c.execute('BEGIN IMMEDIATE' if request.method == 'POST' else 'BEGIN')
        scope = sharing_scope(g.user.id, conn=c) if g.user else None
        visible = scope.sql('user_id') if scope else '1'
        params = dict(scope.params if scope else {}, token=token)
        if not c.execute(f"""SELECT 1 FROM digest_subscriptions
                             WHERE stop_token=:token AND {visible}""", params).fetchone():
            abort(404)
        if request.method == 'POST':
            store.stop(c, token=token)
    return render_template('digest_stop.html', stopped=request.method == 'POST')


def _owned(c, token):
    delivery = c.execute("""SELECT id,day,received_at,tracking FROM digest_deliveries
        WHERE user_id=? AND token=? AND status IN ('accepted','unknown')""",
        (g.user.id, token)).fetchone()
    if not delivery:
        abort(404)
    return delivery


@bp.route('/digest/read/<token>', methods=['GET','POST'])
@member
def receipt(token):
    with store.connect() as c:
        mail = _owned(c, token)
        if request.method == 'POST':
            c.execute('UPDATE digest_deliveries SET received_at=coalesce(received_at,?) WHERE id=?',
                      (str(store.now_kst()), mail['id']))
            return redirect(request.path, code=303)
        tenders = c.execute("""SELECT item_id,title,opened_at FROM digest_items
            WHERE delivery_id=? AND kind='tenders'""", (mail['id'],)).fetchall()
    return render_template('digest_read.html', mail=mail, tenders=tenders, token=token)


@bp.route('/digest/read/<token>/tender/<int:tid>', methods=['GET','POST'])
@member
def open_tender(token, tid):
    if not re.fullmatch('[a-zA-Z0-9_-]{20,100}', token):
        abort(404)
    with store.connect() as c:
        mail = _owned(c, token)
        args = (mail['id'], tid)
        item = c.execute("""SELECT item_key FROM digest_items WHERE delivery_id=? AND item_id=?
                            AND kind='tenders'""", args).fetchone()
        if not item:
            abort(404)
        from database import Tender
        from digest_selection import tender_key
        tender = db.session.get(Tender, tid)
        if not tender or tender_key(tender) != item['item_key']:
            return render_template('digest_missing.html'), 410
        if request.method == 'POST':
            if not request.is_json:
                abort(400)
            c.execute("""UPDATE digest_items SET opened_at=coalesce(opened_at,?)
                         WHERE delivery_id=? AND item_id=? AND kind='tenders' AND EXISTS (
                            SELECT 1 FROM digest_deliveries d JOIN digest_subscriptions s ON s.user_id=d.user_id
                            WHERE d.id=digest_items.delivery_id AND d.tracking=1 AND s.enabled=1
                              AND s.verified_email IS NOT NULL AND s.consent_at IS NOT NULL)""",
                      (str(store.now_kst()), *args))
            return jsonify(ok=True)
    # 해시 부분은 외부 원문 사이트로 보내는 Referer 및 상세 페이지 요청에 들어가지 않는다.
    return redirect(f'/tender/{tid}#digest={token}')
