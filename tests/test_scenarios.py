"""핵심 시나리오 회귀 테스트: python3 -m unittest discover -s tests"""
import sys, unittest
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))  # match, address
from match import Profile, match, changes, plan, compare, AVAILABLE, NEED_INFO, RECHECK  # noqa: E402
import match as engine  # noqa: E402

EV = "EV-2026-08-GN-RAIN"


def st(p, d):
    return {r.program_id: r for r in match(p, EV, date.fromisoformat(d))}


class Scenarios(unittest.TestCase):
    def test_gwangdo_before_expansion(self):
        """통영 광도면: 8/21 1차 선포 범위 밖 → 특별재난 전용 지원은 재확인 대상"""
        r = st(Profile("48220", "광도면", "주택", "침수", {"is_resident": True}), "2026-08-22")
        self.assertEqual(r["S33"].status, RECHECK)
        self.assertEqual(r["D02"].status, AVAILABLE)

    def test_gwangdo_after_expansion_notifies(self):
        """9/4 통영 전역 확대 → 건강보험료·전기요금 등 새로 해당 알림"""
        p = Profile("48220", "광도면", "주택", "침수", {"is_resident": True})
        r = st(p, "2026-09-05")
        self.assertEqual(r["S33"].status, AVAILABLE)
        new = {n["program_id"] for n in changes(p, EV, date(2026, 8, 22), date(2026, 9, 5))
               if n["type"] == "새로 해당되는 지원"}
        self.assertTrue({"S26", "S27", "S29", "S32", "S33"} <= new)

    def test_sanyang_in_first_declaration(self):
        r = st(Profile("48220", "산양읍", "주택", "침수", {"is_resident": True}), "2026-08-22")
        self.assertEqual(r["S33"].status, AVAILABLE)

    def test_geoje_deadline_extension(self):
        """거제 피해신고 기한 8/28 → 8/25 연장 공고 후 9/4"""
        p = Profile("48310", "고현동", "주택", "침수")
        self.assertEqual(st(p, "2026-08-22")["D01"].deadline, "2026-08-28")
        self.assertEqual(st(p, "2026-08-26")["D01"].deadline, "2026-09-04")

    def test_missing_precise_condition(self):
        r = st(Profile("48310", "고현동", "주택", "침수"), "2026-08-22")
        self.assertEqual(r["D02"].status, NEED_INFO)

    def test_business_excluded_for_house(self):
        r = st(Profile("48310", "고현동", "주택", "침수"), "2026-08-22")
        self.assertNotIn("D03", r)
        r2 = st(Profile("48310", "고현동", "사업장", "침수", {"is_business": False}), "2026-08-22")
        self.assertNotIn("D03", r2)

    def test_mvp_subset(self):
        r = match(Profile("48220", "광도면", "주택", "침수"), EV, date(2026, 9, 5), mvp_only=True)
        self.assertTrue(all(x.program_id not in ("S37", "G18") for x in r))

    def test_farmland_programs_excluded_for_house(self):
        r = st(Profile("48220", "광도면", "주택", "침수"), "2026-09-05")
        self.assertNotIn("G12", r)
        self.assertNotIn("S35", r)  # 전파·유실만

    def test_owner_vs_tenant_full_loss(self):
        """전파: 소유자 → 복구비(D02B), 세입자 → 세입자 보조(D04)"""
        own = st(Profile("48310", "고현동", "주택", "전파", {"is_owner": True, "is_tenant": False}), "2026-08-22")
        self.assertEqual(own["D02B"].status, AVAILABLE)
        self.assertNotIn("D04", own)
        ten = st(Profile("48310", "고현동", "주택", "전파", {"is_owner": False, "is_tenant": True}), "2026-08-22")
        self.assertEqual(ten["D04"].status, AVAILABLE)
        self.assertNotIn("D02B", ten)
        self.assertNotIn("D02", ten)  # 침수 지원금은 침수 피해만

    def test_outside_event_area(self):
        self.assertEqual(match(Profile("11110", "청운효자동", "주택", "침수"), EV, date(2026, 9, 5)), [])


