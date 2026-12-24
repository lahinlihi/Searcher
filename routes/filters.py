from flask import Blueprint, request, jsonify, g, current_app
from access import sharing_scope
from database import db, Filter, CrawlLog, Tender, AgencyWeight
from decorators import legacy_staff_required, login_required, admin_required, moderator_required
from datetime import datetime, timedelta
import json

bp = Blueprint('filters', __name__)


def _valid_type_filter(data):
    from routes.tenders import BUSINESS_TYPES
    types = data.get('business_types', [])
    return (isinstance(types, list) and all(t in BUSINESS_TYPES for t in types)
            and isinstance(data.get('include_goods', False), bool))


@bp.route('/api/filters', methods=['GET', 'POST'])
@login_required
def api_filters():
    """필터 목록 조회 또는 새 필터 생성"""
    if request.method == 'GET':
        filters = Filter.query.filter_by(user_id=g.user.id).all()
        return jsonify([f.to_dict() for f in filters])

    elif request.method == 'POST':
        try:
            data = request.json

            if not _valid_type_filter(data):
                return jsonify(error='사업 유형과 물품·공사 포함 여부를 확인하세요.'), 400
            # 기본 필터로 설정하는 경우, 해당 사용자의 다른 필터 기본값 해제
            if data.get('is_default'):
                Filter.query.filter_by(user_id=g.user.id).update({'is_default': False})

            new_filter = Filter(
                user_id=g.user.id,
                name=data['name'],
                is_default=data.get('is_default', False),
                include_keywords=json.dumps(data.get('include_keywords', [])),
                exclude_keywords=json.dumps(data.get('exclude_keywords', [])),
                regions=json.dumps(data.get('regions', [])),
                categories=json.dumps(data.get('categories', [])),
                business_types=json.dumps(data.get('business_types', [])),
                include_goods=data.get('include_goods', False),
                min_price=data.get('min_price'),
                max_price=data.get('max_price'),
                days_before_deadline=data.get('days_before_deadline'),
                priority_pre_announcement=data.get(
                    'priority_pre_announcement', True),
                sme_only=data.get('sme_only', False)
            )

            db.session.add(new_filter)
            db.session.commit()

            return jsonify(new_filter.to_dict()), 201
        except Exception as e:
            db.session.rollback()
            return jsonify({'error': str(e)}), 500


@bp.route('/api/filters/<int:filter_id>', methods=['PUT', 'DELETE'])
@login_required
def api_filter_detail(filter_id):
    """필터 수정 또는 삭제 (본인 소유만)"""
    filters = Filter.query.filter_by(id=filter_id)
    if not sharing_scope(g.user.id).legacy:
        filters = filters.filter_by(user_id=g.user.id)
    filter_obj = filters.first_or_404()
    if filter_obj.user_id != g.user.id:
        return jsonify({'error': '본인 필터만 수정/삭제할 수 있습니다.'}), 403

    if request.method == 'PUT':
        try:
            data = request.json

            if not _valid_type_filter(data):
                return jsonify(error='사업 유형과 물품·공사 포함 여부를 확인하세요.'), 400
            if 'business_types' in data:
                filter_obj.business_types = json.dumps(data['business_types'])
            if 'include_goods' in data:
                filter_obj.include_goods = data['include_goods']

            # 기본 필터로 설정하는 경우, 본인의 다른 필터만 기본값 해제
            # (user_id 조건이 없으면 모든 사용자의 기본 필터가 풀린다)
            if data.get('is_default') and not filter_obj.is_default:
                Filter.query.filter(
                    Filter.user_id == g.user.id,
                    Filter.id != filter_id).update({'is_default': False})

            filter_obj.name = data.get('name', filter_obj.name)
            filter_obj.is_default = data.get(
                'is_default', filter_obj.is_default)
            filter_obj.include_keywords = json.dumps(
                data.get('include_keywords', []))
            filter_obj.exclude_keywords = json.dumps(
                data.get('exclude_keywords', []))
            filter_obj.regions = json.dumps(data.get('regions', []))
            filter_obj.categories = json.dumps(data.get('categories', []))
            filter_obj.min_price = data.get('min_price')
            filter_obj.max_price = data.get('max_price')
            filter_obj.days_before_deadline = data.get('days_before_deadline')
            filter_obj.priority_pre_announcement = data.get(
                'priority_pre_announcement', True)
            filter_obj.sme_only = data.get('sme_only', False)

            db.session.commit()
            return jsonify(filter_obj.to_dict())
        except Exception as e:
            db.session.rollback()
            return jsonify({'error': str(e)}), 500

    elif request.method == 'DELETE':
        try:
            db.session.delete(filter_obj)
            db.session.commit()
            return jsonify({'message': '필터가 삭제되었습니다.'}), 200
        except Exception as e:
            db.session.rollback()
            return jsonify({'error': str(e)}), 500


