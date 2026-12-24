from flask import Blueprint, render_template, g, redirect, request
from access import sharing_scope
from routes import format_deadline
from database import db, Tender, UserPreference, AgencyWeight, TenderView
from decorators import legacy_staff_required, login_required, admin_required, trends_required
from datetime import datetime
from scoring import business_type as classify_business, load_interest_keywords, load_budget_range
from goods_rules import load_rules
from relevance import score_basis_description

bp = Blueprint('pages', __name__)


@bp.app_context_processor
def staff_navigation():
    user = getattr(g, 'user', None)
    scope = sharing_scope(user.id) if user else None
    return {'sharing': scope, 'legacy_staff': user and user.role in ('admin', 'moderator')
            and scope.legacy_owner}


@bp.app_errorhandler(404)
def not_found(error):
    from flask import jsonify
    if request.path.startswith('/api/'):
        return jsonify({'error': 'Not found'}), 404
    return render_template('404.html'), 404


@bp.route('/test')
def test():
    return 'Server is working!'


@bp.route('/')
@bp.route('/recommendations')
@login_required
def recommendations():
    # 예전에 저장한 동향 링크만 별도 화면으로 넘긴다. 일반 접속과 로고는 추천공고다.
    if (request.path == '/' and g.user.can_view_trends
            and request.args.get('view') in ('overview', 'topics', 'interest')):
        return redirect('/trends?' + request.query_string.decode('latin-1'))
    return render_template('dashboard.html', saved_budget=load_budget_range(g.user.id))


@bp.route('/trends')
@trends_required
def trends():
    return render_template('trends.html')


@bp.route('/cases')
@login_required
def cases_page():
    """놓친 공고 신고 · 채점 · 사례 점수 정렬"""
    return render_template('cases.html', score_basis=score_basis_description())


@bp.route('/search')
@login_required
def search_page():
    """검색 페이지"""
    from database import Filter
    filter_id = request.args.get('filter_id', type=int)
    preset = Filter.query.filter_by(id=filter_id, user_id=g.user.id).first() if filter_id else None
    return render_template('search.html', preset=preset.to_dict() if preset else None)


@bp.route('/filters')
@login_required
def filters_page():
    """필터 관리 페이지"""
    return render_template('filters.html', score_basis=score_basis_description())


@bp.route('/settings/goods')
@login_required
def goods_settings_page():
    editable = g.user.role in ('admin', 'moderator')
    return render_template('goods_settings.html', editable=editable,
                           lists=None if editable else load_rules(g.user.id).as_dict())


@bp.route('/settings')
@admin_required
@legacy_staff_required
def settings_page():
    """설정 페이지"""
    return render_template('settings.html')


@bp.route('/bookmarks')
@login_required
def bookmarks_page():
    """관심공고 페이지"""
    return render_template('bookmarks.html')


@bp.route('/review-tenders')
@login_required
def review_tenders_page():
    """검토공고 페이지"""
    return render_template('review_tenders.html')


@bp.route('/logs')
@admin_required
@legacy_staff_required
def logs_page():
    """로그 페이지"""
    from digest_freshness import crawl_times
    from notice_health import run_summary
    conn = db.session.connection().connection.driver_connection
    return render_template('logs.html', today=run_summary(conn, crawl_times(), datetime.now()))


@bp.route('/quality')
@admin_required
@legacy_staff_required
def quality_page():
    return render_template('quality.html', mode='quality')


@bp.route('/conflicts')
@admin_required
@legacy_staff_required
def conflicts_page():
    return render_template('quality.html', mode='conflicts')


@bp.route('/tender/<int:tender_id>')
@login_required
def tender_detail(tender_id):
    """공고 상세 페이지"""
    import json as _json
    tender = Tender.query.get_or_404(tender_id)

    # 교차 게시의 일치가 확인됐을 때만 더 정확한 시각을 쓴다. 원본과 사용자 기록은 분리한다.
    from deduplication import detail_partner
    partner = detail_partner(tender)
    deadline_record = (partner if partner and tender.deadline_date_only and partner.deadline_date
                       and not partner.deadline_date_only and partner.deadline_date.date() == tender.deadline_date.date()
                       else tender)
    days_left = 0
    if deadline_record.deadline_date:
        days_left = (deadline_record.deadline_date - datetime.now()).days

    # 마감일이 지났으면 is_expired=True (사전규격 포함)
    is_expired = days_left < 0

    # extra_data 파싱 (G2B 추가 필드)
    extra = {}
    if tender.extra_data:
        try:
            extra = _json.loads(tender.extra_data)
        except Exception:
            pass

    # 매칭 점수 계산
    uid = g.user.id if g.user else None
    interest_keywords = load_interest_keywords(uid)
    nearest_case, type_max, agency_mark = None, 25.0, None
    matched_keywords, fit_band_info = [], ('low', '약함')
    if interest_keywords:
        from relevance import Scorer
        _scorer = Scorer(uid)
        rules = _scorer.rules
        _r = _scorer.score([tender], explain=True)[tender.id]
        relevance_score, business_type = _r['total'], _r['business_type']
        score_breakdown = Scorer.breakdown(_r)
        nearest_case, type_max, agency_mark = _r['nearest_case'], _scorer.tmax, _r['agency']
        from relevance import fit_band
        fit_band_info = fit_band(relevance_score)
        matched_keywords = _r['score_matches']
    else:
        rules = load_rules(uid)
        relevance_score, business_type = None, classify_business(tender, rules)[0]
        score_breakdown = None

    # 열람 기록 저장 (upsert)
    if uid:
        try:
            view = TenderView.query.filter_by(user_id=uid, tender_id=tender_id).first()
            if view:
                view.viewed_at = datetime.utcnow()
                view.cleared_at = None      # 다시 열어 봤으면 '읽은 공고'에 다시 나온다
            else:
                db.session.add(TenderView(user_id=uid, tender_id=tender_id, viewed_at=datetime.utcnow()))
            db.session.commit()
        except Exception:
            db.session.rollback()

    import reasons
    eligibility_flags = reasons.flags(uid, {tender.id: tender.title}).get(tender.id, []) if uid else []

    from deduplication import inactive_notices
    from notice_audit import followup_notice
    followup = followup_notice(db.session.connection().connection.driver_connection, tender.id)
    return render_template('detail.html', tender=tender, days_left=days_left,
                           goods_word=rules.match(tender),
                           partner=partner, deadline_record=deadline_record, followup=followup,
                           format_deadline=format_deadline,
                           inactive_reason=inactive_notices([tender]).get(tender.tender_number),
                           is_expired=is_expired, extra=extra,
                           relevance_score=relevance_score, business_type=business_type,
                           score_breakdown=score_breakdown,
                           score_basis=score_basis_description(_scorer.mode) if interest_keywords else None,
                           nearest_case=nearest_case, type_max=type_max, agency_mark=agency_mark,
                           matched_keywords=matched_keywords, fit_band=fit_band_info,
                           eligibility_flags=eligibility_flags)
