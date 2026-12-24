from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import validates
from datetime import datetime
import json

from company_schema import COMPANY_CHECKS, PAYMENT_CHECKS, PLAN_CATALOG, ensure_user_columns

db = SQLAlchemy()


class Tender(db.Model):
    """공고 테이블"""
    __tablename__ = 'tenders'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(500), nullable=False)
    agency = db.Column(db.String(200), nullable=False)
    demand_agency = db.Column(db.String(200), nullable=True)  # 실수요기관 (조달청 위탁 등)
    tender_number = db.Column(db.String(100), unique=True, nullable=False)

    # 날짜
    announced_date = db.Column(db.DateTime)
    deadline_date = db.Column(db.DateTime)
    opening_date = db.Column(db.DateTime)

    # 금액 및 방식
    estimated_price = db.Column(db.BigInteger)  # 추정가격 (원)
    bid_method = db.Column(db.String(100))  # 입찰방식

    # 상태
    status = db.Column(db.String(50), default='일반')  # 일반/사전규격
    is_sme_only = db.Column(db.Boolean, default=False)  # 중소기업 전용

    # 출처
    source_site = db.Column(db.String(50), nullable=False)
    url = db.Column(db.String(500))

    # 메타데이터
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_duplicate = db.Column(db.Boolean, default=False)

    # 추가 API 데이터 (G2B 등 — JSON 직렬화)
    extra_data = db.Column(db.Text, nullable=True)

    # 사업번호 — G2B에서 사전규격·입찰공고 연계에 사용 (tender_number 공통 접미 숫자)
    business_number = db.Column(db.String(50), nullable=True, index=True)

    # 관계
    bookmarks = db.relationship(
        'Bookmark',
        backref='tender',
        lazy=True,
        cascade='all, delete-orphan')

    @property
    def deadline_date_only(self):
        from deduplication import date_only_deadline
        return date_only_deadline(self)

    @property
    def application_status(self):
        if not self.extra_data or not ((self.tender_number or '').startswith('FEED:')
                                       or self.source_site == '판판대로(중소벤처기업부)'):
            return ''
        try:
            data = json.loads(self.extra_data)
        except (TypeError, ValueError):
            return ''
        return str(data.get('application_status') or '') if isinstance(data, dict) else ''

    @property
    def application_closed(self):
        return self.application_status in ('접수마감', '종료', '마감', '공모종료', '신청마감')

    @property
    def source_list_only(self):
        return self.url in (
            'https://www.kosmes.or.kr/nsh/SH/NTS/SHNTS005M0.do',
            'https://www.gb.go.kr/Main/page.do?mnu_uid=6789&BD_CODE=gosi_notice',
            'https://www.smart-factory.kr/usr/bg/ba/ma/bsnsPblanc',
            'https://dgtp.or.kr/bbs/BoardControll.do?bbsId=BBSMSTR_000000000003',
        )

    @property
    def opening_label(self):
        # 일부 기관의 opening_date에는 개찰과 무관한 시작일이 저장된다.
        if self.source_site in ('중소벤처 24', '판판대로(중소벤처기업부)'):
            return '접수 시작'
        if self.source_site == '소상공인24':
            return '사업 시작'
        if self.source_site == '중소벤처기업진흥공단':
            return '입찰 게시'
        return '공개 시작' if self.status == '사전규격' else '개찰'

    @property
    def opening_date_only(self):
        return (self.source_site in ('서울특별시 입찰공고', '소상공인24', '중소벤처 24')
                and self.opening_date is not None and self.opening_date.time() == datetime.min.time())

    def _proposal_date(self, proof):
        """공고문 근거가 명시한 제안서 제출·접수 기한만 인정한다. 평가 신청은 별개다."""
        evidence = ''.join(str(proof.get('deadline_evidence') or '').split())
        if self.status != '사전규격' and any(word in evidence for word in ('제안서제출', '제안서접수', '제안서마감')):
            try:
                return datetime.fromisoformat(proof.get('deadline'))
            except (ValueError, TypeError):
                return None
        return None

    def _alternate_date(self, proposal, proof):
        """정렬·D-day·카운트다운에 쓰지 않는 표시용 일정."""
        if self.deadline_date or self.status == '사전규격':
            return None
        if proposal:
            day_only = proof.get('date_only') or len(proof['deadline']) == 10
            return {'label': '제안서 마감', 'date': proposal.date() if day_only else proposal}
        if self.opening_date and self.opening_label == '개찰':
            return {'label': '개찰', 'date': self.opening_date.date() if self.opening_date_only else self.opening_date}
        return None

    @staticmethod
    def _notice_parts(extra):
        if isinstance(extra, str):
            try:
                extra = json.loads(extra)
            except ValueError:
                extra = {}
        if not isinstance(extra, dict):
            extra = {}
        proof = extra.get('notice_verification')
        return extra, proof if isinstance(proof, dict) else {}

    @staticmethod
    def _display_amounts(estimated_price, extra, proof):
        def won(value):
            try:
                return int(str(value).strip().replace(',', ''))
            except ValueError:
                return None

        # 나라장터 원본 필드는 각각 독립적인 값이다. 차액·고정 세율로 부가세를 만들지 않는다.
        rows = {}
        for key, label in (('asignBdgtAmt', '배정예산'), ('presmptPrce', '추정가격')):
            amount = won(extra.get(key))
            if amount and amount > 0:
                rows[label] = amount
        if not rows:
            stored, budget = won(estimated_price), won(proof.get('budget'))
            if stored and stored > 0:
                rows['금액'] = stored
            elif budget and budget > 0:
                rows['공고 예산'] = budget
        label, price = next(iter(rows.items()), ('금액', None))
        vat = won(extra.get('VAT'))
        if vat is not None and vat >= 0:
            rows['부가세'] = vat
        return label, price, rows

    @staticmethod
    def within_budget(estimated_price, extra_data, minimum, maximum):
        """추천 후보를 고를 때도 상세와 같은 금액을 본다. 금액 미정은 포함한다."""
        _, price, _ = Tender._display_amounts(estimated_price, *Tender._notice_parts(extra_data))
        return price is None or ((not minimum or price >= minimum) and (not maximum or price <= maximum))

    def display_facts(self, extra=None):
        """상세·목록에서 함께 쓰는 대표 금액과 보조 일정. 수집값은 그대로 보존한다."""
        extra, proof = self._notice_parts(self.extra_data if extra is None else extra)
        label, price, rows = self._display_amounts(self.estimated_price, extra, proof)
        proposal = self._proposal_date(proof)
        # 원문 검증은 비어 있던 deadline_date에도 같은 기한을 채울 수 있다.
        proposal_only = bool(proposal and proposal == self.deadline_date
                             and not (extra.get('bidClseDt') or extra.get('bidClseDate')))
        return {'headline_price': price, 'headline_label': label, 'price_rows': rows,
                'proposal_only': proposal_only, 'alternate_date': self._alternate_date(proposal, proof)}

    def to_dict(self, interest_keywords=None):
        """딕셔너리로 변환

        Args:
            interest_keywords (list): 관심 키워드 리스트
        """
        from notice_kinds import classify_notice

        facts = self.display_facts()
        alternate = facts['alternate_date']
        days_left = None
        if self.deadline_date:
            delta = self.deadline_date - datetime.now()
            days_left = delta.days

        # 매칭된 키워드 찾기
        matched_keywords = []
        if interest_keywords and self.title:
            from scoring import keyword_matches
            for keyword in interest_keywords:
                if not keyword.isdigit() and keyword_matches(keyword, self.title):
                    matched_keywords.append(keyword)

        return {
            'id': self.id,
            'title': self.title,
            'agency': self.agency,
            'demand_agency': self.demand_agency,
            'tender_number': self.tender_number,
            'announced_date': self.announced_date.isoformat() if self.announced_date else None,
            'deadline_date': (self.deadline_date.date().isoformat() if self.deadline_date_only
                              else self.deadline_date.isoformat() if self.deadline_date else None),
            'opening_date': self.opening_date.isoformat() if self.opening_date else None,
            'estimated_price': self.estimated_price,
            'headline_price': facts['headline_price'],
            'alternate_date': {**alternate, 'date': alternate['date'].isoformat()} if alternate else None,
            'bid_method': self.bid_method,
            'status': self.status,
            'notice_kind': classify_notice(self.title, self.status),
            'application_status': self.application_status,
            'application_closed': self.application_closed,
            'is_sme_only': self.is_sme_only,
            'source_site': self.source_site,
            'url': self.url,
            'source_list_only': self.source_list_only,
            'created_at': self.created_at.isoformat(),
            'days_left': days_left,
            'matched_keywords': matched_keywords}


