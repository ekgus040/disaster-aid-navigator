"""2026-10-28 AI 페르소나 시뮬레이션 평가(n=20)에서 발견한 문제의 회귀 테스트."""
import json
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))

from ai.intake import household, parse  # noqa: E402
from match import AVAILABLE, NEED_INFO, Profile, load_kb, match, zone_info  # noqa: E402

EV = "EV-2026-08-GN-RAIN"
AREAS = json.loads((ROOT / "kb" / "events.json").read_text(encoding="utf-8"))["events"][0]["areas"]


def slots(text):
    return {k: v["value"] for k, v in parse(text, AREAS)["slots"].items()}


class HouseholdNumerals(unittest.TestCase):
    """한글 수사 가족 수 — 13명 중 4명만 추출되던 문제"""

    def test_cases(self):
        cases = {
            "아이 하나 있고 세 식구예요.": 3,
            "영감 할멈 둘이 사는 내 집이다.": 2,
            "고등학생 아들 포함 네 식구예요.": 4,
            "아기 있어요 세 명.": 3,
            "저랑 아내, 딸 셋이에요.": 3,
            "남편이랑 둘이 살아요.": 2,
            "내 집이고 셋이 살아요.": 3,
            "내 집이고 식구는 셋.": 3,
            "가족은 세 명이에요": 3,
            "혼자 사는 할매라": 1,
            "원룸 자취하는 대학생인데": 1,
            "3인 가구예요": 3,
        }
        for text, n in cases.items():
            with self.subTest(text=text):
                self.assertEqual((household(text) or {}).get("value"), n)

    def test_not_family(self):
        self.assertIsNone(household("직원 2명인 작은 가게예요."))
        self.assertIsNone(household("원룸 건물 하나 세 주고 있는데"))


class OutOfScope(unittest.TestCase):
    """농업·차량 피해를 '주택 침수'로 채우던 문제"""

    def test_greenhouse(self):
        r = parse("연초면에서 하우스 농사 짓는데 비닐하우스가 다 잠겨서 작물 다 버렸어요. 집은 괜찮아요.", AREAS)
        self.assertNotIn("target", r["slots"])
        self.assertEqual(r["scope"], ["농업"])
        self.assertTrue(r["scope_notes"])

    def test_car(self):
        r = parse("수양동 사는데 지하주차장에 세워둔 차가 완전히 잠겼어요. 집은 고층이라 괜찮아요.", AREAS)
        self.assertNotIn("target", r["slots"])
        self.assertEqual(r["scope"], ["차량"])

    def test_house_and_car(self):
        r = parse("고현동인데 집도 잠기고 차도 잠겼어요", AREAS)
        self.assertEqual(r["slots"]["target"]["value"], "주택")
        self.assertEqual(r["scope"], ["차량"])

    def test_business_ignores_home_tenure(self):
        s = slots("무전동에서 카페 하는데 매장이 침수돼서 장비가 다 망가졌어요. 집은 세 들어 사는데 괜찮아요.")
        self.assertEqual(s["target"], "사업장")
        self.assertNotIn("tenure", s)


class SlotRules(unittest.TestCase):
    def test_damage_and_tenure_phrases(self):
        s = slots("나 능포동 살아요. 집에 물 많이 들어왔어요. 남편 집이에요. 아기 있어요 세 명.")
        self.assertEqual((s["damage_type"], s["tenure"], s["household_size"]), ("침수", "own_live", 3))
        s = slots("광도면 빌라 반지하 월세 살아요. 방에 물이 허리까지 찼어요. 저랑 아내, 딸 셋이에요.")
        self.assertEqual((s["damage_type"], s["tenure"], s["household_size"]), ("침수", "tenant", 3))
        self.assertEqual(slots("도산면 원룸 자취하는 대학생인데 방 침수됐어요 ㅠ 월세예요")["target"], "주택")
        self.assertEqual(slots("하청면에 원룸 건물 하나 세 주고 있는데 1층이 물에 잠겼어요.")["tenure"], "own_away")

    def test_legal_dong(self):
        r = parse("통영 도남동 혼자 살아요. 월세방에 물 찼어요.", AREAS)
        self.assertEqual(r["slots"]["emd"]["value"], "봉평동")
        self.assertEqual(r["legal_emd"], {"legal": "도남동", "admin": "봉평동"})


