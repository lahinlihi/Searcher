import os
import sys
# Windows cp949 환경에서 한글·특수문자 출력 시 UnicodeEncodeError 방지
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

from dotenv import load_dotenv
load_dotenv()   # .env 파일 로드 (없으면 조용히 무시)

from settings_manager import settings_manager
from data_manager import DataManager
from flask import Flask, jsonify, g, session, redirect, request
from flask_cors import CORS
from config import Config
from database import db, init_db
from decorators import _current_user
from datetime import datetime, timedelta


def _load_secret_key():
    """
    세션 서명 키. 소스에 적힌 고정값을 쓰지 않는다.

    세션 쿠키는 이 키로 서명된다. 키가 저장소에 올라가 있으면 저장소를 본
    누구나 user_id 를 넣은 쿠키를 만들어 관리자로 들어올 수 있다.
    .env 의 SECRET_KEY(또는 settings.json 의 secret_key)를 쓰고, 둘 다 없으면
    한 번 만들어 .env 에 적어 둔다. 실행 중에만 쓰는 임시 키로 두면 재시작마다
    전원이 로그아웃되므로 파일에 남긴다. .env 는 .gitignore 대상이다.
    """
    key = os.environ.get('SECRET_KEY') or settings_manager.get('secret_key')
    if key:
        return key
    import secrets
    key = secrets.token_hex(32)
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
    with open(env_path, 'a', encoding='utf-8') as f:
        f.write('\n# 세션 서명 키 (자동 생성). 바꾸면 모든 로그인 세션이 끊긴다.\n'
                f'SECRET_KEY={key}\n')
    os.environ['SECRET_KEY'] = key
    print('[보안] SECRET_KEY 가 없어 새로 만들어 .env 에 저장했습니다.')
    return key


app = Flask(__name__)
app.config.from_object(Config)
app.secret_key = _load_secret_key()
app.permanent_session_lifetime = timedelta(days=7)
# 다른 사이트의 폼·이미지·스크립트가 보내는 요청에는 세션 쿠키를 붙이지 않는다.
# (링크를 눌러 들어오는 이동에는 붙는다 — 소셜 로그인 콜백이 이 경우다)
# 브라우저 기본값에 기대지 않고 명시한다.
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'

# ── 리버스 프록시(Cloudflare 등) 지원 ────────────────────────────────────────
# Cloudflare Tunnel / nginx 뒤에서 X-Forwarded-Host, X-Forwarded-Proto 헤더를 신뢰
# → url_for(_external=True)가 localhost:5002 대신 실제 도메인(ht-search.com)을 생성
from werkzeug.middleware.proxy_fix import ProxyFix
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)


def _parse_g2b_dt(s):
    """G2B API 날짜 문자열을 datetime으로 파싱"""
    if not s:
        return None
    s = str(s).strip()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y%m%d%H%M%S', '%Y%m%d%H%M', '%Y%m%d'):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


app.jinja_env.globals['now'] = datetime.now
app.jinja_env.globals['parse_g2b_dt'] = _parse_g2b_dt


@app.after_request
def add_no_cache_headers(response):
    if 'text/html' in response.content_type:
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
    return response


_PUBLIC_HOST = os.environ.get('PUBLIC_HOST', 'ht-search.com')


@app.before_request
def _fix_https_scheme():
    """Cloudflare/리버스 프록시 뒤에서 X-Forwarded-Proto 헤더를 읽어 HTTPS 스킴 적용.
    url_for(_external=True)가 http:// 대신 https://를 생성하도록 보정."""
    proto = request.headers.get('X-Forwarded-Proto', '')
    if proto.lower() == 'https':
        request.environ['wsgi.url_scheme'] = 'https'

    # localhost:5002 직접 접속 → ht-search.com 으로 리다이렉트 (일원화)
    # API 엔드포인트, 정적 파일은 제외 (서버 내부 통신 영향 방지)
    host = request.host  # 예: "localhost:5002"
    if host.startswith('localhost') or host.startswith('127.0.0.1'):
        if not (request.path.startswith('/api/') or request.path.startswith('/static/')):
            path = request.full_path.rstrip('?')
            return redirect(f'https://{_PUBLIC_HOST}{path}', code=301)


