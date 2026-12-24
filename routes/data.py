from flask import Blueprint, request, jsonify, make_response, current_app, g
from database import db, Tender
from access import sharing_scope
from decorators import login_required, admin_required, site_write_required
from excel_exporter import excel_exporter
from settings_manager import settings_manager
from notice_kinds import NOTICE_KINDS, filter_by_kind
from datetime import datetime, timedelta

bp = Blueprint('data', __name__)


def _export_kind_filter(query, kind):
    if not kind:
        return query
    return filter_by_kind(query.filter(
        Tender.is_duplicate.isnot(True),
        db.or_(Tender.bid_method.is_(None), ~Tender.bid_method.contains('수의계약')),
    ), kind)


@bp.route('/api/data/delete-old', methods=['POST'])
@admin_required
@site_write_required
def api_delete_old_tenders():
    """오래된 공고 삭제"""
    try:
        days = request.json.get('days', 30)
        count = current_app.data_manager.delete_old_tenders(days)
        return jsonify({'message': f'{count}건의 공고를 삭제했습니다.', 'count': count})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/data/clear-tenders', methods=['POST'])
@admin_required
@site_write_required
def api_clear_tenders():
    """크롤링 데이터(공고)만 삭제 - 설정, 필터, 북마크 유지"""
    try:
        count = Tender.query.count()
        Tender.query.delete()
        db.session.commit()
        return jsonify({'message': f'크롤링 데이터 {count}건을 삭제했습니다.', 'count': count})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/data/reset', methods=['POST'])
@admin_required
@site_write_required
def api_reset_database():
    """데이터베이스 초기화"""
    try:
        keep_filters = request.json.get('keep_filters', True)
        result = current_app.data_manager.reset_database(keep_filters)

        if result:
            return jsonify({
                'message': '데이터베이스가 초기화되었습니다.',
                'result': result
            })
        else:
            return jsonify({'error': '초기화 실패'}), 500
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/data/stats')
@admin_required
def api_database_stats():
    """데이터베이스 통계"""
    try:
        stats = current_app.data_manager.get_database_stats(sharing_scope(g.user.id))
        if stats:
            return jsonify(stats)
        else:
            return jsonify({'error': '통계 조회 실패'}), 500
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/data/cleanup', methods=['POST'])
@admin_required
@site_write_required
def api_cleanup_data():
    """데이터 정리 (중복 제거)"""
    try:
        count = current_app.data_manager.cleanup_duplicates()
        return jsonify(
            {'message': f'{count}건의 중복 공고를 삭제했습니다.', 'count': count})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


def _export_rows():
    from goods_rules import load_rules
    from routes.tenders import _apply_business_types, _apply_search_fields, _search_type_options

    kind = request.args.get('notice_kind', '')
    if kind and kind not in NOTICE_KINDS:
        raise ValueError('공고 유형을 확인하세요.')
    selected, include_goods = _search_type_options()
    query = _export_kind_filter(_apply_search_fields(Tender.query), kind)
    rows = query.order_by(
        db.case((Tender.status == '사전규격', 1), else_=2),
        Tender.deadline_date.asc()
    ).all()
    rules = load_rules(g.user.id)
    if selected:
        rows, _, _ = _apply_business_types(rows, selected, rules=rules, include_goods=include_goods)
    elif not include_goods:
        rows = [t for t in rows if not rules.match(t)]
    return [t.to_dict() for t in rows]


@bp.route('/api/export/csv')
@login_required
def api_export_csv():
    """CSV로 내보내기"""
    try:
        try:
            tender_dicts = _export_rows()
        except ValueError as exc:
            return jsonify(error=str(exc)), 400

        # CSV 생성
        csv_content = excel_exporter.export_to_csv(tender_dicts)

        # 응답 생성
        response = make_response(csv_content)
        response.headers['Content-Type'] = 'text/csv; charset=utf-8-sig'
        _ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        response.headers['Content-Disposition'] = f'attachment; filename=tenders_{_ts}.csv'

        return response

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/export/excel')
@login_required
def api_export_excel():
    """Excel HTML로 내보내기"""
    try:
        try:
            tender_dicts = _export_rows()
        except ValueError as exc:
            return jsonify(error=str(exc)), 400

        # Excel HTML 생성
        html_content = excel_exporter.export_to_excel_html(tender_dicts)

        response = make_response(html_content)
        response.headers['Content-Type'] = 'application/vnd.ms-excel; charset=utf-8'
        _ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        response.headers['Content-Disposition'] = f'attachment; filename=tenders_{_ts}.xls'

        return response

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/sync/tenders')
def api_sync_tenders():
    """
    팀원 앱이 호출하여 최신 공고 데이터를 가져가는 엔드포인트.
    settings.json 의 sync.token 과 일치하는 요청만 허용.

    Query params:
        token   : 인증 토큰 (필수)
        since   : ISO datetime — 이 시각 이후 생성된 공고만 반환 (선택)
        limit   : 최대 건수 (기본 500, 최대 2000)
    """
    # ── 인증 ──────────────────────────────────────────────────
    expected = settings_manager.get('sync.token', '')
    if not expected:
        return jsonify({'error': 'Sync not enabled on this server'}), 403

    token = request.args.get('token') or request.headers.get('X-Sync-Token', '')
    if token != expected:
        return jsonify({'error': 'Unauthorized'}), 401

    # ── 파라미터 ───────────────────────────────────────────────
    since_str = request.args.get('since')
    try:
        since = datetime.fromisoformat(since_str) if since_str else datetime.now() - timedelta(days=30)
    except ValueError:
        since = datetime.now() - timedelta(days=30)

    limit = min(int(request.args.get('limit', 500)), 2000)

    # ── 쿼리 ───────────────────────────────────────────────────
    tenders = (
        Tender.query
        .filter(Tender.created_at >= since)
        .order_by(Tender.created_at.desc())
        .limit(limit)
        .all()
    )

    return jsonify({
        'count': len(tenders),
        'since': since.isoformat(),
        'synced_at': datetime.now().isoformat(),
        'tenders': [t.to_dict() for t in tenders]
    })
