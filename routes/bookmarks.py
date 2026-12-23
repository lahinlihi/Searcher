from flask import Blueprint, request, jsonify, g
from access import sharing_scope
from routes import format_deadline
from database import db, Tender, Bookmark, TenderMemo, TenderView, UserPreference, CaseExample
from decorators import login_required
from scoring import load_user_prefs
from relevance import Scorer
from deduplication import inactive_notices
from sqlalchemy.orm import joinedload
from datetime import datetime

bp = Blueprint('bookmarks', __name__)


@bp.route('/api/bookmarks', methods=['GET'])
@login_required
def api_bookmarks():
    """관심공고 목록 조회 (공고 상세 + 적합도 점수 포함)"""
    try:
        uid = g.user.id
        _uprefs = load_user_prefs(uid)
        include_keywords = _uprefs['interest_keywords']
        bookmarks = (
            Bookmark.query
            .filter_by(user_id=uid)
            .options(joinedload(Bookmark.tender))
            .order_by(Bookmark.created_at.desc())
            .all()
        )

        # memo_count 배치 조회
        from sqlalchemy import func as _sql_func2
        _bm_ids = [b.tender_id for b in bookmarks if b.tender]
        _bm_memo_counts = {}
        if _bm_ids:
            _bm_rows = db.session.query(
                TenderMemo.tender_id, _sql_func2.count(TenderMemo.id).label('cnt')
            ).filter(sharing_scope(uid).includes(TenderMemo.user_id),
                     TenderMemo.tender_id.in_(_bm_ids)).group_by(TenderMemo.tender_id).all()
            _bm_memo_counts = {r[0]: r[1] for r in _bm_rows}

        saved = [b.tender for b in bookmarks if b.tender]
        _scores = Scorer(uid).score(saved)
        inactive = inactive_notices(saved)
        result = []
        for b in bookmarks:
            tender = b.tender
            if not tender:
                continue
            r = _scores[tender.id]
            label_bonus = Bookmark.LABEL_BONUS.get(b.label or '', 0)
            d = tender.to_dict(interest_keywords=include_keywords)
            d['inactive_reason'] = inactive.get(tender.tender_number)
            d['relevance_score'] = min(100.0, round(r['total'] + label_bonus, 1))   # 라벨 보너스는 100 에서 자른다
            d['label_bonus'] = label_bonus
            d['business_type'] = r['business_type']
            d['score_breakdown'] = Scorer.breakdown(r)
            if r.get('nearest_case'):
                d['nearest_case'] = r['nearest_case']
            d['bookmark_id'] = b.id
            d['bookmark_label'] = b.label or ''
            d['bookmark_note'] = b.user_note or ''
            d['bookmarked_at'] = b.created_at.isoformat()
            d['memo_count'] = _bm_memo_counts.get(tender.id, 0)
            result.append(d)
        import reasons
        reasons.attach_flags(uid, result)
        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


def _unread_memo_conditions(user):
    """회사 범위 안에서 가입 후 도착한 타인 메모 중 아직 읽지 않은 것만 센다."""
    already_read = db.session.query(TenderView.id).filter(
        TenderView.user_id == user.id,
        TenderView.tender_id == TenderMemo.tender_id,
        TenderView.viewed_at >= TenderMemo.created_at,
    ).exists()
    conditions = [TenderMemo.user_id != user.id, ~already_read]
    if user.created_at:
        conditions.append(TenderMemo.created_at >= user.created_at)
    # 예전 전체 확인 기록은 존중하되 목록을 여는 것만으로 갱신하지 않는다.
    last_seen = db.session.query(UserPreference.memos_last_seen_at).filter_by(user_id=user.id).scalar()
    if last_seen:
        conditions.append(TenderMemo.created_at > last_seen)
    return conditions


@bp.route('/api/memos/tenders')
@login_required
def api_memo_tenders():
    """같은 회사의 메모가 있는 공고 목록 (최신 메모순 + 개인 열람 여부 포함)"""
    try:
        from sqlalchemy import func
        uid = g.user.id

        # 사용자 선호도 (점수 계산용)
        _uprefs = load_user_prefs(uid)
        include_keywords = _uprefs['interest_keywords']

        visible = sharing_scope(uid).includes(TenderMemo.user_id)
        latest = func.max(TenderMemo.created_at)
        subq = db.session.query(
            TenderMemo.tender_id,
            func.count(TenderMemo.id).label('memo_count'),
            latest.label('latest_memo_at'),
            func.count(TenderMemo.id).filter(*_unread_memo_conditions(g.user)).label('unread'),
            func.row_number().over(order_by=(latest.desc(), TenderMemo.tender_id.desc())).label('position'),
        ).filter(visible).group_by(TenderMemo.tender_id).subquery()

        # 최근 200건을 유지하면서 오래된 미열람도 알림에서 찾아갈 수 있게 한다.
        rows = (db.session.query(Tender, subq.c.memo_count, subq.c.latest_memo_at, subq.c.unread)
                .join(subq, Tender.id == subq.c.tender_id)
                .filter(db.or_(subq.c.position <= 200, subq.c.unread > 0))
                .order_by(subq.c.position).all())

        # 열람 기록 일괄 조회
        _mt_ids = [r[0].id for r in rows]
        _view_map = {}
        if _mt_ids:
            _views = TenderView.query.filter(
                TenderView.user_id == uid,
                TenderView.tender_id.in_(_mt_ids)
            ).all()
            _view_map = {v.tender_id: v.viewed_at for v in _views}

        # 최신 메모 1개 조회
        _latest_memos = {}
        if _mt_ids:
            _all_memos = TenderMemo.query\
                .filter(visible, TenderMemo.tender_id.in_(_mt_ids))\
                .order_by(TenderMemo.tender_id, TenderMemo.created_at.desc(), TenderMemo.id.desc()).all()
            _seen = set()
            for m in _all_memos:
                if m.tender_id not in _seen:
                    _latest_memos[m.tender_id] = m.to_dict()
                    _seen.add(m.tender_id)

        _scores = Scorer(uid).score([r[0] for r in rows])
        data = []
        for tender, memo_count, latest_memo_at, unread in rows:
            d = tender.to_dict(interest_keywords=include_keywords)
            d['memo_count'] = memo_count
            d['latest_memo_at'] = (latest_memo_at.isoformat() + 'Z') if latest_memo_at else None
            d['latest_memo'] = _latest_memos.get(tender.id)
            viewed_at = _view_map.get(tender.id)
            d['is_unread'] = bool(unread)
            d['viewed_at'] = (viewed_at.isoformat() + 'Z') if viewed_at else None
            # 적합도 점수
            d['relevance_score'] = _scores[tender.id]['total']
            d['business_type'] = _scores[tender.id]['business_type']
            d['score_breakdown'] = Scorer.breakdown(_scores[tender.id])
            data.append(d)

        return jsonify(data)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/bookmarks/toggle', methods=['POST'])
