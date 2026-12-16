"""확장성(재난 여러 건)과 피해 기록 사전 접수·현장 조사 순서 (11.10.)"""
import sqlite3
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402

from app import reports  # noqa: E402
from app.server import app  # noqa: E402
from match import AVAILABLE, RECHECK, Profile, match  # noqa: E402

NEW = "EV-2025-07-GN-RAIN"
OWNER = {"is_owner": True, "is_tenant": False, "is_resident": True, "household_size": 2}



# 11.18.: 문자 알림·사전 접수는 기본 꺼짐(개인정보 최소화) — 이 테스트는 켠 상태(COLLECT_PERSONAL=1)의 동작을 확인
_PREV = None


def setUpModule():
    global _PREV
    import os
    _PREV = os.environ.get("COLLECT_PERSONAL")
    os.environ["COLLECT_PERSONAL"] = "1"


def tearDownModule():
    import os
    if _PREV is None:
        os.environ.pop("COLLECT_PERSONAL", None)
    else:
        os.environ["COLLECT_PERSONAL"] = _PREV

class MultiEvent(unittest.TestCase):
    c = TestClient(app)

    def ask(self, sgg, emd, d, **kw):
        return self.c.post("/api/analyze", json={"event_id": NEW, "sigungu_code": sgg, "emd": emd, "target": "주택",
                                                 "damage_type": "침수", "as_of": d, "extra": OWNER, **kw})

    def test_meta_lists_events(self):
        m = self.c.get("/api/meta").json()
        self.assertEqual(m["event"]["id"], "EV-2026-08-GN-RAIN")
        self.assertIn(NEW, [e["id"] for e in m["events"]])
        d = self.c.get(f"/api/meta?event={NEW}").json()
        self.assertTrue(d["event"]["demo"])
        self.assertIn("48880", d["areas"])
        self.assertEqual(d["presets"][0]["date"], "2025-07-23")

    def test_partial_declaration_then_expansion(self):
        """거창 신원면: 우선 선포(7/22) 밖 → 추가 선포(8/6)로 공공요금 감면 새로 해당. 거창읍은 계속 범위 밖"""
        before = {r["program_id"]: r["status"] for r in self.ask("48880", "신원면", "2025-07-23").json()["results"]}
        after = self.ask("48880", "신원면", "2025-08-07").json()
        self.assertEqual(before["S26"], RECHECK)
        self.assertEqual({r["program_id"]: r["status"] for r in after["results"]}["S26"], AVAILABLE)
        self.assertIn("S26", [x["program_id"] for x in after["changes"]])
        self.assertTrue(after["zone"]["declared"])
        out = {r["program_id"]: r["status"] for r in self.ask("48880", "거창읍", "2025-08-07").json()["results"]}
        self.assertEqual(out["S26"], RECHECK)

    def test_layer1_reused_and_event_specific_excluded(self):
        res = match(Profile("48860", "산청읍", "주택", "침수", OWNER), NEW, date(2025, 7, 23))
        ids = {r.program_id for r in res}
        self.assertIn("D02", ids)          # 주택 침수 재난지원금 — 같은 Layer 1
        self.assertNotIn("T01", ids)       # 2026 거제·통영 재난에만 해당하는 국세 조치
        self.assertFalse(ids & {"L01", "L02", "L03", "L04", "T02", "T03"})   # 거제·통영 지자체·국세 직권 연장

    def test_main_event_unchanged_and_isolated(self):
        r = self.c.post("/api/analyze", json={"sigungu_code": "48860", "target": "주택", "damage_type": "침수", "as_of": "2026-08-22"})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.ask("48860", "산청읍", "2025-07-10").status_code, 422)   # 재난 시작 전
        self.assertEqual(self.c.post("/api/analyze", json={"event_id": "X", "sigungu_code": "48860", "target": "주택",
                                                           "damage_type": "침수", "as_of": "2026-08-22"}).status_code, 404)

    def test_demo_event_has_no_subscribe(self):
        r = self.c.post("/api/subscribe", json={"event_id": NEW, "sigungu_code": "48860", "emd": "산청읍", "target": "주택",
                                                "damage_type": "침수", "as_of": "2025-07-23", "phone": "010-1111-2222", "consent": True})
        self.assertEqual(r.status_code, 422)


class Reports(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")

    def row(self, **kw):
        base = {"sigungu_code": "48220", "emd": "광도면", "addr": "x", "target": "주택", "damage_type": "침수",
                "tenure": "세입", "can_stay": True, "needs_help": None, "phone": "01012345678",
                "photos": [{"sha256": "a" * 64, "time_ok": True, "place_ok": True, "flood_hit": True}]}
        base.update(kw)
        reports.submit(self.c, base, date(2026, 8, 25), date(2027, 3, 1))

    def test_tiers_and_order(self):
        self.row()                                   # 자료 갖춤
        self.row(damage_type="반파")                  # 먼저 방문
        self.row(photos=[])                          # 자료 확인 필요
        self.row(photos=[{"sha256": "b" * 64, "time_ok": True, "place_ok": False}])   # 자료 확인 필요
        self.row(photos=[{"sha256": "c" * 64, "time_ok": True, "place_ok": True}])    # 일반(침수 데이터 없음)
        b = reports.board(self.c, "48220", date(2026, 9, 1))
        self.assertEqual([r["tier"] for r in b["rows"]],
                         [reports.FIRST, reports.CHECK, reports.CHECK, reports.NORMAL, reports.READY])
        self.assertEqual(b["rows"][0]["phone"], "010-****-5678")   # 화면에는 가린 번호
        self.assertTrue(all("sha256" not in str(r) for r in b["rows"]))

    def test_as_of_filter_and_purge(self):
        self.row()
        self.assertEqual(reports.board(self.c, "48220", date(2026, 8, 24))["total"], 0)
        self.assertEqual(reports.purge(self.c, date(2027, 3, 1)), 1)

    def test_api_requires_consent_and_main_event(self):
        c = TestClient(app)
        body = {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수", "as_of": "2026-08-22",
                "extra": {"is_owner": False, "is_tenant": True, "is_resident": True}, "addr": "통영시 광도면 죽림5로 00",
                "phone": "010-1234-5678", "consent": True,
                "photos": [{"sha256": "d" * 64, "time_ok": True, "place_ok": None}]}
        self.assertEqual(c.post("/api/report", json={**body, "consent": False}).status_code, 400)
        self.assertEqual(c.post("/api/report", json={**body, "event_id": NEW}).status_code, 422)
        self.assertEqual(c.post("/api/report", json={**body, "photos": [{"sha256": "not-a-hash"}]}).status_code, 422)
        r = c.post("/api/report", json=body)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(c.delete("/api/report/" + r.json()["id"]).json()["deleted"])   # 주민이 바로 삭제

if __name__ == "__main__":
    unittest.main()