class ResidentOnly(unittest.TestCase):
    """실거주 아님(임대인 등)인데 장기구호비·공공요금 감면이 '확인 가능'으로 나오던 문제"""

    def test_non_resident_excluded(self):
        p = Profile("48310", "하청면", "주택", "침수", {"is_owner": True, "is_tenant": False, "is_resident": False})
        ids = {r.program_id for r in match(p, EV, date(2026, 8, 22), mvp_only=True)}
        for pid in ("D02", "D05", "G06", "G15", "S26", "S27", "S29", "S32", "S33"):
            self.assertNotIn(pid, ids)
        self.assertIn("D01", ids)  # 피해 신고 자체는 소유자도 해당

    def test_unknown_resident_still_shown(self):
        ids = {r.program_id for r in match(Profile("48310", "고현동", "주택", "침수"), EV, date(2026, 8, 22), mvp_only=True)}
        self.assertTrue({"D05", "S26"} <= ids)

    def test_business_unaffected(self):
        ids = {r.program_id for r in match(Profile("48310", "장평동", "사업장", "침수", {"is_business": True}), EV,
                                           date(2026, 8, 22), mvp_only=True)}
        self.assertIn("S26", ids)


class ZoneAndStatus(unittest.TestCase):
    def test_zone_banner(self):
        _, events = load_kb()
        ev = events[EV]
        self.assertFalse(zone_info(ev, "48220", "광도면", date(2026, 8, 22))["declared"])
        z = zone_info(ev, "48220", "광도면", date(2026, 9, 5))
        self.assertTrue(z["declared"])
        self.assertEqual(z["date"], "2026-09-04")
        self.assertEqual(zone_info(ev, "48310", "고현동", date(2026, 8, 22))["date"], "2026-08-21")
        self.assertFalse(zone_info(ev, "48220", "", date(2026, 8, 22))["emd_known"])

    def test_unverified_needs_check(self):
        """원문 대조 전 지원은 '추가 확인 필요' — L03은 11.21. 통영시 보도자료·조례로 원문 확인(66/66)이라 이제 '확인 가능'.
        원문 대조 전 → 추가 확인 필요 규칙은 산불 시연 S33(보도 기준)으로 test_crisis_expansion_1111에서 계속 확인"""
        p = Profile("48220", "광도면", "주택", "침수", {"is_resident": True, "tongyeong_resident_0415": True})
        r = {x.program_id: x for x in match(p, EV, date(2026, 9, 5), mvp_only=True)}
        self.assertTrue(r["L03"].verified)
        self.assertEqual(r["L03"].status, AVAILABLE)
        self.assertEqual(r["D02"].status, AVAILABLE)


if __name__ == "__main__":
    unittest.main()


class AreaEndpoint(unittest.TestCase):
    """범위 밖 피해(농업·차량)에도 선포 여부·피해 신고 기한을 안내"""

    def test_area(self):
        try:
            from fastapi.testclient import TestClient
            from app.server import app
        except ImportError:
            self.skipTest("fastapi 미설치")
        c = TestClient(app)
        d = c.get("/api/area", params={"sigungu_code": "48310", "emd": "연초면", "as_of": "2026-08-22"}).json()
        self.assertTrue(d["zone"]["declared"])
        self.assertEqual(d["report_deadline"], {"date": "2026-08-28", "d_day": 6, "verified": True, "note": None})
        d2 = c.get("/api/area", params={"sigungu_code": "48310", "emd": "연초면", "as_of": "2026-08-26"}).json()
        self.assertEqual(d2["report_deadline"]["date"], "2026-09-04")
        self.assertTrue(d2["report_deadline"]["verified"])    # 거제 연장은 거제시 공고 원문으로 확인(11.1.)
        d = c.get("/api/area", params={"sigungu_code": "48220", "emd": "광도면", "as_of": "2026-08-22"}).json()
        self.assertFalse(d["zone"]["declared"])
        self.assertEqual(c.get("/api/area", params={"sigungu_code": "11110", "as_of": "2026-08-22"}).status_code, 404)
        a = c.post("/api/analyze", json={"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수",
                                         "extra": {}, "as_of": "2026-09-05"}).json()
        self.assertEqual(a["zone"]["date"], "2026-09-04")