@app.before_request
def _block_cross_site_writes():
    """
    다른 사이트에서 보낸 상태 변경 요청을 거부한다 (CSRF 방어).

    로그인한 사람이 다른 사이트를 여는 것만으로, 그 사이트가 이 서버에
    '공고 전체 삭제' 같은 요청을 그 사람 이름으로 보낼 수 있었다.
    브라우저는 POST·PUT·DELETE 에 요청을 낸 페이지의 주소(Origin)를 붙인다.
    그 주소가 이 서버가 아니면 거부한다.

    Origin 이 없는 요청은 통과시킨다. curl·스크립트 같은 브라우저 밖의 호출이고,
    그런 호출에는 남의 로그인 쿠키가 자동으로 붙지 않는다.
    """
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return
    origin = request.headers.get('Origin')
    if not origin:
        if request.headers.get('Sec-Fetch-Site') == 'cross-site':
            return jsonify({'error': '다른 사이트에서 보낸 요청은 처리하지 않습니다.'}), 403
        return
    from urllib.parse import urlsplit
    origin_host = urlsplit(origin).netloc.lower()
    if origin_host in (request.host.lower(), _PUBLIC_HOST.lower()):
        return
    return jsonify({'error': '다른 사이트에서 보낸 요청은 처리하지 않습니다.'}), 403


@app.before_request
def _load_user():
    # 로그인 제출은 이전 계정의 활동이 아니다. 만료 리다이렉트로 새 인증도 막지 않는다.
    if request.endpoint == 'auth.login_page' and request.method == 'POST':
        g.user = None
        return
    g.user = _current_user()
    if g.user:
        now = datetime.utcnow()
        last = g.user.last_login_at
        # 1시간 비활성 → 자동 로그아웃
        if last and (now - last).total_seconds() >= 3600:
            session.clear()
            g.user = None
            if request.path.startswith('/digest/'):
                return  # 공개 수신 중단은 허용하고 메일 상세는 로그인 후 돌아온다.
            if not request.path.startswith('/api/'):
                return redirect('/login?error=session_expired')
            return
        # 최종 접속 시간 갱신 — 5분 스로틀 (DB write 최소화)
        if last is None or (now - last).total_seconds() >= 300:
            g.user.last_login_at = now
            db.session.commit()


@app.template_filter('safe_url')
def safe_url_filter(url):
    """
    외부에서 수집한 주소를 템플릿의 href 에 넣을 때 쓴다.

    Jinja 자동 이스케이프는 < > " 같은 글자만 바꾼다. 주소가 'javascript:...' 로
    시작하면 그대로 통과해, 링크를 누르는 순간 스크립트로 실행된다.
    http(s) 주소와 사이트 내부 경로만 통과시키고 나머지는 '#' 으로 바꾼다.
    화면 스크립트 쪽의 safeUrl(static/js/common.js)과 같은 규칙이다.
    """
    u = (url or '').strip()
    if u.lower().startswith(('http://', 'https://')) or (u.startswith('/') and not u.startswith('//')):
        return u
    return '#'


@app.template_filter('format_price')
def format_price_filter(price):
    """금액을 한글 단위로 표현: 8억 4천만원, 7억 6천 3백 63만원 등"""
    if not price:
        return '미정'
    price = int(price)
    if price <= 0:
        return '0원'

    eok = price // 100_000_000
    man = (price % 100_000_000) // 10_000

    def _man_str(m):
        """만 단위 숫자를 한글 단위 문자열로 변환. 예: 4000→4천, 7200→7천 2백, 6363→6천 3백 63"""
        cheon = m // 1000
        baek  = (m % 1000) // 100
        sub   = m % 100        # 십·일 자리를 숫자로 그대로 표기
        parts = []
        if cheon: parts.append(f'{cheon}천')
        if baek:  parts.append(f'{baek}백')
        if sub:   parts.append(str(sub))
        return ' '.join(parts) + '만'

    if eok > 0:
        if man == 0:
            return f'{eok}억원'
        return f'{eok}억 {_man_str(man)}원'
    elif man > 0:
        return _man_str(man) + '원'
    else:
        return f'{price:,}원'


@app.errorhandler(500)
def internal_error(error):
    db.session.rollback()
    return jsonify({'error': 'Internal server error'}), 500


# Initialize extensions
CORS(app)
init_db(app)
app.data_manager = DataManager(app)

