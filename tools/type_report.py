"""Read-only business type distribution and today's dashboard top 30. Never imports app.py."""
import argparse
from collections import Counter
from contextlib import chdir, closing
from datetime import datetime, timedelta
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.bench_requests import database_path
import scoring
from routes import tenders
from routes.tenders import UNCLASSIFIED

# The same script can be copied into tools/ on the pre-change revision.
if hasattr(scoring, 'business_type'):
    from goods_rules import DEFAULT_RULES, load_rules, population_sql
else:
    DEFAULT_RULES = None


def readonly(path):
    return sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)


def distribution(conn, now, rules):
    query = (population_sql() if rules else
             """SELECT id, title, agency, demand_agency, status FROM tenders
                WHERE (is_duplicate IS NULL OR is_duplicate=0)
                AND (deadline_date >= ? OR announced_date >= ?) ORDER BY id""")
    counts, removed = Counter(), Counter()
    dates = (str(now), str(now - timedelta(days=30)))
    for tid, title, agency, demand, status in conn.execute(query, dates):
        row = SimpleNamespace(id=tid, title=title, agency=agency, demand_agency=demand, status=status)
        word = rules.match(row) if rules else None
        if word:
            removed[word] += 1
        else:
            name = tenders._search_business_type(row, rules) if rules else tenders._search_business_type(row)
            counts[name] += 1
    return counts, removed


def print_counts(counts, removed, rules):
    kept = sum(counts.values())
    hidden = sum(removed.values())
    print(f'전체 {kept + hidden}  제외 {hidden}  표시 {kept}')
    for name in tenders.BUSINESS_TYPES:
        if name != UNCLASSIFIED:
            print(name, counts[name])
    n = counts[UNCLASSIFIED]
    print(f'{UNCLASSIFIED} {n} ({100 * n / max(1, kept):.2f}%)  표시 기준')
    print(f'제외 포함 전체 미분류 {n + hidden} ({100 * (n + hidden) / max(1, kept + hidden):.2f}%)')
    print('제외 사유별 건수 (제목에 먼저 나온 낱말 하나로 집계)')
    for word in rules.words if rules else ():
        print(word, removed[word])


def recommendations(args, now, scratch):
    from flask import Flask
    from database import db, DismissedTender, User
    from recommendation_feedback import split_recommendations
    import relevance
    import tender_vectors

    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI='sqlite:///' + args.db.as_posix(),
                      SQLALCHEMY_ENGINE_OPTIONS={'creator': lambda: readonly(args.db)})
    db.init_app(app)
    relevance.SETTINGS_FILE = str(args.settings or scratch / 'settings.json')
    tender_vectors.VEC_DB_PATH = str(args.vectors or scratch / 'vectors.db')
    vectors = readonly(args.vectors) if args.vectors else tender_vectors.connect(':memory:')
    uid = args.user_id
    with app.app_context(), closing(vectors):
        if db.session.get(User, uid) is None:
            raise SystemExit('회원 번호를 확인하세요.')
        scorer = relevance.Scorer(uid, vec_conn=vectors)
        print(f'추천 상위 30건  user={uid}  blend={scorer.mode}  vectors={bool(args.vectors)}')
        prefs = scoring.load_user_prefs(uid)
        if not prefs['interest_keywords']:
            print('저장된 관심 키워드 없음')
            return
        skipped = {d.tender_id for d in DismissedTender.query.filter_by(user_id=uid)} | tenders._handled(uid)
        options = {'rules': scorer.rules} if hasattr(scorer, 'rules') else {}
        sections, _ = tenders.dashboard_candidates(now, prefs, skipped, **options)
        pool = [t for rows in sections.values() for t in rows]
        shown, _ = split_recommendations(uid, pool)
        scores = scorer.score(shown)
        ranked = scorer.sort([t for t in shown if scores[t.id]['total'] > 0], scores)
        for rank, tender in enumerate(ranked[:30], 1):
            s = scores[tender.id]
            print(f"{rank:2} {s['total']:5.1f} [{s['business_type']} kw={s['keyword']} "
                  f"type={s['type']} base={s['base']} case={s['case']}] {tender.title}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True, type=database_path)
    parser.add_argument('--user-id', type=int)
    parser.add_argument('--vectors', type=database_path, help='optional matching vectors.db copy')
    parser.add_argument('--settings', type=database_path, help='optional scoring blend settings copy')
    args = parser.parse_args()
    now = datetime.now()
    print('기준', now.isoformat(timespec='seconds'), '마감 전 또는 최근 30일 게시, 중복 표시 제외')
    with closing(readonly(args.db)) as conn:
        rules = DEFAULT_RULES
        if args.user_id is not None and rules is not None:
            rules = load_rules(args.user_id, conn=conn)
        print_counts(*distribution(conn, now, rules), rules)
    if args.user_id is not None:
        # The legacy user-preference fallback reads a relative data/settings.json.
        with TemporaryDirectory() as folder, chdir(folder):
            recommendations(args, now, Path(folder))


if __name__ == '__main__':
    main()