@login_required
def api_bookmark_toggle():
    """관심공고 토글 (추가/삭제)"""
    try:
        data = request.json or {}
        tender_id = data.get('tender_id')
        if not tender_id:
            return jsonify({'error': 'tender_id 필요'}), 400

        existing = Bookmark.query.filter_by(tender_id=tender_id, user_id=g.user.id).first()
        # 신고·좋음으로 이미 선택한 공고는 별표를 바꿔도 비교 대상에서 빠지지 않는다.
        overlap = CaseExample.query.filter_by(user_id=g.user.id, tender_id=tender_id).first()
        if existing:
            notice = {} if overlap else Scorer(g.user.id).threshold_notice(tender_id, adding=False)
            db.session.delete(existing)
            db.session.commit()
            return jsonify({'bookmarked': False, **notice})
        else:
            bookmark = Bookmark(tender_id=tender_id, user_id=g.user.id, user_note='')
            db.session.add(bookmark)
            db.session.flush()
            notice = {} if overlap else Scorer(g.user.id).threshold_notice(tender_id, adding=True)
            db.session.commit()
            return jsonify({'bookmarked': True, 'bookmark_id': bookmark.id, **notice})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/bookmarks/<int:bookmark_id>/label', methods=['POST'])
@login_required
def api_bookmark_label(bookmark_id):
    """관심공고 라벨 설정"""
    try:
        data = request.json or {}
        label = data.get('label', '')
        valid_labels = [k for k, _ in Bookmark.LABEL_CHOICES] + ['']
        if label not in valid_labels:
            return jsonify({'error': '유효하지 않은 라벨'}), 400
        # 본인 북마크만. id 만으로 찾으면 남의 북마크 라벨을 바꿀 수 있다.
        b = Bookmark.query.filter_by(
            id=bookmark_id, user_id=g.user.id).first()
        if b is None:
            return jsonify({'error': '북마크를 찾을 수 없습니다.'}), 404
        b.label = label or None
        db.session.commit()
        return jsonify({'label': b.label, 'label_bonus': Bookmark.LABEL_BONUS.get(b.label or '', 0)})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/bookmarks/ids', methods=['GET'])
@login_required
def api_bookmark_ids():
    """북마크된 tender_id 목록"""
    try:
        ids = [b.tender_id for b in Bookmark.query.filter_by(user_id=g.user.id).with_entities(Bookmark.tender_id).all()]
        return jsonify(ids)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/memos/unread-count')
@login_required
def api_memos_unread_count():
    """검토공고 미열람 탭과 같은 공고 수 및 최신 메모 미리보기."""
    try:
        visible = sharing_scope(g.user.id).includes(TenderMemo.user_id)
        query = TenderMemo.query.join(Tender).filter(visible, *_unread_memo_conditions(g.user))

        new_memos = query.order_by(TenderMemo.created_at.desc(), TenderMemo.id.desc()).all()

        # 공고별로 묶기 (중복 제거, 최신 메모 기준)
        seen_tids = set()
        tenders_with_memos = []
        for m in new_memos:
            if m.tender_id in seen_tids:
                continue
            seen_tids.add(m.tender_id)
            if len(tenders_with_memos) < 10:
                tenders_with_memos.append({
                    'memo_id': m.id,
                    'tender_id': m.tender_id,
                    'tender_title': m.tender.title if m.tender else '',
                    'deadline_label': format_deadline(m.tender.deadline_date) if m.tender else '',
                    'author': m.user.display_name if m.user else '알 수 없음',
                    'content_preview': m.content[:60] + ('...' if len(m.content) > 60 else ''),
                    'created_at': m.created_at.isoformat() + 'Z',
                })

        return jsonify({
            'count': len(seen_tids),
            'tenders': tenders_with_memos,
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/memos/mark-seen', methods=['POST'])
@login_required
def api_memos_mark_seen():
    """이전 클라이언트의 명시적 전체 확인 요청 처리"""
    try:
        uid = g.user.id
        pref = UserPreference.query.filter_by(user_id=uid).first()
        if not pref:
            pref = UserPreference(user_id=uid)
            db.session.add(pref)
        pref.memos_last_seen_at = datetime.utcnow()
        db.session.commit()
        return jsonify({'ok': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500