# Flask-Mail 초기화 (MAIL_SERVER 환경변수 있을 때만 활성)
from flask_mail import Mail
app.config['MAIL_SERVER']   = os.environ.get('MAIL_SERVER', '')
app.config['MAIL_PORT']     = int(os.environ.get('MAIL_PORT', 587))
app.config['MAIL_USE_TLS']  = True
app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME', '')
app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD', '')
app.config['MAIL_DEFAULT_SENDER'] = os.environ.get('MAIL_USERNAME', '')
mail = Mail(app)
app.extensions['mail'] = mail

# OAuth 초기화 (authlib)
from authlib.integrations.flask_client import OAuth
oauth = OAuth(app)

oauth.register(
    name='kakao',
    client_id=os.environ.get('KAKAO_CLIENT_ID', ''),
    client_kwargs={
        'scope': 'profile_nickname',
        'token_endpoint_auth_method': 'none',  # 카카오: client_secret 미사용 시
    },
    access_token_url='https://kauth.kakao.com/oauth/token',
    authorize_url='https://kauth.kakao.com/oauth/authorize',
    api_base_url='https://kapi.kakao.com/',
)

oauth.register(
    name='google',
    client_id=os.environ.get('GOOGLE_CLIENT_ID', ''),
    client_secret=os.environ.get('GOOGLE_CLIENT_SECRET', ''),
    server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',
    client_kwargs={'scope': 'openid email profile'},
)

oauth.register(
    name='naver',
    client_id=os.environ.get('NAVER_CLIENT_ID', ''),
    client_secret=os.environ.get('NAVER_CLIENT_SECRET', ''),
    client_kwargs={
        'scope': 'profile',
        'token_endpoint_auth_method': 'client_secret_post',
    },
    access_token_url='https://nid.naver.com/oauth2.0/token',
    authorize_url='https://nid.naver.com/oauth2.0/authorize',
    api_base_url='https://openapi.naver.com/v1/nid/',
)

app.extensions['oauth'] = oauth

# Register blueprints
from routes.auth import bp as auth_bp
from routes.admin import bp as admin_bp
from routes.pages import bp as pages_bp
from routes.tenders import bp as tenders_bp
from routes.history import bp as history_bp
from routes.awards import bp as awards_bp
from routes.bookmarks import bp as bookmarks_bp
from routes.filters import bp as filters_bp
from routes.settings import bp as settings_bp
from routes.data import bp as data_bp
from routes.analysis import bp as analysis_bp
from routes.newsletter import bp as newsletter_bp
from routes.cases import bp as cases_bp
from routes.reasons import bp as reasons_bp

app.register_blueprint(auth_bp)
app.register_blueprint(admin_bp)
app.register_blueprint(pages_bp)
app.register_blueprint(tenders_bp)
app.register_blueprint(history_bp)
app.register_blueprint(awards_bp)
app.register_blueprint(bookmarks_bp)
app.register_blueprint(filters_bp)
app.register_blueprint(settings_bp)
app.register_blueprint(data_bp)
app.register_blueprint(analysis_bp)
app.register_blueprint(newsletter_bp)
app.register_blueprint(cases_bp)
app.register_blueprint(reasons_bp)
from routes.digest import bp as digest_bp
from digest_jobs import initialize_mail, schedule_mail

initialize_mail(app)
app.register_blueprint(digest_bp)
import usage_monitor
usage_monitor.install(app)


def _free_port(port: int) -> None:
    """시작 전 해당 포트를 점유한 프로세스를 안전하게 종료한다."""
    import psutil
    import os
    current_pid = os.getpid()
    targets = []
    try:
        for conn in psutil.net_connections(kind='tcp'):
            if conn.laddr.port == port and conn.status == psutil.CONN_LISTEN:
                if conn.pid and conn.pid != current_pid:
                    targets.append(conn.pid)
    except (psutil.AccessDenied, AttributeError):
        pass

    for pid in set(targets):
        try:
            proc = psutil.Process(pid)
            print(f"[서버] 포트 {port} 점유 프로세스(PID {pid}: {proc.name()}) 종료 중...")
            proc.terminate()          # SIGTERM → 정상 종료 시도
            proc.wait(timeout=5)
        except psutil.NoSuchProcess:
            pass
        except psutil.TimeoutExpired:
            try:
                proc.kill()           # 응답 없으면 SIGKILL
                proc.wait(timeout=3)
            except psutil.NoSuchProcess:
                pass
        except psutil.AccessDenied:
            print(f"[서버] PID {pid} 종료 권한 없음 — 다른 포트를 사용하거나 관리자로 실행하세요.")