class GoodsRuleSetting(db.Model):
    """회사 또는 이관 전 공용 목록의 기본값 대비 변경분."""
    __tablename__ = 'goods_rules'

    scope_key = db.Column(db.String(64), primary_key=True)
    delta = db.Column(db.Text, nullable=False)


class Filter(db.Model):
    """필터 프리셋 테이블"""
    __tablename__ = 'filters'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey('users.id'),
        nullable=True)   # NULL = 마이그레이션 전 기존 데이터
    name = db.Column(db.String(100), nullable=False)
    is_default = db.Column(db.Boolean, default=False)

    # 필터 조건 (JSON 저장)
    include_keywords = db.Column(db.Text)  # JSON array
    exclude_keywords = db.Column(db.Text)  # JSON array
    regions = db.Column(db.Text)  # JSON array
    categories = db.Column(db.Text)  # JSON array
    business_types = db.Column(db.Text)  # JSON array
    include_goods = db.Column(db.Boolean, default=False)

    min_price = db.Column(db.BigInteger)
    max_price = db.Column(db.BigInteger)
    days_before_deadline = db.Column(db.Integer)

    priority_pre_announcement = db.Column(db.Boolean, default=True)  # 사전규격 우선
    sme_only = db.Column(db.Boolean, default=False)  # 중소기업만

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        """딕셔너리로 변환"""
        return {
            'id': self.id,
            'name': self.name,
            'is_default': self.is_default,
            'include_keywords': json.loads(
                self.include_keywords) if self.include_keywords else [],
            'exclude_keywords': json.loads(
                self.exclude_keywords) if self.exclude_keywords else [],
            'regions': json.loads(
                self.regions) if self.regions else [],
            'categories': json.loads(
                    self.categories) if self.categories else [],
            'business_types': json.loads(self.business_types or '[]'),
            'include_goods': bool(self.include_goods),
            'min_price': self.min_price,
            'max_price': self.max_price,
            'days_before_deadline': self.days_before_deadline,
            'priority_pre_announcement': self.priority_pre_announcement,
            'sme_only': self.sme_only,
            'created_at': self.created_at.isoformat()}


