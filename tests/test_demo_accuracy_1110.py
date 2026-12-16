"""시연 재난 정확도 보강(11.10.) — 행안부 원문 대조한 2025 추가 선포 지역, 재난별 당시 지원 금액(amount_overrides)."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402

from app.server import app  # noqa: E402
from match import Profile, load_kb, timeline  # noqa: E402

RAIN25, TY20, MAIN = "EV-2025-07-GN-RAIN", "EV-2020-09-TYPHOON", "EV-2026-08-GN-RAIN"
OWNER = {"is_owner": True, "is_tenant": False, "is_resident": True, "household_size": 3}
c = TestClient(app)


def cash(ev, sgg, emd, dmg, as_of, **extra):
    r = c.post("/api/analyze", json={"event_id": ev, "sigungu_code": sgg, "emd": emd, "target": "주택",
                                     "damage_type": dmg, "as_of": as_of, "extra": {**OWNER, **extra}})
    assert r.status_code == 200, r.text
    pl = r.json()["plan"]
    return {i["id"]: i for i in pl["cash"]}, {i["id"]: i for i in pl.get("other", [])}


class Rain2025(unittest.TestCase):
    def test_second_declaration_matches_mois_attachment(self):
        """행안부 8.6. 첨부 표: 경남 진주·의령·하동·함양 전역, 밀양 무안면, 거창 남상·신원면"""
        _, events = load_kb()
        dec2 = events[RAIN25]["declarations"][1]
        self.assertEqual(dec2["verification"]["status"], "verified")
        scope = {s["sigungu_code"]: s["emd"] for s in dec2["scope"]}
        self.assertEqual(scope, {"48170": "*", "48720": "*", "48850": "*", "48870": "*",
                                 "48270": ["무안면"], "48880": ["신원면", "남상면"]})

    def test_new_areas_hit_on_second_declaration(self):
        hit = lambda t: next((p["date"] for p in t if p["this_declaration_hit"]), None)
        tl = lambda sgg, emd: timeline(Profile(sgg, emd, "주택", "침수", OWNER), RAIN25)
        self.assertEqual(hit(tl("48170", "")), "2025-08-06")
        self.assertEqual(hit(tl("48270", "무안면")), "2025-08-06")
        self.assertIsNone(hit(tl("48270", "하남읍")))

    def test_flood_amount_is_2025_decision_not_current(self):
        """침수 700만 원(기본 350만+추가 350만) — 재난지원금은 선포 여부와 관계없이 같음"""
        before, _ = cash(RAIN25, "48170", "", "침수", "2025-07-23")
        self.assertEqual(before["D02"]["amount"], 7_000_000)
        self.assertNotIn("보도 기준", before["D02"]["amount_basis"])   # 행안부 8.18. 첨부 원문 대조(11.10.)

    def test_total_loss_adds_60m(self):
        got, _ = cash(RAIN25, "48270", "무안면", "전파", "2025-08-07", floor_area_m2=70)
        self.assertEqual(got["D02B"]["amount"], 26_100_000 + 60_000_000)


    def test_small_business_doubled_but_not_sme(self):
        """소상공인 500만→1,000만 원 — 중소기업은 현행 단가 그대로"""
        def biz(**ex):
            r = c.post("/api/analyze", json={"event_id": RAIN25, "sigungu_code": "48860", "emd": "산청읍", "target": "사업장",
                                             "damage_type": "침수", "as_of": "2025-07-23", "extra": {"is_business": True, **ex}})
            return {i["id"]: i for i in r.json()["plan"]["cash"]}
        self.assertEqual(biz()["D03"]["amount"], 10_000_000)
        self.assertEqual(biz(is_sme=True)["D03"]["amount"], 6_000_000)


class Typhoon2020(unittest.TestCase):
    def test_2020_flat_amounts(self):
        flood, _ = cash(TY20, "48310", "장평동", "침수", "2020-09-24")
        self.assertEqual(flood["D02"]["amount"], 2_000_000)
        total, _ = cash(TY20, "47940", "울릉읍", "전파", "2020-09-16")
        self.assertEqual(total["D02B"]["amount"], 16_000_000)
        half, _ = cash(TY20, "47110", "", "반파", "2020-09-24")
        self.assertEqual(half["D02B"]["amount"], 8_000_000)

    def test_unknown_2020_rates_are_not_summed(self):
        got, other = cash(TY20, "47940", "울릉읍", "침수", "2020-09-16")
        self.assertNotIn("D05", got)
        self.assertIn("당시 단가 미확인", other["D05"]["amount_basis"])


class DemoGolden(unittest.TestCase):
    def test_demo_golden_sets_pass(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import accuracy
        for fn in ("scenarios_2025.json", "scenarios_2020.json", "scenarios_2025_fire.json"):   # 11.25. 산불 추가
            r = accuracy.run(ROOT / "tests" / "golden" / fn)
            self.assertEqual(r["check_pass"], r["checks"], (fn, [x for x in r["rows"] if not x["ok"]]))


class MainUnchanged(unittest.TestCase):
    def test_main_event_uses_current_rates(self):
        got, _ = cash(MAIN, "48220", "광도면", "침수", "2026-09-05")
        self.assertEqual(got["D02"]["amount"], 3_500_000)
        self.assertNotIn("보도 기준", got["D02"]["amount_basis"])


if __name__ == "__main__":
    unittest.main()
