"""지자체 현황판(익명 집계)·판정 API 테스트 — 개인정보 미저장, 소수 셀 비공개, 키·호출량."""
import json
import sqlite3
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from app import insight  # noqa: E402
from match import Profile, match  # noqa: E402

EV = "EV-2026-08-GN-RAIN"


def db():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE subscribers(id TEXT PRIMARY KEY, phone TEXT, profile TEXT, last_checked TEXT, created TEXT, delete_after TEXT)")
    c.execute("CREATE TABLE notifications(id INTEGER PRIMARY KEY AUTOINCREMENT, subscriber TEXT, sent_on TEXT, kind TEXT, text TEXT, dry_run INTEGER)")
    insight.ensure(c)
    return c


class Dashboard(unittest.TestCase):
    def test_log_has_no_personal_fields(self):
        c = db()
        p = Profile("48220", "광도면", "주택", "침수", {"household_size": 3})
        insight.log_query(c, p, date(2026, 8, 22), match(p, EV, date(2026, 8, 22), mvp_only=True))
        cols = [r[1] for r in c.execute("PRAGMA table_info(queries)")]
        for bad in ("phone", "name", "ip", "text", "address"):
            self.assertNotIn(bad, cols)

    def test_small_cells_hidden(self):
        c = db()
        for i in range(7):
            p = Profile("48220", "광도면" if i < 6 else "한산면", "주택", "침수", {})
            insight.log_query(c, p, date(2026, 8, 22), match(p, EV, date(2026, 8, 22), mvp_only=True))
        d = insight.dashboard(c, "48220", date(2026, 8, 26))
        rows = {r["emd"]: r for r in d["emd"]}
        self.assertEqual(rows["광도면"]["by_type"]["침수"], 6)
        self.assertEqual(rows["한산면"]["by_type"]["침수"], "5 미만")
        self.assertIn("광도면", d["out_of_zone_hot"])      # 8/26 기준 광도면은 선포 범위 밖
        self.assertNotIn("한산면", d["out_of_zone_hot"])   # 5건 미만은 신호로 쓰지 않음

    def test_expansion_clears_out_of_zone(self):
        c = db()
        insight.seed_demo(c, until=date(2026, 9, 6), n_subscribers=6)
        before = insight.dashboard(c, "48220", date(2026, 8, 26))
        after = insight.dashboard(c, "48220", date(2026, 9, 5))
        self.assertTrue(before["out_of_zone_hot"])
        self.assertEqual(after["out_of_zone_hot"], [])     # 9/4 통영 전역 선포
        self.assertEqual(before["deadlines"][0]["program_id"], "D01")
        self.assertGreater(before["demo_rows"], 0)

    def test_clear_demo(self):
        c = db()
        insight.seed_demo(c, until=date(2026, 8, 20), n_subscribers=3)
        insight.clear_demo(c)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM queries").fetchone()[0], 0)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM subscribers").fetchone()[0], 0)


try:
    from fastapi.testclient import TestClient

    from app.server import app
    HAVE_API = True
except Exception:  # noqa: BLE001
    HAVE_API = False


@unittest.skipUnless(HAVE_API, "fastapi 미설치")
class EligibilityAPI(unittest.TestCase):
    BODY = {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수",
            "extra": {"household_size": 3}, "as_of": "2026-09-05"}

    def setUp(self):
        self.c = TestClient(app)

    def test_key_required(self):
        self.assertEqual(self.c.post("/api/v1/eligibility", json=self.BODY).status_code, 401)
        self.assertEqual(self.c.post("/api/v1/eligibility", json=self.BODY, headers={"X-Api-Key": "wrong"}).status_code, 401)

    def test_result_matches_engine_and_not_stored(self):
        r = self.c.post("/api/v1/eligibility", json=self.BODY, headers={"X-Api-Key": "demo-key-2026"})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertFalse(d["stored"])
        engine = match(Profile("48220", "광도면", "주택", "침수", {"household_size": 3}), EV, date(2026, 9, 5))
        self.assertEqual([x["program_id"] for x in d["results"]], [x.program_id for x in engine])
        self.assertEqual(len(d["kb_version"]), 12)

    def test_outside_area(self):
        b = {**self.BODY, "sigungu_code": "11110"}
        self.assertEqual(self.c.post("/api/v1/eligibility", json=b, headers={"X-Api-Key": "demo-key-2026"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
