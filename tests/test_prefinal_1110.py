"""본선 전 수정(11.10.) — 촬영 안내 '권장' 표기, 공공요금·보험료 감면 묶음 표시."""
import json
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))

from guide import guide, render_html  # noqa: E402
from match import Profile  # noqa: E402


class PhotoGuideIsRecommended(unittest.TestCase):
    """공식 사진 인정 기준이 없으므로 촬영 안내는 모두 '권장'으로 표시"""

    def test_note_says_no_official_standard(self):
        g = json.loads((ROOT / "kb" / "proof_guide.json").read_text(encoding="utf-8"))
        self.assertIn("기준은 없어요", g["photo_guide"]["_note"])
        self.assertIn("권장 촬영 방법", g["photo_guide"]["_note"])

    def test_render_uses_recommended_heading(self):
        g = guide(Profile("48220", "광도면", "주택", "침수", {"is_resident": True}),
                  "EV-2026-08-GN-RAIN", date(2026, 8, 22))
        out = render_html(g, "t")
        self.assertIn("권장 촬영 방법", out)
        self.assertNotIn("사진으로 남길 것", out)
        self.assertNotIn("인정 정의", out)

    def test_web_uses_recommended_heading(self):
        web = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("<h2>권장 촬영 방법</h2>", web)
        self.assertNotIn("사진으로 남길 것", web)


class UtilityBundle(unittest.TestCase):
    """홀드아웃 재평가(11.1.)에서 저숙련층이 놓친 전기·가스·통신·TV·건보료 감면을 한 장으로 묶음"""

    def test_bundled_programs_are_onestop_utilities(self):
        ps = {p["id"]: p for p in json.loads((ROOT / "kb" / "programs.json").read_text(encoding="utf-8"))["programs"]}
        for pid in ("S26", "S27", "S29", "S32", "S33"):
            self.assertEqual(ps[pid]["application"]["method"], "원스톱", pid)
            self.assertIn(ps[pid]["category"], ("공공요금", "사회보험"), pid)

    def test_web_has_bundle(self):
        web = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("function listGroup(", web)
        self.assertIn("listGroup(by(s))", web)
        self.assertIn("BUNDLE_CATS = ['공공요금', '사회보험']", web)


class LateReportNote(unittest.TestCase):
    """피해 신고 기한이 지난 뒤 조회하면 신고가 전제인 지원 카드에 '기한 지남' 안내(홀드아웃 재평가 11.1.)"""

    def test_engine_marks_late_report(self):
        from match import plan
        prof = Profile("48220", "용남면", "주택", "침수", {"is_owner": True, "is_tenant": False, "is_resident": True, "household_size": 3})
        p = plan(prof, "EV-2026-08-GN-RAIN", date(2026, 10, 31))
        d02 = next(i for i in p["cash"] if i["id"] == "D02")
        self.assertIn("2026-08-28", d02["report_note"])
        before = plan(prof, "EV-2026-08-GN-RAIN", date(2026, 8, 25))
        self.assertIsNone(next(i for i in before["cash"] if i["id"] == "D02")["report_note"])

    def test_web_shows_late_note_on_card(self):
        web = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("function lateNote(", web)
        self.assertIn("LATE[r.program_id] ? lateNote(", web)
        self.assertIn("제8조제3항제3호", web)


if __name__ == "__main__":
    unittest.main()
