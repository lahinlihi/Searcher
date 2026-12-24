from flask import Blueprint, request, jsonify, g, current_app
from access import company_users
from database import db, UserPreference, UserPreferenceHistory
from decorators import legacy_staff_required, login_required, admin_required, moderator_required, site_write_required
from settings_manager import settings_manager
from email_notifier import email_notifier, EmailNotifier
import json

bp = Blueprint('settings_bp', __name__)


def _goods_change(rules):
    from goods_rules import DEFAULT_RULES, compact, rules_for_words
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError('변경할 목록을 확인하세요.')
    action = data.get('action')
    key = data.get('list')
    if action == 'reset':
        if key is None:
            return DEFAULT_RULES
        if key not in ('words', 'exceptions'):
            raise ValueError('목록을 확인하세요.')
        return rules_for_words(**{**rules.as_dict(), key: DEFAULT_RULES.as_dict()[key]})
    word = data.get('word')
    if (key not in ('words', 'exceptions') or action not in ('add', 'remove')
            or not isinstance(word, str) or not 1 <= len(word.strip()) <= 60):
        raise ValueError('목록과 낱말(1~60자)을 확인하세요.')
    word = ' '.join(word.split())
    values = list(rules.as_dict()[key])
    existing = next((v for v in values if compact(v) == compact(word)), None)
    if action == 'add':
        if existing:
            raise ValueError('이미 등록된 낱말입니다.')
        # 지웠던 기본어를 다시 추가할 때도 같은 문맥 규칙을 복원한다.
        word = next((v for v in DEFAULT_RULES.as_dict()[key] if compact(v) == compact(word)), word)
        values.append(word)
    elif existing:
        values.remove(existing)
    else:
        raise ValueError('이미 지운 낱말입니다.')
    return rules_for_words(**{**rules.as_dict(), key: tuple(values)})


@bp.get('/api/settings/goods')
@moderator_required
def goods_settings():
    from goods_rules import load_rules
    return jsonify(load_rules(g.user.id).as_dict())


@bp.post('/api/settings/goods/preview')
@moderator_required
def preview_goods():
    from datetime import datetime, timedelta
    from goods_rules import load_rules, population_sql
    current = load_rules(g.user.id)
    try:
        changed = _goods_change(current)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    now = datetime.now()
    rows = db.session.connection().exec_driver_sql(population_sql(), (str(now), str(now - timedelta(days=30))))
    hidden = restored = 0
    examples = []
    for _, title, agency, demand, _ in rows:
        before = bool(current.reason(title, agency, demand))
        after = bool(changed.reason(title, agency, demand))
        if before != after:
            hidden += int(after)
            restored += int(before)
            if len(examples) < 10:
                examples.append(title)
    return jsonify(count=hidden + restored, hidden=hidden, restored=restored, examples=examples)


@bp.post('/api/settings/goods')
@moderator_required
def save_goods():
    from access import sharing_scope, can_write, resolve_scope
    from database import GoodsRuleSetting
    from goods_rules import load_rules, rule_delta, scope_key
    scope = sharing_scope(g.user.id)
    if not scope.legacy and not can_write(resolve_scope(g.user)):
        return jsonify(error='이 회사의 설정을 변경할 수 없습니다.'), 403
    try:
        changed = _goods_change(load_rules(g.user.id))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    db.session.merge(GoodsRuleSetting(scope_key=scope_key(scope), delta=rule_delta(changed)))
    db.session.commit()
    return jsonify(load_rules(g.user.id).as_dict())


@bp.route('/api/supported-crawlers', methods=['GET'])
@admin_required
@legacy_staff_required
def api_supported_crawlers():
    """구현된 크롤러 타입 목록 반환 (프론트엔드 동적 배지 표시용)"""
    from scheduler import SUPPORTED_CRAWLER_TYPES, LEGACY_CRAWLERS
    return jsonify({
        'supported_types': list(SUPPORTED_CRAWLER_TYPES),
        'legacy_sites': list(LEGACY_CRAWLERS),
    })