class Combination(unittest.TestCase):
    """멘토 피드백: 중복 수급·최대 수혜 조합, 지자체 지원(주소 기준)"""

    def test_gwangdo_cash_total(self):
        pl = plan(Profile("48220", "광도면", "주택", "침수", {"is_resident": True, "household_size": 2}),
                  EV, date(2026, 9, 5), mvp_only=True)
        amounts = {i["id"]: i["amount"] for i in pl["cash"]}
        self.assertEqual(amounts["D02"], 3_500_000)
        self.assertEqual(amounts["D05"], 140_000)
        self.assertEqual(pl["cash_total_confirmed"], 3_640_000)  # 민생지원금(L03)은 주소 기준일 미입력 → 조건부

    def test_tongyeong_local_cash_deadline(self):
        """통영 시 자체 지원(L03): 통영 주소만, 10/30 마감 D-day"""
        p = Profile("48220", "광도면", "주택", "침수", {"is_resident": True, "household_size": 2, "tongyeong_resident_0415": True})
        r = st(p, "2026-10-20")
        self.assertEqual(r["L03"].deadline, "2026-10-30")
        self.assertEqual(r["L03"].d_day, 10)
        self.assertNotIn("L03", st(Profile("48310", "고현동", "주택", "침수"), "2026-10-20"))
        pl = plan(p, EV, date(2026, 10, 20))
        self.assertEqual(next(i for i in pl["cash"] if i["id"] == "L03")["amount"], 700_000)

    def test_part_of_not_double_counted(self):
        pl = plan(Profile("48310", "고현동", "주택", "전파", {"is_owner": True, "is_tenant": False}), EV, date(2026, 9, 5))
        merged = {m["id"]: m["into"] for m in pl["merged"]}
        self.assertEqual(merged.get("G08A"), "D02B")   # 융자는 복구비 구성요소
        self.assertEqual(merged.get("L01"), "G04")     # 거제 재산세 감면은 지방세 지원 세부
        ids = {i["id"] for i in pl["cash"] + pl["other"]}
        self.assertNotIn("G08A", ids)

    def test_local_support_by_address(self):
        """거제시 지방세 세부 조치는 거제 주소에만"""
        geoje = st(Profile("48310", "고현동", "주택", "전파", {"is_owner": True}), "2026-09-05")
        ty = st(Profile("48220", "광도면", "주택", "전파", {"is_owner": True}), "2026-09-05")
        self.assertIn("L01", geoje)
        self.assertNotIn("L01", ty)
        self.assertEqual(geoje["L01"].issuer, "지자체")

    def test_geoje_local_tax_official(self):
        """거제시 공문(세무과-14228)·조례로 확인한 지방세 감면: 원문 확인, 선포 지역 조건, 자동차세 서류 안내"""
        import guide as pg
        p = Profile("48310", "고현동", "주택", "전파", {"is_owner": True, "vehicle_scrapped": True})
        r = st(p, "2026-09-05")
        self.assertTrue(r["L01"].verified and r["L02"].verified)
        self.assertEqual(r["L02"].status, AVAILABLE)
        self.assertEqual(st(p, "2026-08-19")["L01"].status, RECHECK)   # 8/21 선포 전에는 재확인 대상
        docs = " ".join(d["doc"] for d in pg.guide(p, EV, date(2026, 9, 5), mvp_only=False)["documents"])
        self.assertIn("전부손해증명서", docs)
        self.assertIn("3개월", docs)

    def test_requires_prerequisite(self):
        """건강보험료 경감(S33)은 재난지원금 수급자 또는 소상공인만"""
        # 재난지원금 대상이 아닌 피해(파손) → 선행 조건 미충족으로 빠짐
        no_prereq = plan(Profile("48220", "광도면", "주택", "파손", {"is_resident": True}), EV, date(2026, 9, 5))
        self.assertIn("S33", {b["id"] for b in no_prereq["blocked"]})
        # 실거주 아님 → 아예 판정 결과에서 제외(10.28. 페르소나 평가 반영)
        away = plan(Profile("48220", "광도면", "주택", "침수", {"is_resident": False}), EV, date(2026, 9, 5))
        self.assertNotIn("S33", {i["id"] for i in away["cash"] + away["other"]})
        pending = plan(Profile("48220", "광도면", "주택", "침수"), EV, date(2026, 9, 5))
        s33 = next(i for i in pending["other"] if i["id"] == "S33")
        self.assertIsNotNone(s33["conditional"])

    def test_house_rebuild_amount(self):
        pl = plan(Profile("48310", "고현동", "주택", "전파", {"is_owner": True, "floor_area_m2": 75}), EV, date(2026, 9, 5))
        d02b = next(i for i in pl["cash"] if i["id"] == "D02B")
        self.assertEqual(d02b["amount"], 26_100_000)  # 66~82㎡ 전파 8,700만 × 30%

    def test_verified_override_shown(self):
        """중기부 10/6 재해특례(공식 확인)가 소상공인 재해자금 결과에 반영"""
        r = st(Profile("48220", "광도면", "사업장", "침수", {"is_business": True}), "2026-10-20")
        self.assertIn("3억", r["G08D"].update)

    def test_nts_direct_extensions(self):
        """국세청 직권 연장: 사업자에게만, 국세 세정지원(G03) 세부로 묶임"""
        biz = st(Profile("48220", "광도면", "사업장", "침수", {"is_business": True, "is_sme_corp": True}), "2026-10-20")
        self.assertEqual(biz["T02"].deadline, "2026-12-28")
        self.assertEqual(biz["T03"].deadline, "2026-11-02")
        self.assertNotIn("T02", st(Profile("48220", "광도면", "주택", "침수"), "2026-10-20"))
        pl = plan(Profile("48220", "광도면", "사업장", "침수", {"is_business": True}), EV, date(2026, 10, 20))
        self.assertEqual({m["id"]: m["into"] for m in pl["merged"]}.get("T02"), "G03")

    def test_exclusive_picks_larger(self):
        """택일 규칙: 기준 금액이 큰 쪽 추천 (규칙 엔진 동작 확인용 가상 관계)"""
        orig = engine.load_kb
        def patched():
            progs, evs = orig()
            progs["D05"] = dict(progs["D05"], relations=[{"type": "exclusive", "with": ["D02"], "note": "테스트용"}])
            return progs, evs
        engine.load_kb = patched
        try:
            pl = plan(Profile("48220", "광도면", "주택", "침수", {"is_resident": True, "household_size": 2}),
                      EV, date(2026, 9, 5))
        finally:
            engine.load_kb = orig
        self.assertEqual(pl["choices"][0]["pick"], "D02")
        self.assertNotIn("D05", {i["id"] for i in pl["cash"]})


