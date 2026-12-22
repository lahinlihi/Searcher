"""교육운영 보완 규칙은 기존 유형에 걸리지 않은 제목에만 적용한다."""
from types import SimpleNamespace
from unittest import TestCase

import relevance
import scoring


KEYWORDS = ['교육', '운영', '용역', '채용']
WEIGHTS = {'교육운영': 45, '시설운영': 15, '유지관리': 0, '콘텐츠개발': 35, '컨설팅': 25, '연구용역': 15}


class TrainingFallbackTests(TestCase):
    def test_training_uses_configured_weight_including_zero(self):
        for title in (
            '2027년 임직원 교육훈련 및 조직문화 통합 위탁운영',
            '서울 매력일자리 사업 직무교육기관 운영 용역',
            '2026년도 IT역량교육과정 위탁운영',
        ):
            tender = SimpleNamespace(title=title, agency='')
            for weight, expected in ((35, 35), (0, 0), (1.0, 45)):
                with self.subTest(title=title, weight=weight):
                    _, name, _, points, _ = scoring._score_and_type(tender, KEYWORDS, {'교육운영': weight})
                    self.assertEqual((name, points), ('교육운영', expected))

    def test_existing_types_and_scores_are_unchanged(self):
        # 변경 전 실측값 — 제목, 유형, 유형 원점수, 규칙 합계, 사례 혼합 전 목록 점수
        for title, name, raw, total, base in (
            ('순천향대학교 통학버스 및 셔틀버스 위탁운영', '기타', 0, 10.3, 8.8),
            ('건강검진 위탁운영 서비스', '기타', 0, 10.3, 8.8),
            ('직원 채용 대행', '기타', 0, 12.1, 11.8),
            ('임직원 교육훈련 계획', '기타', 0, 10.3, 8.8),
            ('교육훈련센터 기계 및 보일러·가스 설비 유지관리 용역', '유지관리', 10, 16.2, 18.7),
            ('교육훈련센터 급식소 운영 위탁 용역', '시설운영', 40, 38.4, 47.3),
            ('직장인 디지털 직무교육 프로그램 확대', '교육운영', 50, 55.0, 58.3),
            ('경영 컨설팅 용역', '컨설팅', 20, 37.1, 39.6),
            ('온라인 교육 콘텐츠 개발 용역', '콘텐츠개발', 35, 53.4, 61.2),
            ('지역산업 정책연구용역', '연구용역', 10, 25.3, 25.5),
            ('교육훈련 위탁운영 시스템 유지관리 용역', '유지관리', 10, 21.7, 27.8),
        ):
            with self.subTest(title=title):
                cleaned = scoring._clean_title_for_scoring(title)
                self.assertEqual(scoring._detect_business_type(cleaned), (name, raw))
                tender = SimpleNamespace(title=title, agency='')
                score, kind, kw, points, _ = scoring._score_and_type(tender, KEYWORDS, WEIGHTS)
                self.assertEqual((kind, score), (name, total))
                self.assertEqual(round(relevance.base_score(kw, points, relevance.type_max(WEIGHTS)), 1), base)