def _init_ops_logging():
    """운영 로그를 켠다 — 이 뒤의 모든 출력이 시각·수준과 함께 logs/ 에 남는다 (계약서 6부).

    로그를 켜지 못해도 서버는 떠야 하므로 실패는 한 줄 알리고 넘어간다.
    """
    try:
        import os
        from opslog import setup as ops_setup, capture as ops_capture, lifecycle as ops_lifecycle
        log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')
        ops_setup.configure(log_dir)
        ops_capture.install()
        return ops_lifecycle.install(log_dir)
    except Exception as e:
        print(f"[로그] 운영 로그를 켜지 못했습니다 (서버는 계속 뜹니다): {type(e).__name__}: {e}")
        return None


if __name__ == '__main__':
    _init_ops_logging()
    print("=" * 50)
    print("입찰공고 통합 검색 시스템 시작")
    print(f"서버 주소: http://localhost:{Config.PORT}")
    print("=" * 50)

    # 포트 점유 프로세스 정리 (좀비 소켓 방지)
    _free_port(Config.PORT)

    # 설정 파일 로드
    settings_manager.load_settings()

    app.crawler_scheduler = None
    # 스케줄러 시작
    if Config.AUTO_CRAWL_ENABLED:
        try:
            from scheduler import CrawlScheduler
            app.crawler_scheduler = CrawlScheduler(app)
            app.crawler_scheduler.start()
        except Exception as e:
            import traceback
            print(f"[스케줄러] 초기화 실패 — 크롤링 기능이 비활성화됩니다.")
            print(f"[스케줄러] 오류: {e}")
            traceback.print_exc()

    # 임베딩 모델을 백그라운드에서 미리 로딩 (첫 요청 지연 방지)
    import threading as _t
    def _preload_embed():
        try:
            from scoring import _get_embed_model
            _get_embed_model()
        except Exception as _e:
            print(f"[임베딩] 사전 로딩 실패 (규칙 점수로 폴백): {_e}")
    _t.Thread(target=_preload_embed, daemon=True).start()

    # 초기 화면에서 분류 작업을 기다리지 않도록 한다. 수집이 끝난 뒤에는 변경분이 있을 때만 준비한다.
    def _prepare_trends():
        try:
            from market.trends import prepare_defaults
            prepare_defaults(app)
        except Exception:
            app.logger.exception('사업동향 사전 집계 실패')

    _t.Thread(target=_prepare_trends, daemon=True).start()
    if app.crawler_scheduler:
        try:
            schedule_mail(app, app.crawler_scheduler.scheduler)
        except Exception:
            app.logger.exception('개인 메일 자동 발송 예약 실패')
        try:
            app.crawler_scheduler.scheduler.add_job(
                _prepare_trends, 'interval', minutes=1, id='prepare_trends', coalesce=True, max_instances=1)
        except Exception:
            app.logger.exception('사업동향 사전 집계 예약 실패')


    try:
        from waitress import serve
        print(f"[서버] waitress WSGI 서버로 시작합니다 (port {Config.PORT})")
        # trusted_proxy='*': 모든 역방향 프록시(Cloudflare 등)의 X-Forwarded-* 헤더 신뢰
        # trusted_proxy_headers: 신뢰할 헤더 목록 (scheme·host 자동 반영)
        serve(app, host=Config.HOST, port=Config.PORT, threads=8,
              connection_limit=200, cleanup_interval=30, channel_timeout=120,
              trusted_proxy='*',
              trusted_proxy_headers='x-forwarded-for x-forwarded-host x-forwarded-proto x-forwarded-port',
              log_untrusted_proxy_headers=True)
    except ImportError:
        print("[서버] waitress 미설치 — Flask 개발 서버로 폴백합니다")
        app.run(host=Config.HOST, port=Config.PORT, debug=False,
                threaded=True, use_reloader=False)
    finally:
        # 서버 종료 시 스케줄러도 중지
        if app.crawler_scheduler:
            app.crawler_scheduler.stop()