class Address(unittest.TestCase):
    """도로명주소 API 결과(법정동) → 행정동 변환. API 응답은 2026-10-20 실조회 형식의 고정 샘플"""

    @classmethod
    def setUpClass(cls):
        import json as _j
        from address import resolve
        cls.rows = {r["emdNm"] + r["lnbrMnnm"]: resolve(r)
                    for r in _j.loads((Path(__file__).parent / "fixtures" / "juso_rows.json").read_text(encoding="utf-8"))}

    def test_myeon_passthrough(self):
        self.assertEqual(self.rows["광도면1570"]["emd"], "광도면")
        self.assertEqual(self.rows["광도면1570"]["sigungu_code"], "48220")

    def test_legal_to_admin_donam(self):
        """법정동 도남동 = 행정동 봉평동 → 8/21 1차 선포 범위에 포함"""
        a = self.rows["도남동660"]
        self.assertEqual(a["emd"], "봉평동")
        r = st(Profile(a["sigungu_code"], a["emd"], "주택", "침수", {"is_resident": True}), "2026-08-22")
        self.assertEqual(r["S33"].status, AVAILABLE)

    def test_split_by_lot(self):
        self.assertEqual(self.rows["평림동540"]["emd"], "도천동")
        self.assertEqual(self.rows["평림동458"]["emd"], "명정동")

    def test_same_name_legal_dong(self):
        """거제 고현동처럼 법정동 이름이 행정동 이름과 같으면 변환표 없이도 행정동으로 인정(10.28. 리뷰)"""
        a = self.rows["고현동717"]
        self.assertEqual(a["emd"], "고현동")
        self.assertIsNone(a["needs_check"])


