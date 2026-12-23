"""공고번호별 후속 차수와 마감일별 알리오 취소 근거만 앱 안에서 공유한다."""
from pathlib import Path
import sqlite3
from threading import Lock
from time import monotonic
from weakref import finalize


_TTL = 30
_MAX_KEYS = 16_384


class NoticeCache:
    def __init__(self, path):
        self._lock = Lock()
        self._entries = {}
        self._expires = 0
        self._version = None
        # data_version은 같은 연결에서만 비교할 수 있고, 그 연결 자신의 커밋은 세지 않는다.
        # 풀의 요청 연결과 별도로 읽기 전용 연결 하나를 잠금 안에서만 쓴다.
        self._watch = sqlite3.connect(Path(path).as_uri() + '?mode=ro', uri=True,
                                      check_same_thread=False, timeout=0)
        self.close = finalize(self, self._watch.close)

    def _revision(self):
        try:
            return self._watch.execute('PRAGMA data_version').fetchone()[0]
        except sqlite3.Error:
            return None  # 쓰기 잠금 등으로 확인할 수 없으면 공유하지 않는다.

    def get_many(self, keys, load):
        """키는 원번호(str) 또는 마감(datetime), 값은 불변 튜플. 빈 결과도 저장한다."""
        with self._lock:
            version = self._revision()
            if version is None or len(keys) > _MAX_KEYS:
                return load(keys)
            now = monotonic()
            if version != self._version or now >= self._expires:
                self._entries.clear()
                self._version = version
                self._expires = now + _TTL
            missing = [key for key in keys if key not in self._entries]
            if missing:
                if len(self._entries) + len(missing) > _MAX_KEYS:
                    self._entries.clear()
                    missing = keys
                loaded = load(missing)
                # 조회 도중 커밋된 경우 이전·이후 근거를 섞거나 다음 요청에 넘기지 않는다.
                if version != self._revision():
                    self._entries.clear()
                    return load(keys)
                self._entries.update({k: loaded.get(k, ()) for k in missing})
            return {k: self._entries[k] for k in keys}


def lookup(keys, load):
    """쓰기 중인 세션은 기존 쿼리로 읽어 미커밋 값이 다른 요청에 보이지 않게 한다."""
    from flask import current_app
    from database import db

    if not keys:
        return {}
    session = db.session()
    if (not current_app.config.get('NOTICE_CACHE_ENABLED', True)
            or session.new or session.dirty or session.deleted
            or db.engine.dialect.name != 'sqlite'
            or session.connection().connection.driver_connection.in_transaction):
        return load(keys)
    cache = current_app.extensions.get('notice_cache')
    if cache is None:
        path = db.engine.url.database
        if not path or not Path(path).is_absolute():
            return load(keys)
        try:
            cache = current_app.extensions.setdefault('notice_cache', NoticeCache(path))
        except sqlite3.Error:
            return load(keys)
    return cache.get_many(keys, load)