class CrawlLog(db.Model):
    """크롤링 로그 테이블"""
    __tablename__ = 'crawl_logs'

    id = db.Column(db.Integer, primary_key=True)
    started_at = db.Column(db.DateTime, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)

    total_found = db.Column(db.Integer, default=0)
    new_tenders = db.Column(db.Integer, default=0)

    # JSON: {site_name: {success: bool, count: int}}
    site_results = db.Column(db.Text)
    # running/completed/partial/failed/stopped
    status = db.Column(db.String(50), default='running')
    error_message = db.Column(db.Text)

    def to_dict(self):
        """딕셔너리로 변환"""
        sites = json.loads(self.site_results) if self.site_results else {}
        status = self.status
        # 기존 기록은 원본을 보존하고 읽을 때만 불완전한 회차를 구분한다.
        if status == 'completed' and any(not s.get('success') or not s.get('count') or s.get('warning')
                                         for s in sites.values()):
            status = 'partial'
        return {
            'id': self.id,
            'started_at': self.started_at.isoformat(),
            'completed_at': self.completed_at.isoformat() if self.completed_at else None,
            'total_found': self.total_found,
            'new_tenders': self.new_tenders,
            'site_results': sites,
            'status': status,
            'error_message': self.error_message}


class TenderMemo(db.Model):
    """공고별 공유 메모 (전체 사용자 공개)"""
    __tablename__ = 'tender_memos'

    id = db.Column(db.Integer, primary_key=True)
    tender_id = db.Column(db.Integer, db.ForeignKey('tenders.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)

    tender = db.relationship('Tender', backref=db.backref('memos', lazy=True, cascade='all, delete-orphan'))
    user = db.relationship('User', backref=db.backref('memos', lazy=True, cascade='all, delete-orphan'))

    def to_dict(self):
        is_edited = bool(self.updated_at and self.created_at and self.updated_at > self.created_at)
        return {
            'id': self.id,
            'tender_id': self.tender_id,
            'user_id': self.user_id,
            'username': self.user.display_name if self.user else '알 수 없음',
            'user_role': self.user.role if self.user else 'user',
            'content': self.content,
            'created_at': self.created_at.isoformat() + 'Z',
            'updated_at': self.updated_at.isoformat() + 'Z',
            'is_edited': is_edited,
        }


class DismissedTender(db.Model):
    """관심없음 처리된 공고 (사용자별)"""
    __tablename__ = 'dismissed_tenders'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    tender_id = db.Column(db.Integer, db.ForeignKey('tenders.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint('user_id', 'tender_id'),)

    user = db.relationship('User', backref=db.backref('dismissed_tenders', lazy=True, cascade='all, delete-orphan'))
    tender = db.relationship('Tender', backref=db.backref('dismissed_by', lazy=True))


class RecommendationOverride(db.Model):
    """자동 제외에서 복원한 개별 공고. 관심공고나 자격 판정으로 간주하지 않는다."""
    __tablename__ = 'recommendation_overrides'
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), primary_key=True)
    tender_id = db.Column(db.Integer, db.ForeignKey('tenders.id'), primary_key=True)
    user = db.relationship('User', backref=db.backref('recommendation_overrides', cascade='all, delete-orphan'))
    tender = db.relationship('Tender', backref=db.backref('recommendation_overrides', cascade='all, delete-orphan'))


class HiddenTrendTopic(db.Model):
    """공고 수를 바꾸지 않고 내 트렌드 목록에서만 숨기는 표현."""
    __tablename__ = 'hidden_trend_topics'
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), primary_key=True)
    topic = db.Column(db.String(40), primary_key=True)
    user = db.relationship('User', backref=db.backref('hidden_trend_topics', cascade='all, delete-orphan'))


