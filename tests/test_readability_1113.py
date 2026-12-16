"""보기 어려운 것 고치기(11.13., 페르소나 재평가 반영) — 기준일 뒤 발표된 변경은 안 보임, 사회재난 피해 신고는 선포 전에도."""
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))
from match import NEED_INFO, RECHECK, Profile, match  # noqa: E402

RAIN, FIRE = "EV-2026-08-GN-RAIN", "EV-2025-03-YN-FIRE"


class FutureUpdateHidden(unittest.TestCase):
    def test_sme_special_terms_only_after_announcement(self):
        p = Profile("48220", "산양읍", "사업장", "침수", {})
        before = {r.program_id: r for r in match(p, RAIN, date(2026, 8, 25), mvp_only=False)}
        after = {r.program_id: r for r in match(p, RAIN, date(2026, 10, 7), mvp_only=False)}
        self.assertIsNone(before["G08D"].update)                    # 8/25엔 9/28 의결·10/6 보도 내용을 모름
        self.assertIn("10/6", after["G08D"].update or "")


class ReportBeforeDeclaration(unittest.TestCase):
    def test_social_report_open_before_zone(self):
        p = Profile("31710", "", "주택", "반파", {"is_resident": True, "is_owner": True, "is_tenant": False, "household_size": 3})
        rs = {r.program_id: r for r in match(p, FIRE, date(2025, 3, 23))}   # 울주는 3/24 선포
        self.assertEqual(rs["D01"].status, NEED_INFO)                       # 신고는 지금(사회재난 신고 근거는 원문 확인 전)
        self.assertEqual(rs["D02B"].status, RECHECK)                        # 지원은 선포 뒤


if __name__ == "__main__":
    unittest.main()