@bp.route('/api/settings', methods=['GET', 'POST'])
@admin_required
@legacy_staff_required
@site_write_required
def api_settings():
    """설정 조회/저장"""
    if request.method == 'GET':
        try:
            from scheduler import collection_sites
            config = settings_manager.settings
            crawl = config.get('crawl', {})
            # 화면에서 쓰는 값만 보낸다. 수집처별 service_key 등은 서버에 남긴다.
            sites = {}
            for name, site in collection_sites(crawl).items():
                sites[name] = {k: site[k] for k in ('name', 'enabled', 'crawler_type', 'crawl_type') if k in site}
                if site.get('url'):
                    sites[name]['url'] = site['url'].partition('?')[0]
            notification = config.get('notification', {})
            return jsonify({
                'crawl': {'auto_enabled': crawl.get('auto_enabled'), 'times': crawl.get('times'),
                          'sites_config': sites},
                'notification': {k: notification.get(k) for k in ('email_enabled', 'email_address', 'deadline_alert')},
            })
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    elif request.method == 'POST':
        try:
            posted = request.json
            if not isinstance(posted, dict):
                return jsonify({'error': '설정 형식이 올바르지 않습니다.'}), 400
            # 화면은 crawl·notification 만 보낸다.
            # 받은 것으로 통째로 바꾸면 화면에 없는 항목(newsletter 발송 계정,
            # hr_news 검색어, 모델 우선순위, API 키)이 저장 한 번에 사라진다.
            # → 받은 최상위 키만 교체하고 나머지는 그대로 둔다.
            #   (깊은 병합은 쓰지 않는다. 화면에서 지운 크롤링 사이트가 되살아난다)
            def _apply(current):
                new_settings = {**current, **posted}
                if isinstance(posted.get('crawl'), dict):
                    from scheduler import collection_sites
                    old_crawl = current.get('crawl') or {}
                    existing = collection_sites(old_crawl)
                    crawl = {**old_crawl, **posted['crawl']}
                    # 남겨 둔 사이트만 서버 설정과 합친다. 기존 사이트는 체크 여부만 바꾼다.
                    for field in ('sites', 'sites_config'):
                        if field in posted['crawl']:
                            crawl[field] = {
                                name: {**existing[name], 'enabled': site.get('enabled', True)}
                                if name in existing else site
                                for name, site in posted['crawl'][field].items()
                            }
                    new_settings['crawl'] = crawl
                # notification 은 화면이 4개 키만 보내므로 기존 키(발신 계정)를 보존
                if isinstance(posted.get('notification'), dict):
                    new_settings['notification'] = {
                        **(current.get('notification') or {}),
                        **posted['notification']}
                return new_settings

            try:
                settings_manager.modify(_apply)
                success = True
            except Exception as e:
                print(f"[설정] 설정 파일 저장 실패: {e}")
                success = False

            if success:
                # 크롤링 시간(crawl.times)이 바뀌었으면 서버 재시작 없이 즉시 스케줄 반영
                scheduler = getattr(current_app, 'crawler_scheduler', None)
                if scheduler:
                    try:
                        scheduler.reload_schedule()
                    except Exception as e:
                        print(f"[설정] 스케줄 재적용 실패 (무시): {e}")
                return jsonify({'message': '설정이 저장되었습니다.'})
            else:
                return jsonify({'error': '설정 저장 실패'}), 500
        except Exception as e:
            return jsonify({'error': str(e)}), 500


