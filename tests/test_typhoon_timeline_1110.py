"""태풍(2020 마이삭·하이선) Layer 2와 선포 단계별 비교(timeline) — 11.10."""
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402

from app.server import app  # noqa: E402
from match import Profile, match, timeline  # noqa: E402

TY = "EV-2020-09-TYPHOON"
OWNER = {"is_owner": True, "is_tenant": False, "is_resident": True, "household_size": 2}


def tl(sgg, emd, eid=TY, dmg="침수"):
    return timeline(Profile(sgg, emd, "주택", dmg, OWNER), eid)


class Typhoon(unittest.TestCase):
    def test_priority_vs_second_declaration(self):
        """울릉은 9/15 우선 선포, 포항(전역)·청송 파천면·거제 동부면은 9/23 2차, 청송 진보면·거제 고현동은 범위 밖"""
        hit = lambda t: next((p["date"] for p in t if p["this_declaration_hit"]), None)
        self.assertEqual(hit(tl("47940", "울릉읍")), "2020-09-15")
        self.assertEqual(hit(tl("47110", "")), "2020-09-23")
        self.assertEqual(hit(tl("47750", "파천면")), "2020-09-23")
        self.assertEqual(hit(tl("48310", "동부면")), "2020-09-23")
        self.assertIsNone(hit(tl("47750", "진보면")))
        self.assertIsNone(hit(tl("48310", "고현동")))

    def test_new_items_on_declaration_are_utility_reductions(self):
        t = tl("48310", "동부면")
        new = t[-1]["new"]
        self.assertIn("전기요금 감면", new)
        self.assertEqual(t[0]["new"], [])
        self.assertGreater(t[-1]["n_available"], t[0]["n_available"])

    def test_2026_only_measures_excluded(self):
        ids = {r.program_id for r in match(Profile("48310", "동부면", "주택", "침수", OWNER), TY, date(2020, 9, 24))}
        self.assertFalse(ids & {"T01", "T02", "T03", "L01", "L02"})
        self.assertIn("D02", ids)

    def test_main_event_timeline(self):
        """운영 재난도 같은 함수 — 통영 광도면은 9/4 추가 선포 때 포함"""
        t = tl("48220", "광도면", "EV-2026-08-GN-RAIN")
        self.assertEqual([p["date"] for p in t], ["2026-08-20", "2026-08-21", "2026-09-04"])
        self.assertTrue(t[-1]["this_declaration_hit"])

    def test_api_returns_timeline_and_whole_city_without_emd(self):
        c = TestClient(app)
        r = c.post("/api/analyze", json={"event_id": TY, "sigungu_code": "47110", "target": "주택", "damage_type": "침수",
                                         "as_of": "2020-09-24", "extra": OWNER})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["zone"]["declared"])
        self.assertEqual(len(d["timeline"]), 3)
        self.assertEqual(c.post("/api/analyze", json={"event_id": TY, "sigungu_code": "47110", "target": "주택",
                                                      "damage_type": "침수", "as_of": "2020-08-01"}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