class Compare(unittest.TestCase):
    """멘토 피드백: '이 조건이면 가장 큰 수혜' — 미입력 조건별 영향"""

    def test_owner_question_ranks_first_for_full_loss(self):
        c = compare(Profile("48310", "고현동", "주택", "전파", {"floor_area_m2": 75}), EV, date(2026, 9, 5))
        top = c["conditions"][0]
        self.assertEqual(top["key"], "is_owner")          # 소유자면 복구비 지원 2,610만 원
        self.assertEqual(top["delta"], 26_100_000)
        tenant = next(x for x in c["conditions"] if x["key"] == "is_tenant")
        self.assertEqual(tenant["delta"], 6_000_000)      # 세입자면 세입자 보조 600만 원

    def test_amount_inputs_requested(self):
        c = compare(Profile("48220", "광도면", "주택", "침수", {"is_resident": True}), EV, date(2026, 9, 5))
        self.assertIn("household_size", {x["key"] for x in c["amount_inputs"]})


class ProofGuide(unittest.TestCase):
    """피해 입증 가이드: 신고 기한·신고서 체크 칸·촬영·서류"""

    def setUp(self):
        from guide import guide
        self.guide = guide

    def test_gwangdo_before_expansion(self):
        g = self.guide(Profile("48220", "광도면", "주택", "침수", {"is_resident": True}), EV, date(2026, 8, 22))
        s2 = next(s for s in g["steps"] if s["id"] == "S2")
        self.assertEqual((s2["deadline"], s2["d_day"]), ("2026-08-28", 6))
        fields = {f["field"]: f for f in g["form_fields"]}
        gas = fields["3. 간접 지원 — 도시가스 사용 여부"]
        self.assertTrue(any("선포 확대 시" in p for p in gas["programs"]))  # 미리 체크해 두면 확대 시 원스톱
        self.assertIn("주거생활 공간", g["photos"]["by_type"]["definition"])

    def test_business_needs_disaster_certificate(self):
        g = self.guide(Profile("48310", "고현동", "사업장", "침수", {"is_business": True}), EV, date(2026, 10, 20))
        docs = " ".join(d["doc"] for d in g["documents"])
        self.assertIn("사업자등록증", docs)
        self.assertIn("재해 중소기업(소상공인) 확인증", docs)   # 11.27. 정식 명칭으로
        self.assertIn("business", g["photos"])

    def test_tenant_recommendation_marked_optional(self):
        g = self.guide(Profile("48310", "고현동", "주택", "반파", {"is_tenant": True, "is_owner": False}), EV, date(2026, 8, 22))
        lease = next(d for d in g["documents"] if "임대차계약서" in d["doc"])
        self.assertEqual(lease["level"], "권장")

    def test_every_required_item_has_basis(self):
        """'필수' 표시는 반드시 법령·서식 근거가 있어야 함 (정확도 원칙)"""
        from guide import _load
        g = _load()
        for s in g["steps"]:
            if s["level"] == "필수":
                self.assertTrue(s["basis"], s["id"])
        for d in g["documents"]:
            if d["level"] == "필수" and d["when"] != "target:사업장":
                self.assertTrue(d["basis"], d["doc"])


class Golden(unittest.TestCase):
    """정답셋(tests/golden) 전체 일치 — 규정 해석 회귀 방지"""

    def test_golden_all_pass(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        from accuracy import run
        r = run()
        fails = [(x["id"], x["fails"]) for x in r["rows"] if not x["ok"]]
        self.assertEqual(fails, [])
        self.assertGreaterEqual(r["scenarios"], 30)


class Server(unittest.TestCase):
    """API 서버 (fastapi 설치 시에만)"""

    def test_analyze(self):
        try:
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest("fastapi 미설치 — pip install -r requirements.txt")
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from app.server import app
        c = TestClient(app)
        r = c.post("/api/analyze", json={"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수",
                                         "extra": {"is_resident": True, "household_size": 2}, "as_of": "2026-09-05"})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["plan"]["cash_total_confirmed"], 3_640_000)
        self.assertEqual(len(d["changes"]), 5)
        self.assertEqual(c.post("/api/analyze", json={"sigungu_code": "11110", "emd": "", "target": "주택",
                                                     "damage_type": "침수", "as_of": "2026-09-05"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
