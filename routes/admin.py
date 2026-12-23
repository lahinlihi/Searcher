from flask import Blueprint, render_template, request, jsonify, g
from werkzeug.security import generate_password_hash
from sqlalchemy.exc import IntegrityError
import access
from database import db, User
from decorators import admin_required, moderator_required

bp = Blueprint('admin', __name__)


def _admin_only():
    return jsonify({'error': f'{User.ROLE_NAMES["admin"]}만 이 작업을 할 수 있습니다.'}), 403


def _members():
    return access.company_users(g.user.id)


def _member(user_id):
    return _members().filter_by(id=user_id).first_or_404()


def _activate(user):
    scope = access.sharing_scope(g.user.id)
    if scope.legacy:
        user.status = 'active'
        db.session.commit()
        return True
    return scope.company_id is not None and access.activate_member(scope.company_id, user)


def _activation_failed():
    return jsonify(error='계정을 활성화할 수 없습니다.'), 409


@bp.route('/api/admin/users', methods=['GET'])
@moderator_required
def api_admin_users():
    """사용자 목록 — ?status=pending|active|all (기본: active)"""
    status_filter = request.args.get('status', 'active')

    base_q = _members()
    if g.user.role != 'admin':
        base_q = base_q.filter_by(role='user')

    if status_filter == 'pending':
        users = base_q.filter_by(status='pending').order_by(User.created_at).all()
    elif status_filter == 'all':
        users = base_q.order_by(User.created_at).all()
    else:
        users = base_q.filter_by(status='active').order_by(User.created_at).all()

    return jsonify([u.to_dict() for u in users])


@bp.route('/api/admin/users', methods=['POST'])
@moderator_required
def api_admin_create_user():
    """사용자 생성 — admin: 모든 역할, moderator: user만"""
    data = request.json or {}
    username = data.get('username', '').strip()
    password = data.get('password', '').strip()
    role = data.get('role', 'user')
    if not username or not password:
        return jsonify({'error': '아이디와 비밀번호를 입력하세요.'}), 400
    if role not in ('admin', 'moderator', 'user'):
        return jsonify({'error': '유효하지 않은 역할입니다.'}), 400
    # 관리자는 user만 생성 가능
    if g.user.role == 'moderator' and role != 'user':
        return _admin_only()
    scope = access.sharing_scope(g.user.id)
    if not scope.legacy and scope.company_id is None:
        return jsonify(error='Forbidden'), 403
    if _members().filter_by(username=username).first():
        return jsonify({'error': '이미 존재하는 아이디입니다.'}), 409
    fields = dict(username=username, password_hash=generate_password_hash(password), role=role)
    try:
        if scope.legacy:
            user = User(**fields)
            db.session.add(user)
            db.session.commit()
        else:
            user = access.create_member(scope.company_id, **fields)
            if user is None:
                return _activation_failed()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error='사용할 수 없는 아이디입니다.'), 409
    return jsonify(user.to_dict()), 201


@bp.route('/api/admin/users/<int:user_id>', methods=['DELETE'])
@moderator_required
def api_admin_delete_user(user_id):
    """사용자 삭제 — admin: 모두(마지막 admin 보호), moderator: user만"""
    user = _member(user_id)
    if user.id == g.user.id:
        return jsonify({'error': '자기 자신은 삭제할 수 없습니다.'}), 400
    # 관리자는 user만 삭제 가능
    if g.user.role == 'moderator' and user.role != 'user':
        return _admin_only()
    if user.role == 'admin' and _members().filter_by(role='admin').count() <= 1:
        return jsonify({'error': f'마지막 {User.ROLE_NAMES["admin"]}는 삭제할 수 없습니다.'}), 400
    db.session.delete(user)
    db.session.commit()
    return jsonify({'message': '삭제되었습니다.'})


@bp.route('/api/admin/users/<int:user_id>/password', methods=['POST'])
@moderator_required
def api_admin_change_password(user_id):
    """비밀번호 변경 — admin: 모두, moderator: user만"""
    user = _member(user_id)
    if g.user.role == 'moderator' and user.role != 'user':
        return _admin_only()
    data = request.json or {}
    new_pw = data.get('password', '').strip()
    if len(new_pw) < 4:
        return jsonify({'error': '비밀번호는 4자 이상이어야 합니다.'}), 400
    user.password_hash = generate_password_hash(new_pw)
    db.session.commit()
    return jsonify({'message': '비밀번호가 변경되었습니다.'})


