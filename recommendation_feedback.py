"""추천에만 적용하는 공고 선별과 개인별 제외 피드백."""
from contextlib import closing
from datetime import timedelta
from pathlib import Path
import sqlite3

import numpy as np

import case_scoring
from database import DismissedTender, RecommendationOverride, Tender, TenderReason, db
from deduplication import normalize_agency, normalize_title
from notice_kinds import is_staff_hiring
import tender_vectors


# 같은 분야라 여러 번 제외한 경우만 다른 공고로 일반화한다. 수치는 제목 벡터의 코사인 유사도다.
_CLOSE = .70
_SUPPORT = .60
_MARGIN = .10


def _buyer(t):
    return normalize_agency(t.demand_agency or t.agency)


def _prior_spec(row, specs):
    """사전규격에서 이미 제외한 동일 발주처·제목의 후속 본입찰을 찾는다."""
    if row.status == '사전규격' or not row.announced_date or not row.source_site.startswith('나라장터 API'):
        return None
    return next((s for s in specs if s.announced_date and _buyer(row) == _buyer(s)
                 and _buyer(s) not in ('', '-', '미상')
                 and timedelta() <= row.announced_date - s.announced_date <= timedelta(days=90)), None)


def _similar(pool, negatives, positives):
    """이미 저장된 벡터만 읽는다. 긍정 사례와 비슷하거나 근거가 부족하면 그대로 둔다."""
    if not pool or len(negatives) < 2:
        return {}
    ids = [t.id for t in negatives + positives + pool]
    try:
        with closing(sqlite3.connect(Path(tender_vectors.VEC_DB_PATH).as_uri() + '?mode=ro',
                                     uri=True, timeout=1)) as conn:
            vectors = tender_vectors.load(conn, ids)
    except (sqlite3.Error, ValueError):
        return {}
    vectors = {key: v for key, v in vectors.items()
               if v.shape == (tender_vectors.DIM,) and np.isfinite(v).all()}
    negatives = [t for t in negatives if t.id in vectors]
    pool = [t for t in pool if t.id in vectors]
    if len(negatives) < 2 or not pool or any(t.id not in vectors for t in positives):
        return {}
    avoid = np.stack([vectors[t.id] for t in negatives])
    want = np.stack([vectors[t.id] for t in positives]) if positives else None
    result = {}
    for start in range(0, len(pool), 512):
        batch = pool[start:start+512]
        titles = np.stack([vectors[t.id] for t in batch])
        scores = titles @ avoid.T
        # 관심 사례가 없으면 보다 뚜렷한 유사성만 인정한다.
        best_good = (titles @ want.T).max(axis=1) if want is not None else np.full(len(batch), .70)
        for row, sims, positive in zip(batch, scores, best_good):
            first, second = np.argpartition(-sims, 1)[:2]
            if (sims[first] >= _CLOSE and sims[second] >= _SUPPORT
                    and sims[first] - positive >= _MARGIN
                    and avoid[first] @ avoid[second] >= _SUPPORT):
                result[row.id] = [negatives[first], negatives[second]]
    return result


def feedback_matches(uid, rows):
    """공고 ID별로 자동 제외의 근거가 된 본인 사례만 돌려준다."""
    if uid is None or not rows:
        return {}
    rejected = (Tender.query.join(DismissedTender, DismissedTender.tender_id == Tender.id)
                .join(TenderReason, TenderReason.tender_id == Tender.id)
                .filter(DismissedTender.user_id == uid, TenderReason.user_id == uid,
                        TenderReason.reason == 'field').order_by(Tender.id.desc()).all())
    if not rejected:
        return {}
    protected = case_scoring.good_case_ids(uid)
    protected.update(i for i, in db.session.query(TenderReason.tender_id).filter_by(user_id=uid, reason='eligible'))
    restored = {i for i, in db.session.query(RecommendationOverride.tender_id).filter_by(user_id=uid)}
    positives = Tender.query.filter(Tender.id.in_(protected)).all() if protected else []
    keep = {normalize_title(t.title) for t in positives}
    by_title, specs = {}, {}
    for example in rejected:
        key = normalize_title(example.title)
        if not key or key in keep:
            continue
        by_title.setdefault(key, example)
        if example.status == '사전규격':
            specs.setdefault(key, []).append(example)
    result, pool = {}, []
    for t in rows:
        key = normalize_title(t.title)
        if t.id in restored or not key or key in keep:
            continue
        previous = _prior_spec(t, specs.get(key, ()))
        if previous:
            result[t.id] = [previous]
        else:
            pool.append(t)
    result.update(_similar(pool, list(by_title.values()), positives))
    return result


def split_recommendations(uid, rows):
    # 직접 채용은 개인 피드백으로 숨긴 공고가 아니므로 복원 목록에도 넣지 않는다.
    rows = [t for t in rows if not is_staff_hiring(t.title, t.status)]
    matches = feedback_matches(uid, rows)
    shown, hidden = [], []
    for row in rows:
        if row.id in matches:
            hidden.append(dict(id=row.id, title=row.title, reason='사업영역이 다름',
                               type='spec' if len(matches[row.id]) == 1 else 'similar',
                               examples=[dict(id=t.id, title=t.title) for t in matches[row.id]]))
        else:
            shown.append(row)
    return shown, hidden