class TrendPreference(db.Model):
    """사용자가 동향에서만 숨기는 조건. 상세검색 필터 및 추천 설정과 독립이다."""
    __tablename__ = 'trend_preferences'
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), primary_key=True)
    fields = db.Column(db.JSON, nullable=False, default=list)
    keywords = db.Column(db.JSON, nullable=False, default=list)
    user = db.relationship('User', backref=db.backref('trend_preference', uselist=False,
                                                       cascade='all, delete-orphan'))


class UserPreference(db.Model):
    """사용자별 개인 설정 (관심 키워드, 제외 키워드, 금액 범위)"""
    __tablename__ = 'user_preferences'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey('users.id'),
        unique=True,
        nullable=False)
    interest_keywords = db.Column(db.Text, default='[]')   # JSON array
    exclude_keywords = db.Column(db.Text, default='[]')    # JSON array
    budget_min = db.Column(db.BigInteger, nullable=True)
    budget_max = db.Column(db.BigInteger, nullable=True)
    # 사업유형별 가중치 {"교육운영": 1.5, "시설운영": 0.5, ...} 기본값 1.0
    type_weights = db.Column(db.Text, default='{}')
    core_keywords = db.Column(db.Text, default='[]')  # JSON array — 핵심 키워드 (2배 가중치)
    memos_last_seen_at = db.Column(db.DateTime, nullable=True)  # 마지막으로 타인 메모 확인한 시각

    user = db.relationship('User', backref=db.backref('preference', uselist=False, cascade='all, delete-orphan'))

    def get_interest_keywords(self):
        try:
            raw = json.loads(self.interest_keywords or '[]')
            keywords = []
            for item in raw:
                for kw in str(item).split(','):
                    kw = kw.strip()
                    if kw:
                        keywords.append(kw)
            return keywords
        except Exception:
            return []

    def get_exclude_keywords(self):
        try:
            return json.loads(self.exclude_keywords or '[]')
        except Exception:
            return []

    def get_budget_range(self):
        result = {}
        if self.budget_min is not None:
            result['min'] = self.budget_min
        if self.budget_max is not None:
            result['max'] = self.budget_max
        return result

    def get_type_weights(self):
        try:
            return json.loads(self.type_weights or '{}')
        except Exception:
            return {}

    def get_core_keywords(self):
        try:
            raw = json.loads(self.core_keywords or '[]')
            return [str(k).strip() for k in raw if str(k).strip()]
        except Exception:
            return []


