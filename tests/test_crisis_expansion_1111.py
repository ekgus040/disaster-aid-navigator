"""위기 유형 확장 — 사회재난(2025 영남 산불)·긴급복지지원 (11.11.)

같은 엔진·같은 Layer 1/2 구조로 자연재난이 아닌 위기를 판정하는지,
지정 기간 연장이 신청 기한에 반영되는지, 자연재난 결과에 고용 제도가 섞이지 않는지 확인.
근거: 고용노동부고시 제2026-61호 별표 2, 포항 지정(2025.11.21.~2026.5.20.)·연장(~2026.11.20.) 보도
"""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402
from match import AVAILABLE, NEED_INFO, RECHECK, Profile, changes, load_kb, match, timeline, zone_info  # noqa: E402

PH = "EV-2025-11-PH-EMP"
FIRE = "EV-2025-03-YN-FIRE"
RAIN = "EV-2026-08-GN-RAIN"
SRC = {"title": "시험용 근거", "official": False}


def ids(rs, status=None):
    return {r.program_id for r in rs if status is None or r.status == status}


class WelfareOnDisaster(unittest.TestCase):
    def test_welfare_on_natural_disaster(self):
        p = Profile("48220", "광도면", "주택", "전파", {"needs_housing": True, "low_income_75": True})
        rs = {r.program_id: r for r in match(p, RAIN, date(2026, 9, 5))}
        self.assertEqual(rs["W01"].status, AVAILABLE)
        p = Profile("48220", "광도면", "주택", "전파", {"needs_housing": True, "low_income_75": False})
        self.assertNotIn("W01", ids(match(p, RAIN, date(2026, 9, 5))))



class SocialDisasterFire(unittest.TestCase):
    """2025.3. 영남 대형산불 — 사회재난: 특별재난지역 선포 전에는 지원 없음, 선포되면 생활안정지원·간접지원"""
    P = Profile("47170", "", "주택", "전파", {"is_resident": True, "is_owner": True, "is_tenant": False,
                                              "household_size": 2, "floor_area_m2": 80})

    def test_nothing_before_declaration(self):
        rs = match(self.P, FIRE, date(2025, 3, 25))      # 안동은 3.27. 추가 선포
        self.assertTrue(rs)
        self.assertEqual({r.status for r in rs if r.program_id != "D01"}, {RECHECK})
        self.assertNotEqual(next(r for r in rs if r.program_id == "D01").status, RECHECK)   # 피해 신고는 선포 전에도(11.13.)
        rs = match(self.P, FIRE, date(2025, 3, 28))
        self.assertNotIn(RECHECK, {r.status for r in rs})
        self.assertEqual(next(r for r in rs if r.program_id == "D02B").status, AVAILABLE)

    def test_shared_programs_only(self):
        _, evs = load_kb()
        got = ids(match(self.P, FIRE, date(2025, 3, 28), mvp_only=False))
        self.assertTrue(got <= set(evs[FIRE]["share_programs"]))
        self.assertNotIn("D02", got)                            # 침수 지원 없음
        self.assertFalse(got & {"E01", "E03", "W02", "T01", "L03"})

    def test_press_only_basis_needs_check(self):
        rs = {r.program_id: r for r in match(self.P, FIRE, date(2025, 3, 28))}
        self.assertTrue(rs["D02B"].verified)                    # 사회재난 단가 고시(원문)
        self.assertFalse(rs["S26"].verified)                    # 전기요금 감면은 2025 산불 적용이 보도 기준
        self.assertEqual(rs["S26"].status, NEED_INFO)
        self.assertTrue(rs["S33"].verified)                     # 건보료 경감은 복지부 보도자료 원문(12.12.)

    def test_2025_amounts(self):
        from match import plan
        pl = plan(self.P, FIRE, date(2025, 3, 28), True)
        d02b = next(i for i in pl["cash"] if i["id"] == "D02B")
        self.assertEqual(d02b["amount"], int(87000000 * 0.3) + 60000000)   # 전파 추가 국비 6,000만 원(중대본 2025.5.2.)
        biz = plan(Profile("47170", "", "사업장", "전파", {"is_business": True}), FIRE, date(2025, 3, 28), True)
        self.assertEqual(next(i for i in biz["cash"] if i["id"] == "D03")["amount"], 10000000)
        self.assertTrue(pl["caveats"][0].startswith("사회재난 지원은"))

    def test_api(self):
        from app.server import app
        c = TestClient(app)
        m = c.get("/api/meta", params={"event": FIRE}).json()["event"]
        self.assertEqual((m["crisis"], m["targets"], m["damage_types"]), ("사회재난", None, ["전파", "반파"]))
        r = c.post("/api/analyze", json={"event_id": FIRE, "sigungu_code": "47170", "target": "주택", "damage_type": "전파",
                                         "extra": {}, "as_of": "2025-03-28"})
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertIsNone(d["guide"])
        self.assertTrue(d["zone"]["declared"])
        self.assertEqual([t["label"] for t in d["timeline"]][-1], "특별재난지역 추가 선포(경북 4곳)")


if __name__ == "__main__":
    unittest.main()
