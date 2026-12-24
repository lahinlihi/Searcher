from flask import Blueprint, request, jsonify, g, current_app
from database import db, Tender, TenderAnalysis
from decorators import login_required
from settings_manager import settings_manager
from datetime import datetime, timedelta
import json
import threading

bp = Blueprint('analysis', __name__)

# 분석 진행 중인 tender_id 추적 (중복 실행 방지)
_analysis_in_progress = set()
_analysis_lock = threading.Lock()


def _analysis_payload(row, *, cached):
    """같은 DB 행도 새 작업의 완료 응답과 이전 결과 조회를 구별한다."""
    from document_analyzer import attachment_priority, clean_analysis_sections

    data = row.to_dict()
    data['gemini_sections'] = clean_analysis_sections(data['gemini_sections'])
    data['cached'] = cached
    # 분석 시각은 UTC로 저장한다. 표시일은 한국 날짜로 통일한다.
    data['analysis_date'] = (row.updated_at + timedelta(hours=9)).date().isoformat() if row.updated_at else None

    # 기존 files_found에는 읽은 파일(★) 뒤에 발견만 한 파일도 들어 있다.
    names = data['files_found'] or []
    read = [name[2:] for name in names if isinstance(name, str) and name.startswith('★ ')]
    data['files_read'] = read
    priorities = [attachment_priority(name) for name in read]
    found = any(isinstance(name, str) and attachment_priority(name) <= 1 for name in names)
    reason = '읽지 못해' if found else '찾지 못해'
    data['analysis_notice'] = ''
    if any(priority <= 1 for priority in priorities):
        data['analysis_title'] = '제안요청서(RFP) AI 분석'
    elif 2 in priorities:
        data['analysis_title'] = '공고서 AI 분석' if found else '공고서 AI 분석 (제안요청서 없음)'
        source = '공고문만' if all(p == 2 for p in priorities) else '공고문과 기타 첨부만'
        data['analysis_notice'] = f'제안요청서를 {reason} {source} 읽었습니다'
    else:
        data['analysis_title'] = '첨부파일 AI 분석'
        data['analysis_notice'] = (f'제안요청서를 {reason} 기타 첨부만 읽었습니다' if read
                                   else '읽은 파일 기록이 없어 제안요청서 포함 여부를 확인할 수 없습니다')
    return data


@bp.app_template_global()
def saved_analysis(row):
    """상세 페이지를 열 때는 완료된 결과만 보여 주며 분석을 실행하지 않는다."""
    if not row or row.error:
        return None
    try:
        data = _analysis_payload(row, cached=True)
    except (TypeError, ValueError):
        return None  # 손상된 과거 JSON 때문에 공고 상세 전체가 열리지 않는 상황을 피한다.
    sections = data['gemini_sections']
    if not isinstance(sections, dict) or sections.get('error'):
        return None
    if not any(sections.get(key) for key in ('summary', 'kpi', 'proposal_requirements', 'special_notes')):
        return None
    return data