class UserPreferenceHistory(db.Model):
    """사용자 키워드 변경 이력 — 저장 직전 상태를 자동 스냅샷, 최대 10건 유지"""
    __tablename__ = 'user_preferences_history'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    interest_keywords = db.Column(db.Text, default='[]')
    exclude_keywords = db.Column(db.Text, default='[]')
    core_keywords = db.Column(db.Text, default='[]')
    budget_min = db.Column(db.BigInteger, nullable=True)
    budget_max = db.Column(db.BigInteger, nullable=True)
    type_weights = db.Column(db.Text, default='{}')
    saved_at = db.Column(db.DateTime, nullable=False)

    user = db.relationship('User', backref=db.backref('pref_history', lazy=True, cascade='all, delete-orphan'))

    def to_dict(self):
        import json as _json
        return {
            'id': self.id,
            'user_id': self.user_id,
            'interest_keywords': _json.loads(self.interest_keywords or '[]'),
            'exclude_keywords': _json.loads(self.exclude_keywords or '[]'),
            'core_keywords': _json.loads(self.core_keywords or '[]'),
            'budget_min': self.budget_min,
            'budget_max': self.budget_max,
            'type_weights': _json.loads(self.type_weights or '{}'),
            'saved_at': self.saved_at.isoformat() if self.saved_at else None,
        }


class Bookmark(db.Model):
    """즐겨찾기 테이블"""
    __tablename__ = 'bookmarks'

    # 스크랩 라벨 선택지 (안 3)
    LABEL_CHOICES = [
        ('executable',  '수행 가능'),   # +15점 보너스
        ('experienced', '경험 있음'),   # +10점 보너스
        ('interested',  '관심사'),      # +5점 보너스
        ('reference',   '참고용'),      # +0점
    ]
    LABEL_BONUS = {
        'executable':  15,
        'experienced': 10,
        'interested':   5,
        'reference':    0,
    }

    id = db.Column(db.Integer, primary_key=True)
    tender_id = db.Column(
        db.Integer,
        db.ForeignKey('tenders.id'),
        nullable=False)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey('users.id'),
        nullable=True)   # NULL = 마이그레이션 전 기존 데이터
    user_note = db.Column(db.Text)
    label = db.Column(db.String(20), nullable=True)   # 스크랩 라벨
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        """딕셔너리로 변환"""
        return {
            'id': self.id,
            'tender_id': self.tender_id,
            'user_note': self.user_note,
            'label': self.label,
            'created_at': self.created_at.isoformat()
        }


class Company(db.Model):
    """회사별 계약과 좌석. 최초 회사는 이용 기간을 비워 둘 수 있다."""
    __tablename__ = 'companies'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False, unique=True)
    slug = db.Column(db.String(100), nullable=False, unique=True)
    status = db.Column(db.String(20), nullable=False, default='active', server_default='active')
    plan_code = db.Column(db.String(30), nullable=False)
    seat_limit = db.Column(db.Integer, nullable=False)
    period_start = db.Column(db.Date)
    period_end = db.Column(db.Date)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.current_timestamp())
    updated_at = db.Column(db.DateTime, nullable=False, server_default=db.func.current_timestamp(),
                           onupdate=db.func.current_timestamp())
    __table_args__ = tuple(db.CheckConstraint(expr) for expr in COMPANY_CHECKS)

    @validates('plan_code')
    def _validate_plan_code(self, key, value):
        if value not in PLAN_CATALOG:
            raise ValueError(f'Unknown plan_code: {value}')
        return value