@bp.route('/api/admin/users/<int:user_id>/role', methods=['POST'])
@moderator_required
def api_admin_change_role(user_id):
    """역할 변경 — admin: 자유, moderator: user→moderator 승급만"""
    user = _member(user_id)
    data = request.json or {}
    new_role = data.get('role', '')
    if new_role not in ('admin', 'moderator', 'user'):
        return jsonify({'error': '유효하지 않은 역할입니다.'}), 400
    # 관리자 제한: user→moderator 승급만 허용
    if g.user.role == 'moderator':
        if user.role != 'user' or new_role != 'moderator':
            return _admin_only()
    # 자기 자신의 admin 권한 해제 방지
    if user.id == g.user.id and user.role == 'admin' and new_role != 'admin':
        return jsonify({'error': f'자신의 {User.ROLE_NAMES["admin"]} 권한은 해제할 수 없습니다.'}), 400
    # 마지막 admin 보호
    if user.role == 'admin' and new_role != 'admin' and _members().filter_by(role='admin').count() <= 1:
        return jsonify({'error': f'마지막 {User.ROLE_NAMES["admin"]}의 역할은 변경할 수 없습니다.'}), 400
    user.role = new_role
    db.session.commit()
    target = User.ROLE_NAMES[new_role] + ('로' if new_role == 'admin' else '으로')
    return jsonify({'message': f'역할이 {target} 변경되었습니다.', 'role': new_role})


@bp.route('/api/admin/users/<int:user_id>/nickname', methods=['POST'])
@moderator_required
def api_admin_change_nickname(user_id):
    """닉네임 변경 — admin: 모두, moderator: user만"""
    user = _member(user_id)
    if g.user.role == 'moderator' and user.role != 'user':
        return _admin_only()
    data = request.json or {}
    nickname = (data.get('nickname') or '').strip()
    user.nickname = nickname if nickname else None
    db.session.commit()
    return jsonify(user.to_dict())


@bp.route('/api/admin/users/nicknames', methods=['POST'])
@admin_required
def api_admin_bulk_nicknames():
    """닉네임 일괄 변경 — admin 전용. body: [{id, nickname}, ...]"""
    items = request.json or []
    if not isinstance(items, list):
        return jsonify({'error': '잘못된 형식'}), 400
    updated = 0
    members = _members()
    for item in items:
        uid = item.get('id')
        nickname = (item.get('nickname') or '').strip()
        user = members.filter_by(id=uid).first()
        if user:
            user.nickname = nickname if nickname else None
            updated += 1
    db.session.commit()
    return jsonify({'updated': updated})


@bp.route('/api/admin/users/pending-count', methods=['GET'])
@moderator_required
def api_admin_pending_count():
    """승인 대기 중인 회원 수"""
    count = _members().filter_by(status='pending').count()
    return jsonify({'count': count})


@bp.route('/api/admin/users/<int:user_id>/approve', methods=['POST'])
@moderator_required
def api_admin_approve_user(user_id):
    """회원 승인 — pending → active"""
    user = _member(user_id)
    if user.status != 'pending':
        return jsonify({'error': '승인 대기 중인 계정이 아닙니다.'}), 400
    if not _activate(user):
        return _activation_failed()
    return jsonify({'message': f'{user.username} 계정이 승인되었습니다.', 'user': user.to_dict()})


@bp.route('/api/admin/users/<int:user_id>/reject', methods=['POST'])
@moderator_required
def api_admin_reject_user(user_id):
    """회원 거절 — 레코드 삭제"""
    user = _member(user_id)
    if user.status != 'pending':
        return jsonify({'error': '승인 대기 중인 계정만 거절할 수 있습니다.'}), 400
    username = user.username
    db.session.delete(user)
    db.session.commit()
    return jsonify({'message': f'{username} 가입 신청이 거절되었습니다.'})


@bp.route('/api/admin/users/<int:user_id>/suspend', methods=['POST'])
@moderator_required
def api_admin_suspend_user(user_id):
    """회원 정지/복구 — active ↔ suspended 토글"""
    user = _member(user_id)
    if g.user.role == 'moderator' and user.role != 'user':
        return _admin_only()
    if user.id == g.user.id:
        return jsonify({'error': '자기 자신은 정지할 수 없습니다.'}), 400
    if user.status == 'active':
        user.status = 'suspended'
        db.session.commit()
    elif user.status == 'pending' and not access.sharing_scope(g.user.id).legacy:
        return _activation_failed()
    elif not _activate(user):
        return _activation_failed()
    return jsonify({'message': f'상태가 {user.status}로 변경되었습니다.', 'user': user.to_dict()})


@bp.route('/admin/users')
@moderator_required
def admin_users_page():
    """회원 관리 페이지 (admin + moderator 접근 가능)"""
    return render_template('admin_users.html')
