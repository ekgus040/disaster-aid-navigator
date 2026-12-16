"""간단 화면(11.17.) — 지원 목록·받을 조합·입증 가이드를 한 줄 목록으로, 기본 화면"""
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class CompactTest(unittest.TestCase):
    def test_default_is_compact(self):
        self.assertIn("return sessionStorage.getItem('dn_ui') || 'B';", HTML)
        self.assertIn("if (SIMPLE) return compactList(d);", HTML)
        self.assertIn("SIMPLE && !EMP() ? compactCombo(d)", HTML)
        self.assertIn("SIMPLE ? compactGuide(d)", HTML)

    def test_list_groups_by_action(self):
        # 신고서 한 장으로 / 따로 신청 / 기한 안에 물어보고 / 조건 맞으면(접음) / 선포되면(접음)
        for s in ("신고서 한 장으로 받아요", "따로 신청해요", "기한 안에 물어보고 신청해요", "'조건이 맞으면 받아요'"):
            self.assertIn(s, HTML)
        # 기한 남은 '확인 필요'는 접지 않음(11.11. 재평가)
        # 11.18. 피해 신고(D01)는 신고서 묶음 맨 위에 있으므로 확인 필요 묶음에서 제외
        self.assertIn("const soon = needAll.filter(r => r.program_id !== 'D01' && r.deadline && r.d_day >= 0), need = needAll.filter(r => r.program_id !== 'D01' && !soon.includes(r));\n  const nOk", HTML)
        # 요약 화면 건수와 같게
        self.assertIn("const nOk = ok.filter(r => r.program_id !== 'D01').length;", HTML)   # 11.17. 피해 신고 자체는 빼고 셈

    def test_row_keeps_evidence_and_explain(self):
        # 줄을 누르면 근거 원문·쉬운 말 설명 버튼이 그대로
        self.assertIn('<details class="ez-hide"><summary>근거 · 조건 원문</summary>', HTML)   # 쉬운 화면에서만 숨김
        self.assertIn('<button class="btn ghost exp" data-pid="${r.program_id}"', HTML)

    def test_combo_confirmed_rule_matches_engine(self):
        self.assertIn("const firm = i => i.status === '현재 확인 가능' && !i.conditional && i.verified && !i.expired;", HTML)

    def test_guide_keeps_photo_and_report_ids(self):
        # 사진 점검·피해 기록 보내기 처리기는 id로 연결 — 접힌 줄 안에서도 같은 id
        self.assertIn('<input type="file" id="photo"', HTML)
        self.assertIn("reportCard(true)", HTML)
        self.assertIn("id=\"rpBox\"", HTML)


if __name__ == "__main__":
    unittest.main()