class User(db.Model):
    """사용자 테이블"""
    __tablename__ = 'users'
    ROLE_NAMES = {'user': '일반회원', 'moderator': '팀장', 'admin': '총괄 관리자'}

    id             = db.Column(db.Integer, primary_key=True)
    username       = db.Column(db.String(80), unique=True, nullable=False)
    password_hash  = db.Column(db.String(200), nullable=True)   # 소셜 전용 계정은 NULL
    role           = db.Column(db.String(20), default='user')   # 'admin'|'moderator'|'user'
    company_id     = db.Column(db.Integer, db.ForeignKey('companies.id'), nullable=True)  # 이관 전 호환
    is_operator    = db.Column(db.Boolean(create_constraint=True), nullable=False, default=False,
                               server_default=db.text('0'))
    nickname       = db.Column(db.String(80), nullable=True)
    created_at     = db.Column(db.DateTime, default=datetime.utcnow)

    # ── 신규 필드 ─────────────────────────────────────────────────
    email               = db.Column(db.String(120), unique=True, nullable=True)
    status              = db.Column(db.String(20), default='active')  # 'pending'|'active'|'suspended'
    last_login_at       = db.Column(db.DateTime, nullable=True)

    # 소셜 로그인 연결
    kakao_id            = db.Column(db.String(100), unique=True, nullable=True)
    google_id           = db.Column(db.String(100), unique=True, nullable=True)
    naver_id            = db.Column(db.String(100), unique=True, nullable=True)

    # 이메일 인증 (임시 저장)
    email_verify_code   = db.Column(db.String(10), nullable=True)
    email_verify_expiry = db.Column(db.DateTime, nullable=True)

    @property
    def can_view_trends(self):
        return self.status == 'active' and self.role == 'admin'

    @property
    def display_name(self):
        """닉네임이 있으면 닉네임, 없으면 아이디"""
        return self.nickname or self.username

    def to_dict(self):
        return {
            'id': self.id,
            'username': self.username,
            'nickname': self.nickname or '',
            'display_name': self.display_name,
            'role': self.role,
            'email': self.email or '',
            'status': self.status or 'active',
            'last_login_at': self.last_login_at.isoformat() if self.last_login_at else None,
            'has_password': self.password_hash is not None,
            'has_kakao': self.kakao_id is not None,
            'has_google': self.google_id is not None,
            'has_naver': self.naver_id is not None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class CompanyPayment(db.Model):
    """운영자가 기록한 입금과 그 입금으로 연장한 기간."""
    __tablename__ = 'company_payments'

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey('companies.id'), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    paid_on = db.Column(db.Date, nullable=False)
    period_start = db.Column(db.Date, nullable=False)
    period_end = db.Column(db.Date, nullable=False)
    method = db.Column(db.String(20), nullable=False)
    reference = db.Column(db.Text)
    note = db.Column(db.Text)
    recorded_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    request_key = db.Column(db.Text, nullable=False, unique=True)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.current_timestamp())
    __table_args__ = tuple(db.CheckConstraint(expr) for expr in PAYMENT_CHECKS)


class TenderAnalysis(db.Model):
    """공고 AI 분석 결과 캐시 테이블"""
    __tablename__ = 'tender_analyses'

    id = db.Column(db.Integer, primary_key=True)
    tender_id = db.Column(
        db.Integer,
        db.ForeignKey('tenders.id'),
        unique=True,
        nullable=False,
    )
    files_found    = db.Column(db.Text, default='[]')   # JSON list
    text_length    = db.Column(db.Integer, default=0)
    rule_extract   = db.Column(db.Text, default='{}')   # JSON dict
    gemini_sections = db.Column(db.Text, default='null') # JSON dict|null
    model_used     = db.Column(db.String(100))
    error          = db.Column(db.Text)
    created_at     = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at     = db.Column(db.DateTime, default=datetime.utcnow)

    tender = db.relationship('Tender', backref=db.backref('analysis', uselist=False))

    def to_dict(self):
        return {
            'files_found':     json.loads(self.files_found  or '[]'),
            'text_length':     self.text_length or 0,
            'rule_extract':    json.loads(self.rule_extract  or '{}'),
            'gemini_sections': json.loads(self.gemini_sections or 'null'),
            'model_used':      self.model_used,
            'error':           self.error,
            'cached':          True,
            'cached_at':       self.updated_at.isoformat() if self.updated_at else None,
        }


class TenderView(db.Model):
    """공고 상세 열람 기록 (사용자별 마지막 열람 시각)"""
    __tablename__ = 'tender_views'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    tender_id = db.Column(db.Integer, db.ForeignKey('tenders.id'), nullable=False)
    viewed_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    # 대시보드 '읽은 공고'에서 지운 시각. 지워도 열람 기록은 남는다(다시 대시보드 목록으로 돌아오지 않게). 다시 열어 보면 None 으로 되돌린다
    cleared_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (db.UniqueConstraint('user_id', 'tender_id'),)

    user = db.relationship('User', backref=db.backref('tender_views', lazy=True, cascade='all, delete-orphan'))


class AgencyWeight(db.Model):
    """기관별 가중치 테이블 (사용자별)"""
    __tablename__ = 'agency_weights'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    agency_name = db.Column(db.String(200), nullable=False)
    weight = db.Column(db.Float, default=5.0)  # 예전 값 0 / 2.5 / 5 / 7.5 / 10 — 3부 뒤로는 쓰지 않는다 (기록으로 남김)
    mark = db.Column(db.String(10), nullable=True)  # 3부: 'key'(중점) / 'low'(후순위). 점수와 별도의 표시. NULL 이면 영향 없음
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('agency_weights', lazy=True, cascade='all, delete-orphan'))

    def to_dict(self):
        return {
            'id': self.id,
            'agency_name': self.agency_name,
            'weight': self.weight,
            'mark': self.mark,
        }