class ReviewFixes(unittest.TestCase):
    """10.28. 코드 리뷰에서 찾은 버그 회귀 테스트"""

    def test_intake_false_positives(self):
        self.assertEqual(parse("통영 봉평동 1층이 물이 차 잠겼어요", AREAS)["scope"], [])          # '차다'를 차량으로 오인
        self.assertEqual(parse("논의 끝에 신고하려고요 고현동 집이 잠겼어요", AREAS)["scope"], [])  # '논의'를 논으로 오인
        self.assertEqual(parse("연초면 논에 물이 들어 벼가 다 쓰러졌어요", AREAS)["scope"], ["농업"])
        self.assertEqual(parse("우리 차가 떠내려갔어요", AREAS)["scope"], ["차량"])
        s = slots("거제에 사는데 해당동네 전체가 잠겼어요")                                        # '해당동'의 '당동' 오인
        self.assertEqual(s.get("sigungu_code"), "48310")
        self.assertNotIn("emd", s)

    def test_negation_scope(self):
        self.assertEqual(slots("집은 침수, 가족은 무사해요 고현동")["target"], "주택")
        self.assertEqual(slots("집은 다 잠겼는데 차는 괜찮아요 고현동")["target"], "주택")
        self.assertNotIn("target", slots("수양동 지하주차장 차가 잠겼어요. 집은 고층이라 괜찮아요."))

    def test_high_schoolers(self):
        self.assertEqual(slots("고등학생은 없어요 고현동 집 침수")["high_schoolers"], 0)
        self.assertEqual(slots("고등학생 아이 두 명 있어요")["high_schoolers"], 2)

    def test_sme_amount_and_expired_total(self):
        from match import plan
        sme = plan(Profile("48310", "고현동", "사업장", "침수", {"is_business": True, "is_sme": True}), EV, date(2026, 9, 5))
        self.assertEqual(next(i for i in sme["cash"] if i["id"] == "D03")["amount"], 6_000_000)
        p = Profile("48220", "광도면", "주택", "침수", {"is_resident": True, "tongyeong_resident_0415": True, "household_size": 3})
        before, after = plan(p, EV, date(2026, 10, 20)), plan(p, EV, date(2026, 11, 5))   # L03 마감 10/30
        self.assertFalse(next(i for i in before["cash"] if i["id"] == "L03")["expired"])
        self.assertTrue(next(i for i in after["cash"] if i["id"] == "L03")["expired"])
        self.assertEqual(before["cash_total_if_eligible"] - after["cash_total_if_eligible"], 1_050_000)

    def test_zone_without_emd(self):
        _, events = load_kb()
        self.assertTrue(zone_info(events[EV], "48310", "", date(2026, 8, 22))["declared"])        # 거제 전역 선포
        self.assertTrue(zone_info(events[EV], "48310", "", date(2026, 8, 22))["whole_sigungu"])
        self.assertFalse(zone_info(events[EV], "48220", "", date(2026, 8, 22))["declared"])       # 통영은 동을 알아야 판단

    def test_api_validation(self):
        try:
            from fastapi.testclient import TestClient
            from app.server import app
        except ImportError:
            self.skipTest("fastapi 미설치")
        c = TestClient(app)
        base = {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "반파", "as_of": "2026-09-05"}
        self.assertEqual(c.post("/api/analyze", json={**base, "extra": {"household_size": "3"}}).status_code, 422)
        self.assertEqual(c.post("/api/analyze", json={**base, "extra": {"household_size": -3}}).status_code, 422)
        self.assertEqual(c.post("/api/analyze", json={**base, "extra": {"is_tenant": "false"}}).status_code, 422)
        ok = c.post("/api/analyze", json={**base, "extra": {"is_tenant": False, "household_size": 3}})
        self.assertEqual(ok.status_code, 200)
        self.assertNotIn("D04", {r["program_id"] for r in ok.json()["results"]})                 # 세입자 아님 → 세입자 보조 제외
        d = c.post("/api/analyze", json={**base, "emd": "도남동", "as_of": "2026-08-22", "extra": {}}).json()  # 법정동 → 봉평동
        self.assertTrue(d["zone"]["declared"])
        self.assertEqual(c.post("/api/analyze", json={**base, "emd": "없는동", "extra": {}}).status_code, 422)

    def test_riskzone_empty_response_not_cached(self):
        import tempfile
        from engine import riskzone

        class Empty(riskzone.RiskZoneClient):
            def __init__(self):
                self.key = "K"

            def page(self, no, size=1000):
                return {"header": {"resultCode": "30", "resultMsg": "SERVICE KEY IS NOT REGISTERED"}}

        old = riskzone.CACHE
        with tempfile.TemporaryDirectory() as d:
            riskzone.CACHE = Path(d) / "rz.json"
            try:
                out = riskzone.load(date(2026, 10, 28), client=Empty())
                self.assertFalse(out["available"])
                self.assertFalse(riskzone.CACHE.exists())
            finally:
                riskzone.CACHE = old


