from functools import wraps
from flask import g, request, session, jsonify, redirect, url_for, render_template
from database import User
from access import sharing_scope


def _current_user():
    uid = session.get('user_id')
    if uid is None:
        return None
    user = User.query.get(uid)
    if user and user.status != 'active' and not sharing_scope(uid).legacy:
        return None
    return user


def legacy_staff_required(f):
    """소유자 열이 없는 기존 편집실·운영 자료. 기존 역할 검사 안에서만 호출한다."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if not sharing_scope(g.user.id).legacy_owner:
            return jsonify(error='Forbidden'), 403
        return f(*args, **kwargs)
    return decorated


def site_write_required(f):
    """다른 회사에 영향을 주는 일괄 삭제 및 공용 발신자 변경을 막는다."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and not sharing_scope(g.user.id).covers_site():
            return jsonify(error='Forbidden'), 403
        return f(*args, **kwargs)
    return decorated


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if g.user is None:
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'error': '로그인이 필요합니다.', 'redirect': '/login'}), 401
            return redirect(url_for('auth.login_page', next=request.full_path))
        return f(*args, **kwargs)
    return decorated


def role_forbidden(*roles):
    """화면과 해당 조회 API에서 같은 이름·조사와 역할 표시를 쓴다."""
    subject = {
        '/settings': '설정은', '/logs': '수집 로그는', '/quality': '수집 품질은',
        '/conflicts': '공고 정보 충돌은', '/admin/users': '회원관리는',
        '/admin/usage': '서비스 이용 현황은', '/admin/digest': '개인 메일 현황은',
        '/newsletter/review': '편집실은', '/newsletter/brief': '입찰동향 조건은',
        '/newsletter/settings': '발송 설정은', '/newsletter/send': '발송은',
        '/trends': '사업동향은', '/trends/preferences': '사업동향은', '/trends/hidden-topics': '사업동향은',
    }.get(request.path.removeprefix('/api'))
    allowed = ' 또는 '.join(User.ROLE_NAMES[role] for role in roles)
    reason = (f'{subject} ' if subject else '') + f'{allowed}만 볼 수 있습니다.'
    if request.is_json or request.path.startswith('/api/'):
        return jsonify(error=reason), 403
    return render_template('403.html', reason=reason), 403


def trends_required(f):
    @login_required
    @wraps(f)
    def decorated(*args, **kwargs):
        if not g.user.can_view_trends:
            return role_forbidden('admin')
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if g.user is None:
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'error': '로그인이 필요합니다.', 'redirect': '/login'}), 401
            return redirect(url_for('auth.login_page', next=request.full_path))
        if g.user.role != 'admin':
            return role_forbidden('admin')
        return f(*args, **kwargs)
    return decorated


def moderator_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if g.user is None:
            if request.is_json or request.path.startswith('/api/'):
                return jsonify({'error': '로그인이 필요합니다.', 'redirect': '/login'}), 401
            return redirect(url_for('auth.login_page', next=request.full_path))
        if g.user.role not in ('admin', 'moderator'):
            return role_forbidden('moderator', 'admin')
        return f(*args, **kwargs)
    return decorated
