"""Time the three notice APIs offline against an existing SQLite copy, without starting app.py."""
import argparse
from contextlib import chdir
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
URLS = ('/api/dashboard?fresh=1', '/api/cases/similar', '/api/tenders?per_page=100')


def database_path(value):
    path = Path(value).resolve()
    if not path.is_file():
        raise argparse.ArgumentTypeError(f'File not found: {path}')
    return path


def run(args, scratch):
    from flask import Flask, g, session
    from database import db, User
    import relevance
    import scoring
    import tender_vectors
    from routes.tenders import bp as tenders
    from routes.cases import bp as cases

    # A separate process, no scheduler, usage logging, model downloads or project settings.
    app = Flask(__name__)
    app.config.update(
        TESTING=True, SECRET_KEY='offline-benchmark', NOTICE_CACHE_ENABLED=not args.no_cache,
        SQLALCHEMY_DATABASE_URI='sqlite:///' + args.db.as_posix(),
        SQLALCHEMY_ENGINE_OPTIONS={'creator': lambda: sqlite3.connect(
            args.db.as_uri() + '?mode=ro', uri=True)},
    )
    db.init_app(app)
    app.register_blueprint(tenders)
    app.register_blueprint(cases)
    relevance.SETTINGS_FILE = str(args.settings or scratch / 'settings.json')
    scoring._get_embed_model = lambda block=False: None
    tender_vectors.VEC_DB_PATH = str(args.vectors or scratch / 'vectors.db')
    if args.vectors:
        tender_vectors.connect = lambda: sqlite3.connect(args.vectors.as_uri() + '?mode=ro', uri=True)
    else:
        print('No vector copy supplied. Similarity scores will be unavailable.')
    if args.no_cache:
        for fn in (scoring._clean_title_for_scoring, scoring._detect_business_type):
            setattr(scoring, fn.__name__, getattr(fn, '__wrapped__', fn))

    @app.before_request
    def load_user():
        g.user = db.session.get(User, session['user_id'])

    client = app.test_client()
    with client.session_transaction() as state:
        state['user_id'] = args.user_id
    print(f'cache={"off" if args.no_cache else "default"} blend={relevance.blend_mode()}')
    for i in range(args.repeat):
        for url in URLS:
            start = perf_counter()
            response = client.get(url)
            body = response.get_data()
            ms = (perf_counter() - start) * 1000
            if response.status_code != 200:
                raise SystemExit(f'{url} HTTP {response.status_code}: {response.get_json()}')
            data = response.get_json()
            if 'enabled' in data:
                detail = f"enabled={data['enabled']} items={len(data['items'])}"
            elif 'summary' in data:
                detail = f"matched={data['summary']['keyword_match']}"
            else:
                detail = f"total={data['total']}"
            print(f'{i+1:2} {url:28} {ms:9.2f} ms {len(body):8} bytes  {detail}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True, type=database_path, help='tenders.db copy')
    parser.add_argument('--user-id', required=True, type=int)
    parser.add_argument('--vectors', type=database_path, help='matching vectors.db copy (read-only)')
    parser.add_argument('--settings', type=database_path, help='optional scoring_blend settings copy')
    parser.add_argument('--repeat', type=int, default=3)
    parser.add_argument('--no-cache', action='store_true', help='bypass notice and scoring caches')
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error('--repeat must be positive')
    # Legacy preference fallback uses a relative path. Only DB preferences are benchmarked.
    with TemporaryDirectory() as tmp, chdir(tmp):
        run(args, Path(tmp))


if __name__ == '__main__':
    main()