@bp.route('/api/settings/validate', methods=['POST'])
@admin_required
@legacy_staff_required
@site_write_required
def api_validate_settings():
    """설정 유효성 검사"""
    try:
        temp_settings = request.json
        # 임시로 설정 업데이트
        original_settings = settings_manager.settings
        settings_manager.settings = temp_settings

        is_valid, errors = settings_manager.validate_settings()

        # 원래 설정 복원
        settings_manager.settings = original_settings

        return jsonify({
            'valid': is_valid,
            'errors': errors
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/settings/gemini-key', methods=['GET', 'POST'])
@admin_required
@legacy_staff_required
def api_gemini_key():
    """Gemini API 키 조회/저장"""
    if request.method == 'GET':
        try:
            key = settings_manager.get('gemini_api_key', '')
            return jsonify({'has_key': bool(key)})
        except Exception as e:
            return jsonify({'error': str(e)}), 500
    else:
        try:
            data = request.json or {}
            new_key = data.get('api_key', '').strip()
            settings_manager.set('gemini_api_key', new_key)
            return jsonify({'message': 'Gemini API 키가 저장되었습니다.'})
        except Exception as e:
            return jsonify({'error': str(e)}), 500


@bp.route('/api/settings/groq-key', methods=['GET', 'POST'])
@admin_required
@legacy_staff_required
def api_groq_key():
    """Groq API 키 조회/저장"""
    if request.method == 'GET':
        try:
            key = settings_manager.get('groq_api_key', '')
            return jsonify({'has_key': bool(key)})
        except Exception as e:
            return jsonify({'error': str(e)}), 500
    else:
        try:
            data = request.json or {}
            new_key = data.get('api_key', '').strip()
            settings_manager.set('groq_api_key', new_key)
            return jsonify({'message': 'Groq API 키가 저장되었습니다.'})
        except Exception as e:
            return jsonify({'error': str(e)}), 500


@bp.route('/api/settings/gemini-model-priority', methods=['GET', 'POST'])
@admin_required
@legacy_staff_required
def api_gemini_model_priority():
    """Gemini 분석 모델 우선순위 조회/저장"""
    if request.method == 'GET':
        priority = settings_manager.get('gemini_model_priority', 'quality')
        return jsonify({'priority': priority})
    else:
        try:
            data = request.json or {}
            priority = data.get('priority', 'quality')
            if priority not in ('speed', 'balanced', 'quality'):
                return jsonify({'error': '유효하지 않은 값 (speed/balanced/quality)'}), 400
            settings_manager.set('gemini_model_priority', priority)
            return jsonify({'message': '저장되었습니다.', 'priority': priority})
        except Exception as e:
            return jsonify({'error': str(e)}), 500


@bp.route('/api/settings/ai-engine', methods=['GET', 'POST'])
@admin_required
@legacy_staff_required
def api_ai_engine():
    """AI 엔진 조회/저장 — gemini(기본) | local(사내 Local LLM). 판독은 llm_local.engine()."""
    import llm_local
    if request.method == 'GET':
        try:
            llm_local.base_url()
            configured = True
        except llm_local.LocalLLMError:
            configured = False
        return jsonify({'engine': llm_local.engine(), 'local_configured': configured,
                        'local_model': llm_local.model_name()})
    data = request.json or {}
    engine = data.get('engine', 'gemini')
    if engine not in llm_local.ENGINES:
        return jsonify({'error': '유효하지 않은 값 (gemini/local)'}), 400
    if engine == 'local':
        try:
            llm_local.base_url()
        except llm_local.LocalLLMError as e:
            return jsonify({'error': str(e)}), 400
    settings_manager.set('ai_engine', engine)
    return jsonify({'message': '저장되었습니다.', 'engine': engine})


@bp.route('/api/email-settings', methods=['GET', 'POST'])
@admin_required
@legacy_staff_required
def api_email_settings():
    """이메일 알림 설정 조회/저장"""
    if request.method == 'GET':
        try:
            return jsonify({'settings': settings_manager.get('email_notification', {})})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    elif request.method == 'POST':
        try:
            data = request.json

            email_cfg = {
                'enabled': data.get('enabled', False),
                'email_service': data.get('email_service', 'gmail'),
                'sender_email': data.get('sender_email', ''),
                'sender_password': data.get('sender_password', ''),
                'recipient_email': data.get('recipient_email', ''),
                'new_tender_alert': data.get('new_tender_alert', False),
                'deadline_alert': data.get('deadline_alert', False),
                'keyword_alert': data.get('keyword_alert', False)
            }

            settings_manager.set('email_notification', email_cfg)

            # EmailNotifier 설정 업데이트
            if email_cfg['enabled']:
                email_notifier.configure(
                    email_cfg['sender_email'],
                    email_cfg['sender_password'],
                    email_cfg['recipient_email'],
                    email_cfg['email_service']
                )
            else:
                email_notifier.enabled = False

            return jsonify({'message': '이메일 설정이 저장되었습니다.'})
        except Exception as e:
            return jsonify({'error': str(e)}), 500


@bp.route('/api/test-email', methods=['POST'])
@admin_required
@legacy_staff_required
def api_test_email():
    """테스트 이메일 발송"""
    try:
        data = request.json
        email_service = data.get('email_service', 'gmail')
        sender_email = data.get('sender_email')
        sender_password = data.get('sender_password')
        recipient_email = data.get('recipient_email')

        if not all([sender_email, sender_password, recipient_email]):
            return jsonify({'error': '모든 이메일 정보를 입력해야 합니다.'}), 400

        # 임시 EmailNotifier 생성
        test_notifier = EmailNotifier()
        test_notifier.configure(
            sender_email,
            sender_password,
            recipient_email,
            email_service)

        # 테스트 이메일 발송
        success = test_notifier.send_test_email()

        if success:
            return jsonify({'message': '테스트 이메일이 발송되었습니다.'})
        else:
            return jsonify({'error': '이메일 발송에 실패했습니다.'}), 500

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/interest-keywords', methods=['GET', 'POST'])
@login_required
def api_interest_keywords():
    """관심 키워드 조회/저장 (사용자별 개인화)"""
    from scoring import load_interest_keywords, load_exclude_keywords, load_budget_range
    if request.method == 'GET':
        try:
            pref = UserPreference.query.filter_by(user_id=g.user.id).first()
            if pref:
                keywords = pref.get_interest_keywords()
                exclude_keywords = pref.get_exclude_keywords()
                budget_range = pref.get_budget_range()
                type_weights = pref.get_type_weights()
                core_keywords = pref.get_core_keywords()
            else:
                # settings.json 폴백 (UserPreference 레코드 없을 때, 레거시 마이그레이션)
                keywords = load_interest_keywords(g.user.id)
                exclude_keywords = load_exclude_keywords(g.user.id)
                budget_range = load_budget_range(g.user.id)
                type_weights = {}
                core_keywords = []
            return jsonify({
                'keywords': keywords,
                'exclude_keywords': exclude_keywords,
                'budget_range': budget_range,
                'type_weights': type_weights,
                'core_keywords': core_keywords,
            })
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    elif request.method == 'POST':
        try:
            from datetime import datetime
            data = request.json
            keywords = data.get('keywords', None)   # None = 필드 미포함 → 기존 값 유지
            exclude_kws = data.get('exclude_keywords', None)
            budget_range = data.get('budget_range', None)
            type_weights = data.get('type_weights', None)

            # 추천에서 한 단어만 추가할 때는 저장 시점의 개인 설정을 기준으로 합친다.
            adding = 'add_exclude_keyword' in data
            if adding:
                word = data['add_exclude_keyword']
                if not isinstance(word, str) or not word.strip() or len(data) != 1:
                    return jsonify(error='제외할 낱말 하나를 입력하세요.'), 400
                word = word.strip()

            pref = UserPreference.query.filter_by(user_id=g.user.id).first()
            if not pref:
                pref = UserPreference(user_id=g.user.id, interest_keywords='[]', exclude_keywords='[]')
                if keywords is None or exclude_kws is None or budget_range is None:
                    # 최초 부분 저장에서도 요청에 빠진 기존 키워드와 상속 예산을 보존한다.
                    from scoring import load_user_prefs
                    inherited = load_user_prefs(g.user.id)
                    pref.interest_keywords = json.dumps(inherited['interest_keywords'], ensure_ascii=False)
                    pref.exclude_keywords = json.dumps(inherited['exclude_keywords'], ensure_ascii=False)
                    pref.budget_min = inherited['budget_range'].get('min')
                    pref.budget_max = inherited['budget_range'].get('max')
                db.session.add(pref)
                db.session.flush()
            if adding:
                exclude_kws = pref.get_exclude_keywords()
                if not any(k.casefold() == word.casefold() for k in exclude_kws):
                    exclude_kws.append(word)

            # ── 변경 전 상태를 히스토리에 스냅샷 ──────────────────────
            # interest_keywords 또는 exclude_keywords 또는 core_keywords가 실제로 바뀔 때만 기록
            _new_kws = json.dumps(keywords, ensure_ascii=False) if keywords is not None else pref.interest_keywords
            _new_ex  = json.dumps(exclude_kws, ensure_ascii=False) if exclude_kws is not None else pref.exclude_keywords
            core_kws_raw = data.get('core_keywords', None)
            _new_core = json.dumps(core_kws_raw, ensure_ascii=False) if core_kws_raw is not None else pref.core_keywords
            _changed = (_new_kws != pref.interest_keywords or
                        _new_ex  != pref.exclude_keywords  or
                        _new_core != (pref.core_keywords or '[]'))
            if _changed:
                snap = UserPreferenceHistory(
                    user_id=g.user.id,
                    interest_keywords=pref.interest_keywords or '[]',
                    exclude_keywords=pref.exclude_keywords or '[]',
                    core_keywords=pref.core_keywords or '[]',
                    budget_min=pref.budget_min,
                    budget_max=pref.budget_max,
                    type_weights=pref.type_weights or '{}',
                    saved_at=datetime.utcnow(),
                )
                db.session.add(snap)
                db.session.flush()
                # 최대 10건 유지: 오래된 것부터 삭제
                old_snaps = (UserPreferenceHistory.query
                             .filter_by(user_id=g.user.id)
                             .order_by(UserPreferenceHistory.saved_at.desc())
                             .offset(10).all())
                for s in old_snaps:
                    db.session.delete(s)

            if keywords is not None:
                pref.interest_keywords = json.dumps(keywords, ensure_ascii=False)
            if exclude_kws is not None:
                pref.exclude_keywords = json.dumps(exclude_kws, ensure_ascii=False)
            if budget_range is not None:
                br = budget_range or {}
                pref.budget_min = br.get('min')
                pref.budget_max = br.get('max')
            if type_weights is not None:
                pref.type_weights = json.dumps(type_weights, ensure_ascii=False)

            if core_kws_raw is not None:
                valid_interest = set(pref.get_interest_keywords())
                filtered_core = [k for k in core_kws_raw if k in valid_interest]
                pref.core_keywords = json.dumps(filtered_core, ensure_ascii=False)

            db.session.commit()

            return jsonify({
                'message': '키워드 필터가 저장되었습니다.',
                'keywords': pref.get_interest_keywords(),
                'exclude_keywords': pref.get_exclude_keywords(),
                'budget_range': pref.get_budget_range(),
                'type_weights': pref.get_type_weights(),
                'core_keywords': pref.get_core_keywords(),
            })
        except Exception as e:
            db.session.rollback()
            print(f"[오류] 키워드 필터 저장 실패: {str(e)}")
            return jsonify({'error': str(e)}), 500


@bp.route('/api/admin/users/<int:target_user_id>/keyword-history', methods=['GET'])
@admin_required
def api_keyword_history(target_user_id):
    """관리자: 특정 사용자의 키워드 변경 이력 조회"""
    company_users(g.user.id).filter_by(id=target_user_id).first_or_404()
    try:
        snaps = (UserPreferenceHistory.query
                 .filter_by(user_id=target_user_id)
                 .order_by(UserPreferenceHistory.saved_at.desc())
                 .limit(10).all())
        return jsonify({'history': [s.to_dict() for s in snaps]})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/admin/users/<int:target_user_id>/keyword-restore/<int:history_id>', methods=['POST'])
@admin_required
def api_keyword_restore(target_user_id, history_id):
    """관리자: 특정 히스토리 스냅샷으로 키워드 복원"""
    company_users(g.user.id).filter_by(id=target_user_id).first_or_404()
    try:
        from datetime import datetime
        snap = UserPreferenceHistory.query.filter_by(
            id=history_id, user_id=target_user_id).first()
        if not snap:
            return jsonify({'error': '해당 히스토리가 없습니다.'}), 404

        pref = UserPreference.query.filter_by(user_id=target_user_id).first()
        if not pref:
            pref = UserPreference(user_id=target_user_id)
            db.session.add(pref)

        # 복원 전 현재 상태를 히스토리에 저장
        current_snap = UserPreferenceHistory(
            user_id=target_user_id,
            interest_keywords=pref.interest_keywords or '[]',
            exclude_keywords=pref.exclude_keywords or '[]',
            core_keywords=pref.core_keywords or '[]',
            budget_min=pref.budget_min,
            budget_max=pref.budget_max,
            type_weights=pref.type_weights or '{}',
            saved_at=datetime.utcnow(),
        )
        db.session.add(current_snap)

        pref.interest_keywords = snap.interest_keywords
        pref.exclude_keywords = snap.exclude_keywords
        pref.core_keywords = snap.core_keywords
        pref.budget_min = snap.budget_min
        pref.budget_max = snap.budget_max
        pref.type_weights = snap.type_weights
        db.session.commit()
        return jsonify({
            'message': f'히스토리 #{history_id} (저장시각: {snap.saved_at})로 복원 완료',
            'keywords': pref.get_interest_keywords(),
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/admin/users/<int:target_user_id>/keyword-copy-from/<int:source_user_id>', methods=['POST'])
@admin_required
def api_keyword_copy(target_user_id, source_user_id):
    """관리자: 특정 사용자의 키워드를 다른 사용자에게 복사"""
    members = company_users(g.user.id)
    members.filter_by(id=source_user_id).first_or_404()
    members.filter_by(id=target_user_id).first_or_404()
    try:
        from datetime import datetime
        src = UserPreference.query.filter_by(user_id=source_user_id).first()
        if not src:
            return jsonify({'error': '원본 사용자의 설정이 없습니다.'}), 404

        dst = UserPreference.query.filter_by(user_id=target_user_id).first()
        if not dst:
            dst = UserPreference(user_id=target_user_id)
            db.session.add(dst)
            db.session.flush()

        # 복사 전 현재 상태 히스토리 저장
        snap = UserPreferenceHistory(
            user_id=target_user_id,
            interest_keywords=dst.interest_keywords or '[]',
            exclude_keywords=dst.exclude_keywords or '[]',
            core_keywords=dst.core_keywords or '[]',
            budget_min=dst.budget_min,
            budget_max=dst.budget_max,
            type_weights=dst.type_weights or '{}',
            saved_at=datetime.utcnow(),
        )
        db.session.add(snap)

        dst.interest_keywords = src.interest_keywords
        dst.core_keywords = src.core_keywords
        db.session.commit()
        return jsonify({
            'message': f'user_id={source_user_id} → user_id={target_user_id} 키워드 복사 완료',
            'keywords': dst.get_interest_keywords(),
            'core_keywords': dst.get_core_keywords(),
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500