# ── 이유 칩과 자격 확인 규칙 (docs/product-contract.md 5부) ───────────────────
# 저장·조회·판단은 reasons.py 를 거친다. 둘 다 계정별 자료다.

class TenderReason(db.Model):
    """공고를 제외하거나 검토하면서 남긴 이유 (계정별, 한 공고에 여러 개)."""
    __tablename__ = 'tender_reasons'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    tender_id = db.Column(db.Integer, db.ForeignKey('tenders.id'), nullable=False, index=True)
    reason = db.Column(db.String(20), nullable=False)      # reasons.REASONS 의 코드
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (db.UniqueConstraint('user_id', 'tender_id', 'reason'),)

    # 계정을 지우면 함께 지운다 — users.id 는 다시 쓰일 수 있어, 남겨 두면 새 계정이 물려받는다
    user = db.relationship('User', backref=db.backref('tender_reasons', lazy=True, cascade='all, delete-orphan'))


class ReasonRule(db.Model):
    """확인받은 규칙: 제목에 이 낱말들이 든 공고에 '자격 확인 필요' 표시를 붙인다 (계정별)."""
    __tablename__ = 'reason_rules'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    reason = db.Column(db.String(20), nullable=False)
    words = db.Column(db.Text, nullable=False)              # JSON 목록. 모두 들어 있어야 걸린다
    status = db.Column(db.String(10), nullable=False, default='on')   # on / off / rejected(후보를 거절함)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('reason_rules', lazy=True, cascade='all, delete-orphan'))


# ── 사례로 배우는 점수 (docs/product-contract.md) ─────────────────────────────
# 저장·조회는 case_store.py 를 거친다.

class CaseExample(db.Model):
    """좋은 사례로 넣은 공고 (사용자별). 북마크는 여기 넣지 않고 bookmarks 에서 바로 읽는다."""
    __tablename__ = 'case_examples'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    tender_id = db.Column(db.Integer, db.ForeignKey('tenders.id'), nullable=False)
    source = db.Column(db.String(20), nullable=False)   # report(신고) / similar(비슷한 공고 구역의 [좋음])
    created_at = db.Column(db.DateTime, default=datetime.now)

    __table_args__ = (db.UniqueConstraint('user_id', 'tender_id'),)


class MissedReport(db.Model):
    """놓친 공고 신고와 그때의 진단 결과"""
    __tablename__ = 'missed_reports'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    query = db.Column(db.String(500), nullable=False)
    tender_id = db.Column(db.Integer, nullable=True)     # 찾지 못했으면 NULL
    verdict = db.Column(db.String(20), nullable=False)
    detail = db.Column(db.Text, nullable=False, default='{}')   # JSON
    source_note = db.Column(db.String(500), nullable=True)      # 수집 안 됨: 어디서 본 공고인지
    created_at = db.Column(db.DateTime, default=datetime.now)


class CaseEvalRun(db.Model):
    """채점 결과 이력"""
    __tablename__ = 'case_eval_runs'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    run_at = db.Column(db.DateTime, default=datetime.now)
    metrics = db.Column(db.Text, nullable=False)   # JSON


class CaseSortSetting(db.Model):
    """대시보드를 사례 점수로 정렬할지 (사용자별)"""
    __tablename__ = 'case_sort_settings'

    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), primary_key=True)
    enabled = db.Column(db.Boolean, nullable=False, default=False)
    changed_at = db.Column(db.DateTime, default=datetime.now)


