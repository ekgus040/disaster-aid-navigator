"""'도움이 됐나요' 집계 · 산불 농업 지원 · 산불 피해 신고 기한 · 운영자 화면 사회재난(산불) 새 재난 (11.11.)

근거: 농림축산식품부 2025.8.17. 보도자료(기본 단가·보조율), 2025.5.2. 보도(산불 특례 상향, 보도 기준),
경북 피해 신고 기한 2025.4.15.(4.10. 보도, 보도 기준)
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402
from match import AVAILABLE, NEED_INFO, RECHECK, Profile, load_kb, match  # noqa: E402

from app import insight  # noqa: E402

FIRE = "EV-2025-03-YN-FIRE"
RAIN = "EV-2026-08-GN-RAIN"
FARM = {"has_crop_damage": True, "has_livestock_loss": False, "has_farm_facility_damage": True,
        "has_farm_machine_damage": False, "main_livelihood_damaged": True}


class Feedback(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        insight.ensure(self.c)

    def tearDown(self):
        self.c.close()

    def add(self, helpful, reason=None, sgg="48310", ev=RAIN):
        insight.log_feedback(self.c, ev, sgg, "주택", helpful, reason, date(2026, 9, 5))

    def test_rate_hidden_under_k(self):
        for _ in range(3):
            self.add(True)
        s = insight.feedback_summary(self.c, RAIN)
        self.assertEqual((s["responses"], s["helpful"], s["helpful_rate"]), (3, 3, None))

    def test_rate_and_reasons(self):
        for _ in range(4):
            self.add(True)
        for _ in range(5):
            self.add(False, "hard_words")
        self.add(False, "no_match")
        self.add(True, sgg="48220")                       # 다른 시군구는 따로
        s = insight.feedback_summary(self.c, RAIN, "48310")
        self.assertEqual(s["responses"], 10)
        self.assertEqual(s["helpful_rate"], 40)
        self.assertEqual(s["reasons"][0], {"reason": "말이 어려워요", "n": 5})
        self.assertEqual(s["reasons"][1]["n"], f"{insight.K_MIN} 미만")   # 적은 칸은 숫자 비공개
        self.assertEqual(insight.feedback_summary(self.c)["responses"], 11)

    def test_api_validation(self):
        from app.server import app
        c = TestClient(app)
        self.assertEqual(c.post("/api/feedback", json={"event_id": RAIN, "sigungu_code": "11110", "target": "주택",
                                                       "helpful": True}).status_code, 404)
        self.assertEqual(c.post("/api/feedback", json={"event_id": RAIN, "sigungu_code": "48310", "target": "주택",
                                                       "helpful": False, "reason": "자유 문장"}).status_code, 422)


class FireFarm(unittest.TestCase):
    """산불 농업 피해 — 선포 전에는 다시 확인, 선포 뒤에는 농림부 기본 지원 + 산불 특례(보도 기준)"""
    P = Profile("47730", "", "농어업", "해당없음", FARM)    # 의성 3.24. 선포

    def test_before_and_after_declaration(self):
        before = {r.program_id: r for r in match(self.P, FIRE, date(2025, 3, 23))}
        self.assertTrue({"A01", "A03"} <= set(before))
        self.assertEqual({r.status for p, r in before.items() if p != "D01"}, {RECHECK})
        after = {r.program_id: r for r in match(self.P, FIRE, date(2025, 3, 25))}
        self.assertIn(after["A01"].status, (AVAILABLE, NEED_INFO))
        self.assertNotIn("A02", after)                     # 가축 피해 없음
        self.assertNotIn("A04", after)                     # 농기계 피해 없음
        self.assertIsNone(after["A01"].update)                 # 5.2. 특례는 3/25 기준에선 아직 발표 전(11.13.)
        later = {r.program_id: r for r in match(self.P, FIRE, date(2025, 5, 3))}
        self.assertIn("농식품부", later["A01"].update or "")   # 5.2. 뒤에는 농식품부 원문 특례 표시
        self.assertFalse({"D02B", "D02"} & set(after))     # 주택 지원은 섞이지 않음

    def test_farm_programs_not_on_employment(self):
        programs, _ = load_kb()
        for pid in ("A01", "A02", "A03", "A04", "A05"):
            self.assertEqual(programs[pid]["eligibility"]["targets"], ["농어업"])
            self.assertNotIn("고용위기", programs[pid]["crisis"])


class FireReportDeadline(unittest.TestCase):
    def test_gyeongbuk_deadline_after_notice(self):
        p = Profile("47170", "", "주택", "전파", {"is_resident": True, "is_owner": True, "is_tenant": False,
                                                  "household_size": 2, "floor_area_m2": 80})
        rs = {r.program_id: r for r in match(p, FIRE, date(2025, 4, 11))}
        self.assertEqual(rs["D01"].deadline, "2025-04-15")
        p2 = Profile("48860", "", "주택", "전파", p.extra)  # 경남 산청은 이 공고 대상 아님
        rs2 = {r.program_id: r for r in match(p2, FIRE, date(2025, 4, 11))}
        self.assertNotEqual(rs2["D01"].deadline, "2025-04-15")


class FireSpecialAct(unittest.TestCase):
    """산불 특별법 피해구제 신청(2026.1.29.~2027.1.28., 보도) — 영남 산불 8개 시·군에서만, 시행 전에는 안 보임"""
    EX = {"is_resident": True, "is_owner": True, "is_tenant": False, "household_size": 2, "floor_area_m2": 80}

    def test_only_after_enforcement(self):
        p = Profile("47170", "", "주택", "전파", self.EX)
        self.assertNotIn("F01", {r.program_id for r in match(p, FIRE, date(2025, 4, 11))})
        f = {r.program_id: r for r in match(p, FIRE, date(2026, 11, 11))}["F01"]
        # 11.21. 법제처 시행령 제12조⑪ 원문으로 확인 → 보도 기준(추가 확인)에서 '현재 확인 가능'으로
        self.assertEqual((f.status, f.deadline), ("현재 확인 가능", "2027-01-28"))

    def test_not_in_other_events(self):
        p = Profile("48310", "", "주택", "침수", self.EX)
        self.assertNotIn("F01", {r.program_id for r in match(p, RAIN, date(2026, 9, 5))})


class AdminNewFireEvent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False).name
        os.unlink(self.tmp)
        self.env = {k: os.environ.get(k) for k in ("LAYER2_EDITS", "ALLOW_OPEN_ADMIN", "ADMIN_TOKEN")}
        os.environ.update(LAYER2_EDITS=self.tmp, ALLOW_OPEN_ADMIN="1")
        os.environ.pop("ADMIN_TOKEN", None)
        from app.server import app
        self.c = TestClient(app)

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if os.path.exists(self.tmp):
            os.unlink(self.tmp)

    def post(self, path, **body):
        return self.c.post(path, json=body)

    def analyze(self, eid, as_of, target="주택", dmg="전파", extra=None):
        r = self.post("/api/analyze", event_id=eid, sigungu_code="42150", emd="", target=target, damage_type=dmg,
                      as_of=as_of, extra=extra or {"is_resident": True, "is_owner": True, "is_tenant": False,
                                                   "household_size": 2, "floor_area_m2": 80})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_social_disaster_event_from_admin(self):
        self.assertIn("산불", self.c.get("/api/admin/layer2").json()["hazards"])
        ev = {"name": "시험용 강릉 산불", "hazard": "산불", "start": "2023-04-11", "end": "2023-04-11",
              "areas": [{"sigungu_code": "42150", "sigungu": "강릉시", "emd": []}]}
        r = self.post("/api/admin/layer2/apply", kind="event", data=ev, approver="시험")
        self.assertEqual(r.status_code, 200, r.text)
        eid = r.json()["event_id"]
        meta = self.c.get(f"/api/meta?event={eid}").json()
        self.assertEqual(meta["event"]["crisis"], "사회재난")
        self.assertTrue(meta["event"]["zone_required"])
        self.assertIn("농어업", [t["v"] for t in meta["event"]["extra_targets"]])
        before = self.analyze(eid, "2023-04-12")
        self.assertEqual({x["status"] for x in before["results"] if x["program_id"] != "D01"}, {RECHECK})   # 선포 전에는 지원 없음
        self.assertIn("D01", [x["program_id"] for x in before["results"] if x["status"] != RECHECK])   # 피해 신고는 선포 전에도
        self.assertNotIn("D02", [x["program_id"] for x in before["results"]])   # 침수 지원 섞이지 않음
        dec = {"date": "2023-04-14", "type": "특별재난지역 선포", "scope": [{"sigungu_code": "42150", "emd": "*"}],
               "source": {"title": "시험용 선포 보도", "official": False}}
        pv = self.post("/api/admin/layer2/preview", kind="declaration", event_id=eid, data=dec)
        self.assertEqual(pv.status_code, 200, pv.text)
        self.assertEqual(self.post("/api/admin/layer2/apply", kind="declaration", event_id=eid, data=dec,
                                   approver="시험").status_code, 200)
        after = {x["program_id"]: x for x in self.analyze(eid, "2023-04-15")["results"]}
        self.assertEqual(after["D02B"]["status"], AVAILABLE)
        self.assertFalse(set(after) & {"T01", "T02", "L01", "L03"})   # 거제·통영 전용 조치 제외
        farm = {x["program_id"] for x in self.analyze(eid, "2023-04-15", "농어업", "해당없음", FARM)["results"]}
        self.assertIn("A01", farm)
        self.assertNotIn("F01", farm)   # 영남 산불 특별법은 새 재난에 안 붙음
        presets = self.c.get(f"/api/meta?event={eid}").json()["presets"]   # 선포 날짜로 기준일 버튼 자동 생성
        self.assertEqual([p["date"] for p in presets[:2]], ["2023-04-13", "2023-04-15"])


if __name__ == "__main__":
    unittest.main()