def _run_analysis_background(tender_id, tender_url, tender_title, source_site, api_key, model_priority='quality', groq_api_key=None, _app=None):
    """백그라운드 스레드에서 분석 실행 후 DB 저장"""
    import traceback as _tb
    import time as _time

    def _dbg(msg):
        """디버그 로그를 파일에 기록 (서버 콘솔 대신)"""
        try:
            ts = _time.strftime('%H:%M:%S')
            with open('analysis_debug.log', 'a', encoding='utf-8') as f:
                f.write(f'[{ts}] tender={tender_id} {msg}\n')
        except Exception:
            pass

    _dbg(f'시작 url={tender_url[:80] if tender_url else "-"} priority={model_priority}')

    # 백그라운드 스레드에서 app_context 진입 실패 시에도 반드시 cleanup 실행
    try:
        # Flask 공식 패턴: 백그라운드 스레드에는 app 객체를 직접 전달해서 context 생성
        with _app.app_context():
            try:
                from document_analyzer import analyze_tender as _analyze

                # RPM 대기 시작 시 DB에 상태 메시지를 써서 폴링 UI에 피드백
                def _on_rpm_wait(model_name, wait_sec):
                    try:
                        status_msg = (
                            f'[RPM] 분당 요청 한도 도달 ({model_name}) — '
                            f'{wait_sec}초 후 자동 재시도 중...'
                        )
                        _dbg(f'RPM 대기: {status_msg}')
                        with _app.app_context():
                            existing = TenderAnalysis.query.filter_by(
                                tender_id=tender_id).first()
                            rpm_payload = dict(
                                error=status_msg,
                                updated_at=datetime.utcnow(),
                            )
                            if existing:
                                for k, v in rpm_payload.items():
                                    setattr(existing, k, v)
                            else:
                                db.session.add(TenderAnalysis(
                                    tender_id=tender_id, **rpm_payload))
                            db.session.commit()
                    except Exception as _e:
                        _dbg(f'RPM 상태 저장 실패: {_e}')

                _dbg('analyze_tender 호출 시작')
                result = _analyze(
                    tender_url=tender_url,
                    tender_title=tender_title,
                    api_key=api_key,
                    groq_api_key=groq_api_key,
                    source_site=source_site,
                    model_priority=model_priority,
                    on_rpm_wait=_on_rpm_wait,
                )
                _dbg(f'analyze_tender 완료: error={result.get("error")} text_len={result.get("text_length")} files={result.get("files_found")}')
                secs = result.get('gemini_sections')
                if isinstance(secs, dict):
                    _dbg(f'gemini_sections: model={secs.get("_model")} gs_error={secs.get("error")}')
                    # gemini_sections에만 오류가 있고 상위 error가 없으면 전파
                    # (RPM 오류 등은 gemini_sections.error에만 담기므로 프론트엔드가
                    #  data.error로 감지해 _showError → 카운트다운을 시작하게 함)
                    if secs.get('error') and not result.get('error'):
                        result['error'] = secs['error']
                model = secs.get('_model') if isinstance(secs, dict) else None
                payload = dict(
                    files_found=json.dumps(result.get('files_found', []), ensure_ascii=False),
                    text_length=result.get('text_length', 0),
                    rule_extract=json.dumps(result.get('rule_extract', {}), ensure_ascii=False),
                    gemini_sections=json.dumps(secs, ensure_ascii=False),
                    model_used=model,
                    error=result.get('error'),
                    updated_at=datetime.utcnow(),
                )
                existing = TenderAnalysis.query.filter_by(tender_id=tender_id).first()
                if existing:
                    for k, v in payload.items():
                        setattr(existing, k, v)
                else:
                    db.session.add(TenderAnalysis(tender_id=tender_id, **payload))
                db.session.commit()
                _dbg('DB 저장 완료')
            except Exception as e:
                _dbg(f'예외 발생: {type(e).__name__}: {e}\n{_tb.format_exc()}')
    except Exception as e:
        _dbg(f'app_context 오류: {type(e).__name__}: {e}\n{_tb.format_exc()}')
    finally:
        with _analysis_lock:
            _analysis_in_progress.discard(tender_id)
        _dbg('종료 (finally)')


@bp.route('/api/tender/<int:tender_id>/analyze')
@login_required
def api_analyze_tender(tender_id):
    """
    공고 첨부파일(RFP) AI 분석.
    - 캐시 있음 → 즉시 반환
    - 캐시 없음 → 백그라운드 분석 시작 후 {"status":"processing"} 즉시 반환
    - 클라이언트는 2초마다 폴링해서 완료 확인
    """
    try:
        tender = Tender.query.get_or_404(tender_id)
        force = request.args.get('force', '0') == '1'

        # ── 분석 진행 중 여부를 캐시보다 먼저 확인 ───────────────────────
        # force=0 폴링 중에도 백그라운드 작업이 살아있으면 processing 반환해야 함
        with _analysis_lock:
            already_running = tender_id in _analysis_in_progress
            if not already_running and not force:
                pass  # 아래 캐시 체크로 이동
            elif already_running:
                return jsonify({'status': 'processing', 'message': '분석이 진행 중입니다. 잠시 후 다시 확인합니다.'})
            # force=True이면 아래에서 새 작업 등록

        # ── 캐시 조회 (분석 중이 아닐 때만) ───────────────────────────────
        if not force:
            cached = TenderAnalysis.query.filter_by(tender_id=tender_id).first()
            polling = request.args.get('poll') == '1'
            if cached:
                return jsonify(_analysis_payload(cached, cached=not polling))
            if polling:
                return jsonify({'error': '분석 결과가 저장되지 않았습니다. 다시 분석해 주세요.'})

        # ── 새 분석 작업 등록 ─────────────────────────────────────────────
        with _analysis_lock:
            already_running = tender_id in _analysis_in_progress
            if not already_running:
                _analysis_in_progress.add(tender_id)

        if already_running:
            return jsonify({'status': 'processing', 'message': '분석이 진행 중입니다. 잠시 후 다시 확인합니다.'})

        # ── API 키 및 모델 우선순위 로드 ─────────────────────────────────
        api_key      = settings_manager.get('gemini_api_key', '').strip() or None
        groq_api_key = settings_manager.get('groq_api_key',  '').strip() or None
        model_priority = settings_manager.get('gemini_model_priority', 'quality')

        # ── 백그라운드 스레드에서 분석 시작 ──────────────────────────────
        # Flask 공식 패턴: current_app 프록시 대신 실제 app 객체를 전달
        _app = current_app._get_current_object()
        t = threading.Thread(
            target=_run_analysis_background,
            args=(tender_id, tender.url, tender.title, tender.source_site or '', api_key, model_priority),
            kwargs={'groq_api_key': groq_api_key, '_app': _app},
            daemon=True,
        )
        t.start()

        return jsonify({'status': 'processing', 'message': '분석을 시작했습니다. 자동으로 결과를 불러옵니다…'})

    except Exception as e:
        with _analysis_lock:
            _analysis_in_progress.discard(tender_id)
        return jsonify({'error': str(e)}), 500
