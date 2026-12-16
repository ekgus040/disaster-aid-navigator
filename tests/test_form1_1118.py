"""공식 피해신고서 미리 채우기(11.18.) — 별지 제1호서식(2025.11.27. 개정) 칸 구성과 개인정보 원칙."""
import re
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parents[1] / "web" / "index.html").read_text(encoding="utf-8")
FN = HTML[HTML.index("function form1Html()"):HTML.index("function sendForm1()")]


class Form1(unittest.TestCase):
    def test_sections_match_official_form(self):
        for t in ("[별지 제1호서식]", "개정 2025. 11. 27.", "자연재난 피해신고서", "1. 피해자 정보", "2. 피해 내용", "3. 간접 지원", "4. 확인 사항",
                  "도시가스 사용 여부", "자동차 소유 여부", "공공주택 임대 신청 희망 여부", "위기가족 긴급지원 희망 여부",
                  "건강보험료 체납 여부", "과태료 징수 유예 희망 여부", "재해손실 공제 신청 희망 여부",
                  "행정정보 공동이용 동의서", "개인정보 수집·이용 동의", "개인정보 제3자 제공·활용 동의", "작성 및 제출 방법",
                  "(제3쪽 중 제1쪽)", "(제3쪽 중 제2쪽)", "(제3쪽 중 제3쪽)"):
            self.assertIn(t, FN, t)

    def test_personal_fields_left_blank(self):
        # 이름·주민번호·계좌·연락처·서명·날짜는 앱이 채우지 않음
        for row in ("성명(대표자)", "재난지원금 지급통장 계좌번호", "연락처 · 이동전화"):
            line = next(l for l in FN.splitlines() if row in l)
            self.assertNotIn("${F(", line, row)
        self.assertNotIn("getFullYear", FN)
        self.assertNotIn("rpAddr", FN)            # 상세 주소(번지)는 채우지 않음 — 시·군·읍·면·동까지만

    def test_official_shaded_cells_untouched(self):
        # 회색 칸(확정·피해 구분·피해 원인)은 비운 칸만
        self.assertIn("const sh = '<td class=\"g\"></td>'.repeat(5);", FN)

    def test_only_for_natural_disaster(self):
        self.assertIn("META.event.crisis === '자연재난' ? `<button class=\"btn ghost\" id=\"f1Send\">", HTML)
        self.assertIn("if (e.target.id === 'f1Send') f1Open(); if (e.target.id === 'f1Make') sendForm1();", HTML)


class Form1Questions(unittest.TestCase):
    """'3. 간접 지원' 7칸을 예·아니오로 미리 묻기 — 서식 7칸과 1:1, 답은 서버로 안 보냄(11.18.)."""

    def test_seven_questions_map_to_form_rows(self):
        keys = re.findall(r"\['(\w+)', '[^']+\?', ", HTML[HTML.index("const F1Q = ["):HTML.index("let F1A = {};")])
        self.assertEqual(keys, ["gas", "car", "house", "family", "nhis", "fine", "inherit"])
        for k in keys:
            self.assertIn("${yn(F1A." + k + ")}", FN, k)

    def test_answers_stay_on_device(self):
        self.assertIn("ut('form1', 'n:' + F1Q.filter(([k]) => F1A[k] !== undefined).length);", HTML)
        self.assertNotIn("F1A)", HTML[HTML.index("function ut("):HTML.index("function utMask(")])