@bp.route('/api/logs')
@admin_required
@legacy_staff_required
def api_logs():
    """기본 호출은 기존 형식을 유지하고 화면에서는 요약과 상세를 나눠 읽는다."""
    from digest_freshness import crawl_times
    from notice_health import StorageStats, comparison, display_log, history_entry, run_summary

    def as_dict(log):
        try:
            return log.to_dict()
        except (ValueError, TypeError, AttributeError):
            return dict(id=log.id, started_at=log.started_at.isoformat(), status=log.status,
                        completed_at=log.completed_at.isoformat() if log.completed_at else None,
                        total_found=log.total_found, new_tenders=log.new_tenders, site_results={},
                        error_message='기관별 수집 결과를 읽지 못했습니다.')

    now = datetime.now()
    query = CrawlLog.query.order_by(CrawlLog.started_at.desc(), CrawlLog.id.desc())
    if 'run' in request.args or 'before' in request.args:
        field = 'run' if 'run' in request.args else 'before'
        key = request.args.get(field, type=int)
        if not key or not 0 < key < 2**63:
            return jsonify(error='회차 번호를 확인해 주세요.'), 400
        anchor = db.session.get(CrawlLog, key)
        if not anchor:
            return jsonify(error='해당 회차가 없습니다.'), 404
        if field == 'run':
            row = as_dict(anchor)
            if 'site' in request.args:
                return jsonify(comparison(row, request.args['site']))
            return jsonify(history_entry(row, now))
        query = query.filter((CrawlLog.started_at < anchor.started_at) |
                             ((CrawlLog.started_at == anchor.started_at) & (CrawlLog.id < key)))
    elif request.args.get('overview') != '1':
        return jsonify([display_log(as_dict(log)) for log in query.limit(20)])

    logs = query.limit(21).all()
    history = [history_entry(as_dict(log), now, summary=i > 0 or 'before' in request.args)
               for i, log in enumerate(logs[:20])]
    data = dict(logs=history, before=logs[19].id if len(logs) > 20 else None)
    if 'before' not in request.args:
        conn = db.session.connection().connection.driver_connection
        cache = current_app.extensions.setdefault('logs_storage', StorageStats())
        data.update(today=run_summary(conn, crawl_times(), now), storage=cache.get(conn, now.date()))
    return jsonify(data)


@bp.route('/api/stats')
@login_required
def api_stats():
    """통계 데이터"""
    try:
        now = datetime.now()

        # 수집 채널별 공고 수 (announced_date 기준, 마감 안 지난 공고만)
        source_stats = db.session.query(
            Tender.source_site,
            db.func.count(Tender.id)
        ).filter(
            Tender.deadline_date >= now
        ).group_by(Tender.source_site)\
         .order_by(db.func.count(Tender.id).desc())\
         .all()

        # 최근 7일간 일별 공고 수 (announced_date 기준)
        seven_days_ago = now - timedelta(days=7)
        daily_stats = db.session.query(
            db.func.date(Tender.announced_date),
            db.func.count(Tender.id)
        ).filter(
            Tender.announced_date >= seven_days_ago,
            Tender.announced_date <= now
        ).group_by(db.func.date(Tender.announced_date))\
         .all()

        return jsonify({
            'source_stats': [{'source': s, 'count': c} for s, c in source_stats],
            'daily_stats': [{'date': str(d), 'count': c} for d, c in daily_stats]
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ── 발주처 표시 API (제품 계약서 3부 22.4) ───────────────────────────────────
# 발주처마다 중점('key') 또는 후순위('low')를 고른다. 적합도에는 들어가지 않고, 목록의 표시와 순서에만 쓴다.

def _json_object():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _parse_mark(value):
    """(값, None) 또는 (None, 오류 문구)."""
    import relevance
    if isinstance(value, str) and value in relevance.MARKS:
        return value, None
    return None, "표시는 중점(key) 또는 후순위(low) 가운데 하나여야 합니다."


@bp.route('/api/agency-weights', methods=['GET'])
@login_required
def get_agency_weights():
    """사용자가 등록한 발주처 표시 목록"""
    weights = AgencyWeight.query.filter_by(user_id=g.user.id)                .order_by(AgencyWeight.agency_name).all()
    return jsonify([w.to_dict() for w in weights])


@bp.route('/api/agency-weights', methods=['POST'])
@login_required
def add_agency_weight():
    """발주처 표시 등록. 같은 이름이 있으면 표시를 바꾼다."""
    data = _json_object()
    agency_name = str(data.get('agency_name') or '').strip()
    if not agency_name:
        return jsonify({'error': '기관명을 입력해주세요.'}), 400
    if len(agency_name) < 2:
        # 이름은 부분 일치로 찾는다 — 한 글자('시', '구')는 거의 모든 공고에 걸린다
        return jsonify({'error': '기관명은 두 글자 이상으로 입력해주세요.'}), 400
    mark, err = _parse_mark(data.get('mark'))
    if err:
        return jsonify({'error': err}), 400

    existing = AgencyWeight.query.filter_by(user_id=g.user.id, agency_name=agency_name).first()
    if existing:
        existing.mark = mark
    else:
        existing = AgencyWeight(user_id=g.user.id, agency_name=agency_name, weight=5.0, mark=mark)
        db.session.add(existing)

    db.session.commit()
    return jsonify(existing.to_dict())


@bp.route('/api/agency-weights/<int:weight_id>', methods=['PUT'])
@login_required
def update_agency_weight(weight_id):
    """발주처 표시 바꾸기"""
    aw = AgencyWeight.query.filter_by(id=weight_id, user_id=g.user.id).first_or_404()
    mark, err = _parse_mark(_json_object().get('mark'))
    if err:
        return jsonify({'error': err}), 400
    aw.mark = mark
    db.session.commit()
    return jsonify(aw.to_dict())


@bp.route('/api/agency-weights/<int:weight_id>', methods=['DELETE'])
@login_required
def delete_agency_weight(weight_id):
    """발주처 표시 삭제"""
    aw = AgencyWeight.query.filter_by(id=weight_id, user_id=g.user.id).first_or_404()
    db.session.delete(aw)
    db.session.commit()
    return jsonify({'success': True})