class GeojeDisasterReply(unittest.TestCase):
    """거제시 재난대응과 회신(10.28.) 반영 — 제외 대상·접수처·민박·서류 안내"""

    def test_intake_notes(self):
        n = parse("산양읍 우리 집 담벼락이랑 방 한쪽이 무너졌어요", AREAS)["notes"]
        self.assertTrue(any("재난지원금 제외" in x for x in n))
        n = parse("정량동 축대가 무너지면서 집이 반파됐어요", AREAS)["notes"]
        self.assertTrue(any("대피" in x for x in n))
        r = parse("남부면에서 농어촌민박 하는데 객실이 다 잠겼어요", AREAS)
        self.assertEqual(r["slots"]["target"]["value"], "주택")
        self.assertTrue(any("농어촌민박" in x for x in r["notes"]))
        self.assertEqual(parse("고현동 집 침수", AREAS)["notes"], [])
        self.assertIn("자치행정팀", parse("연초면 논에 물이 들어 벼가 다 쓰러졌어요", AREAS)["scope_notes"][0])

    def test_guide_documents(self):
        from guide import guide
        biz = " ".join(d["doc"] for d in guide(Profile("48310", "고현동", "사업장", "침수", {"is_business": True}), EV, date(2026, 8, 22))["documents"])
        self.assertIn("소상공인 확인서", biz)
        house = guide(Profile("48310", "고현동", "주택", "침수"), EV, date(2026, 8, 22))
        self.assertIn("지번·연면적", " ".join(d["doc"] for d in house["documents"]))
        self.assertIn("NDMS", next(s for s in house["steps"] if s["id"] == "S3")["detail"])
        self.assertTrue(any("제외 대상" in x for x in house["photos"]["common"]))


class GeojeAdminDong(unittest.TestCase):
    """거제 법정동→행정동 공식 표(거제시 누리집, 10.30.) — 임시주거시설·주소 분류"""

    def test_shelter_emd(self):
        from engine.shelter import normalize
        row = lambda adr: {"ARCD": "4831000000", "VT_ACMDFCLTY_NM": "예시", "RN_DTL_ADRES": adr, "VT_ACMD_PSBL_NMPR": "10"}
        self.assertEqual(normalize(row("경상남도 거제시 중곡로 27(고현동)996"))["emd"], "고현동")
        self.assertEqual(normalize(row("경상남도 거제시 거제중앙로 1548(문동동)601"))["emd"], "상문동")
        self.assertEqual(normalize(row("경상남도 거제시 상동5길 75-41 (상동동)54"))["emd"], "상문동")
        self.assertIsNone(normalize(row("경상남도 거제시 거제대로 3699(옥포동)242"))["emd"])   # 옥포1·2동에 걸침
        self.assertEqual(normalize(row("경상남도 거제시 일운면 지세포로 747"))["emd"], "일운면")

    def test_address_and_intake(self):
        from engine.address import resolve
        a = resolve({"admCd": "4831012500", "emdNm": "문동동", "roadAddr": "경상남도 거제시 예시로 1"})
        self.assertEqual(a["emd"], "상문동")
        b = resolve({"admCd": "4831011300", "emdNm": "옥포동", "roadAddr": "경상남도 거제시 예시로 2"})
        self.assertIsNone(b["emd"])
        self.assertIn("옥포1동", b["needs_check"])
        s = slots("거제 문동동 사는데 집이 잠겼어요")
        self.assertEqual((s.get("sigungu_code"), s.get("emd")), ("48310", "상문동"))


class TongyeongTaxReply(unittest.TestCase):
    """통영시 세무 부서 회신(10.30.) — 재산세 감면 방식·주민세 기한 직권 연장은 통영 주민에게만 덧붙임"""

    def test_area_limits(self):
        from match import limits_for, plan
        programs, _ = load_kb()
        g04 = programs["G04"]
        ty = " ".join(limits_for(g04, "48220"))
        self.assertIn("시의회 의결(2026.10.12.)", ty)
        self.assertIn("최소납부 미적용", ty)
        self.assertIn("주민세", ty)
        self.assertNotIn("시의회", " ".join(limits_for(g04, "48310")))
        self.assertEqual(len(limits_for(g04, "48310")), len(g04["limits"]))
        p = plan(Profile("48220", "광도면", "주택", "침수", {}), "EV-2026-08-GN-RAIN", date(2026, 9, 5), mvp_only=True)
        g = next(i for i in p["other"] + p["cash"] if i["id"] == "G04")
        self.assertTrue(any("시의회 의결" in x for x in g["limits"]))

    def test_api_view(self):
        try:
            from fastapi.testclient import TestClient
            from app.server import app
        except ImportError:
            self.skipTest("fastapi 미설치")
        c = TestClient(app)
        for code, emd, want in (("48220", "광도면", True), ("48310", "고현동", False)):
            a = c.post("/api/analyze", json={"sigungu_code": code, "emd": emd, "target": "주택", "damage_type": "침수",
                                             "extra": {}, "as_of": "2026-09-05"}).json()
            g = next(r for r in a["results"] if r["program_id"] == "G04")
            self.assertEqual(any("통영시 재산세" in x for x in g["program"]["limits"]), want)
