"""동향을 볼 때만 적용하는 개인 설정. 기존 검색어는 선택용으로만 읽는다."""
import json
import re
import unicodedata

from database import db, Filter, HiddenTrendTopic, TrendPreference, UserPreference
from market.fields import FIELD_NAMES, preserve_word_boundaries


_SKIP = re.compile(r'[\s·/()\[\]-]+')


def _key(value):
    return _SKIP.sub('', unicodedata.normalize('NFKC', value).casefold())


def _keywords(words, *, strict):
    unique = {}
    for w in words:
        label = w.strip() if isinstance(w, str) else ''
        if not 1 <= len(label) <= 40 or not _key(label):
            if strict:
                raise ValueError('제외어는 1~40자로 입력해 주세요. 구분 기호만 사용할 수 없습니다.')
            continue
        unique.setdefault(_key(label), label)
    return list(unique.values())


def save_visibility(user_id, data):
    if not isinstance(data, dict) or set(data) != {'fields', 'keywords'}:
        raise ValueError('숨길 분야와 제목 제외어를 함께 보내 주세요.')
    fields, words = data['fields'], data['keywords']
    if not isinstance(fields, list) or any(name not in FIELD_NAMES for name in fields):
        raise ValueError('목록에서 숨길 분야를 선택해 주세요.')
    if not isinstance(words, list) or len(words) > 60:
        raise ValueError('제목 제외어는 최대 60개까지 저장할 수 있습니다.')
    fields, words = list(dict.fromkeys(fields)), _keywords(words, strict=True)
    row = db.session.get(TrendPreference, user_id)
    if row is None:
        row = TrendPreference(user_id=user_id)
        db.session.add(row)
    row.fields, row.keywords = fields, words
    db.session.commit()
    return dict(fields=fields, keywords=words)


def set_topic_hidden(user_id, data):
    """선택한 한 항목에만 적용한다. 다른 탭의 설정을 덮어쓰지 않는다."""
    from sqlalchemy.dialects.sqlite import insert

    if not isinstance(data, dict) or set(data) != {'topic', 'hidden'}:
        raise ValueError('주제와 숨김 여부를 확인해 주세요.')
    topic, hidden = data['topic'], data['hidden']
    if (not isinstance(hidden, bool) or not isinstance(topic, str)
            or not re.fullmatch(r'[가-힣A-Z]+(?: [가-힣A-Z]+)*', topic) or len(topic) > 40):
        raise ValueError('표에 나온 주제를 선택해 주세요.')
    if hidden:
        db.session.execute(insert(HiddenTrendTopic).values(
            user_id=user_id, topic=topic).on_conflict_do_nothing())
    else:
        HiddenTrendTopic.query.filter_by(user_id=user_id, topic=topic).delete()
    db.session.commit()
    return dict(topic=topic, hidden=hidden)


def visibility_settings(user_id, show_all):
    row = db.session.get(TrendPreference, user_id)
    # 사용자 미설정 시 공용 기본값을 가져오는 추천용 함수를 사용하지 않는다.
    personal = UserPreference.query.filter_by(user_id=user_id).first()
    suggestions = personal.get_exclude_keywords() if personal else []
    words = list(suggestions) if isinstance(suggestions, list) else []
    for raw, in db.session.query(Filter.exclude_keywords).filter_by(user_id=user_id).order_by(Filter.id):
        try:
            excluded = json.loads(raw or '[]')
        except (TypeError, ValueError):
            continue
        if isinstance(excluded, list):
            words.extend(excluded)
    topics = db.session.query(HiddenTrendTopic.topic).filter_by(user_id=user_id).order_by(HiddenTrendTopic.topic)
    return dict(fields=row.fields if row else [], keywords=row.keywords if row else [],
                hidden_topics=[name for name, in topics],
                suggested=_keywords(words, strict=False), available_fields=FIELD_NAMES,
                show_all=show_all, hidden_count=0, previous_hidden_count=0)


def visibility_rule(options):
    fields = set(options['fields'])
    words = [_key(w) for w in options['keywords']]
    # '청소'와 '청소년'은 서로 다른 사업이다. 한 제목에 두 단어가 함께 올 수도 있다.
    pattern = re.compile('|'.join('청소(?!년)' if w == '청소' else re.escape(w) for w in words)) if words else None

    def hidden(field, title):
        if field in fields:
            return True
        return bool(pattern and pattern.search(_key(preserve_word_boundaries(title))))

    return hidden