def init_db(app):
    """데이터베이스 초기화"""
    db.init_app(app)

    with app.app_context():
        db.create_all()

        # create_all은 기존 users를 바꾸지 않는다. 첫 User 조회 전에 열만 준비한다.
        # 아래 구버전 이관의 예외 처리와 분리한다. 소속과 운영 권한은 전용 명령에서만 지정한다.
        with db.engine.begin() as conn:
            conn.exec_driver_sql('BEGIN IMMEDIATE')
            ensure_user_columns(conn.connection.driver_connection)

        # 스키마 마이그레이션
        from sqlalchemy import text
        migrations = [
            ('ALTER TABLE bookmarks ADD COLUMN label TEXT',                         '[DB] bookmarks.label 추가'),
            ('ALTER TABLE bookmarks ADD COLUMN user_id INTEGER',                    '[DB] bookmarks.user_id 추가'),
            ('ALTER TABLE filters ADD COLUMN business_types TEXT', '[DB] filters.business_types 추가'),
            ('ALTER TABLE filters ADD COLUMN include_goods BOOLEAN DEFAULT 0', '[DB] filters.include_goods 추가'),
            ('ALTER TABLE filters ADD COLUMN user_id INTEGER',                      '[DB] filters.user_id 추가'),
            ('ALTER TABLE user_preferences ADD COLUMN type_weights TEXT DEFAULT "{}"', '[DB] user_preferences.type_weights 추가'),
            ('ALTER TABLE tenders ADD COLUMN business_number TEXT',                 '[DB] tenders.business_number 추가'),
            ('ALTER TABLE users ADD COLUMN nickname TEXT',                          '[DB] users.nickname 추가'),
            ('ALTER TABLE tender_views ADD COLUMN cleared_at DATETIME',             '[DB] tender_views.cleared_at 추가'),
            ('ALTER TABLE agency_weights ADD COLUMN mark TEXT',                     '[DB] agency_weights.mark 추가'),
        ]
        # 중소벤처 24 공고 중 기관명이 '기타'인 것은 '중소벤처 24'로 정정
        data_fixes = [
            ("UPDATE tenders SET agency = '중소벤처 24' WHERE source_site = '중소벤처 24' AND agency = '기타'",
             '[DB] 중소벤처 24 기타 기관명 → 중소벤처 24 정정'),
        ]
        for sql, msg in migrations:
            try:
                db.session.execute(text(sql))
                db.session.commit()
                print(msg)
            except Exception:
                db.session.rollback()

        # 최초 저장일과 알리오의 마감일 대조가 전체 공고를 순회하지 않도록 한다.
        try:
            db.session.execute(text('CREATE INDEX IF NOT EXISTS ix_tenders_created ON tenders(created_at)'))
            db.session.execute(text('CREATE INDEX IF NOT EXISTS ix_tenders_site_deadline ON tenders(source_site, deadline_date)'))
            db.session.execute(text('CREATE INDEX IF NOT EXISTS ix_tenders_deadline ON tenders(deadline_date)'))
            db.session.commit()
        except Exception:
            db.session.rollback()
            app.logger.exception('공고 조회용 색인 준비 실패')

        for sql, msg in data_fixes:
            try:
                result = db.session.execute(text(sql))
                db.session.commit()
                if result.rowcount:
                    print(f'{msg} ({result.rowcount}건)')
            except Exception:
                db.session.rollback()

        # business_number 역산 채우기 — G2B tender_number 접미 숫자 추출
        try:
            import re as _re_biz
            _biz_pattern = _re_biz.compile(r'^[A-Z]\d+[A-Z]+(\d+)$')
            _needs_fill = db.session.execute(
                text("SELECT id, tender_number FROM tenders WHERE business_number IS NULL AND tender_number IS NOT NULL")
            ).fetchall()
            if _needs_fill:
                _filled = 0
                for row in _needs_fill:
                    m = _biz_pattern.match(row[1])
                    if m:
                        db.session.execute(
                            text("UPDATE tenders SET business_number = :biz WHERE id = :id"),
                            {'biz': m.group(1), 'id': row[0]}
                        )
                        _filled += 1
                db.session.commit()
                if _filled:
                    print(f'[DB] business_number 역산 채우기: {_filled}건')
        except Exception as _e:
            db.session.rollback()
            print(f'[DB] business_number 채우기 오류: {_e}')

        # 기본 관리자 계정 생성 (유저가 아무도 없을 때)
        if User.query.count() == 0:
            from werkzeug.security import generate_password_hash
            admin = User(
                username='admin',
                password_hash=generate_password_hash('admin'),
                role='admin',
            )
            db.session.add(admin)
            db.session.commit()
            print("[DB] 기본 관리자 계정 생성: admin / admin (반드시 비밀번호를 변경하세요)")

        # 기본 필터가 없으면 생성
        if Filter.query.filter_by(is_default=True).first() is None:
            default_filter = Filter(
                name='내 기본 필터',
                is_default=True,
                include_keywords=json.dumps(['AI', '웹개발', '소프트웨어']),
                exclude_keywords=json.dumps(['철거', '폐기물', '청소']),
                regions=json.dumps(['서울', '경기']),
                min_price=10000000,
                max_price=500000000,
                days_before_deadline=15,
                priority_pre_announcement=True,
                sme_only=False
            )
            db.session.add(default_filter)
            db.session.commit()
            print("기본 필터가 생성되었습니다.")
