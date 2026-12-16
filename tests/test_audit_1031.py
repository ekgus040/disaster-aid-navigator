"""10.31. 정확도 점검 회귀 테스트: python3 -m unittest discover -s tests

1) 선행 수급 조건(건보료 경감 S33)이 '지원 목록'과 '받을 수 있는 조합'에서 서로 다르게 나오던 문제
2) 고교 무상교육 대상인데 학자금 면제 100만 원을 합계에 넣던 문제
3) 언론 보도만 확인된 기한(거제 신고기한 연장)을 공식 기한처럼 표시하던 문제
4) 피해 신고 기한이 지나 신고하지 않은 주민에게도 재난지원금을 확정 합계에 넣던 문제
"""
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
from match import AVAILABLE, NEED_INFO, Profile, compare, match, plan  # noqa: E402
import guide as pg  # noqa: E402

EV = "EV-2026-08-GN-RAIN"
D = date(2026, 9, 5)


def ids(p, d=D, **kw):
    return {r.program_id: r for r in match(p, EV, d, **kw)}


class Prerequisite(unittest.TestCase):
    def test_house_breakage_not_listed(self):
        """주택 파손은 재난지원금 대상이 아님 → 건보료 경감은 목록에서도 빠지고, 조합 화면에는 '빠진 지원'으로"""
        p = Profile("48220", "광도면", "주택", "파손", {"is_resident": True})
        self.assertNotIn("S33", ids(p))
        self.assertNotIn("S33", ids(p, mvp_only=True))
        self.assertIn("S33", {b["id"] for b in plan(p, EV, D)["blocked"]})

    def test_non_small_business_not_listed(self):
        self.assertNotIn("S33", ids(Profile("48310", "고현동", "사업장", "침수", {"is_business": False})))

    def test_small_business_listed(self):
        self.assertEqual(ids(Profile("48310", "고현동", "사업장", "침수", {"is_business": True}))["S33"].status, AVAILABLE)

    def test_pending_prerequisite_is_need_info(self):
        r = ids(Profile("48220", "광도면", "주택", "침수"))["S33"]
        self.assertEqual(r.status, NEED_INFO)
        self.assertTrue(any("재난지원금 수급자" in x for x in r.reasons))

    def test_list_and_plan_agree(self):
        """목록에 '현재 확인 가능'인 지원은 조합 화면에서 '빠진 지원'에 들어가지 않아야 함"""
        for dmg in ("침수", "파손", "반파", "전파", "유실"):
            for extra in ({}, {"is_resident": True}, {"is_resident": False}):
                p = Profile("48220", "광도면", "주택", dmg, extra)
                listed = {k for k, r in ids(p).items() if r.status == AVAILABLE}
                blocked = {b["id"] for b in plan(p, EV, D)["blocked"]}
                self.assertFalse(listed & blocked, (dmg, extra, listed & blocked))


class TuitionFree(unittest.TestCase):
    base = {"is_owner": True, "is_tenant": False, "is_resident": True, "has_high_schooler": True, "high_schoolers": 1}

    def _d06(self, **extra):
        pl = plan(Profile("48310", "고현동", "주택", "전파", {**self.base, **extra}), EV, D)
        return next(i for i in pl["cash"] + pl["other"] if i["id"] == "D06"), pl

    def test_unknown_school_not_summed(self):
        item, pl = self._d06()
        self.assertIsNone(item["amount"])
        self.assertIn("무상교육", item["amount_basis"])
        self.assertNotIn("D06", {i["id"] for i in pl["cash"]})

    def test_free_school_no_amount(self):
        item, _ = self._d06(hs_tuition_charged=False)
        self.assertIsNone(item["amount"])

    def test_paid_school_amount(self):
        item, _ = self._d06(hs_tuition_charged=True)
        self.assertEqual(item["amount"], 1_000_000)

    def test_compare_asks_school(self):
        c = compare(Profile("48310", "고현동", "주택", "전파", self.base), EV, D)
        self.assertIn("hs_tuition_charged", {x["key"] for x in c["amount_inputs"]})


class DeadlineVerification(unittest.TestCase):
    def test_geoje_extension_officially_confirmed(self):
        """거제 연장(9/4)은 11.1. 거제시 공고 원문으로 공식 확인 — 보도 기준 표시 없음"""
        p = Profile("48310", "고현동", "주택", "침수")
        before, after = ids(p, date(2026, 8, 22))["D01"], ids(p, date(2026, 8, 26))["D01"]
        self.assertTrue(before.deadline_verified)
        self.assertEqual(after.deadline, "2026-09-04")
        self.assertTrue(after.deadline_verified)

    def test_press_only_deadline_marked(self):
        """보도·알림판 기준 기한(통영 민생회복지원금)은 확정 표시 안 함 — 화면·가이드에 '보도 기준'"""
        p = Profile("48220", "광도면", "주택", "침수", {"tongyeong_resident_0415": True})
        r = ids(p, date(2026, 10, 20))["L03"]
        self.assertEqual(r.deadline, "2026-10-30")
        self.assertFalse(r.deadline_verified)

    def test_official_deadlines_verified(self):
        r = ids(Profile("48220", "광도면", "사업장", "침수", {"is_business": True}), date(2026, 10, 20))
        self.assertTrue(r["D01"].deadline_verified)
        self.assertTrue(r["T02"].deadline_verified)


class ReportPrerequisite(unittest.TestCase):
    def _plan(self, d, **extra):
        return plan(Profile("48220", "광도면", "주택", "침수", {"is_resident": True, "household_size": 2, **extra}), EV, d)

    def test_not_reported_after_deadline_conditional(self):
        """기한을 놓쳐도 시·군 지방비 지원 대상(규정 제8조제3항제3호) — 확정 합계에서 빼고 조건부로 남김"""
        pl = self._plan(date(2026, 10, 31), reported=False)
        self.assertEqual(pl["cash_total_confirmed"], 0)
        self.assertEqual(pl["cash_total_if_eligible"], 3_640_000)
        d02 = next(i for i in pl["cash"] if i["id"] == "D02")
        self.assertFalse(d02["expired"])
        self.assertIn("2026-08-28", d02["report_note"])
        self.assertIn("제8조제3항제3호", d02["conditional"])

    def test_reported_after_deadline_kept(self):
        pl = self._plan(date(2026, 10, 31), reported=True)
        self.assertEqual(pl["cash_total_confirmed"], 3_640_000)
        self.assertIsNone(next(i for i in pl["cash"] if i["id"] == "D02")["report_note"])

    def test_unknown_after_deadline_kept_with_note(self):
        pl = self._plan(date(2026, 10, 31))
        self.assertEqual(pl["cash_total_confirmed"], 3_640_000)
        self.assertIn("전제", next(i for i in pl["cash"] if i["id"] == "D02")["report_note"])

    def test_before_deadline_untouched(self):
        pl = self._plan(date(2026, 8, 22), reported=False)
        self.assertEqual(pl["cash_total_confirmed"], 3_640_000)   # 아직 기한 안 — 지금 신고하면 됨
        self.assertIsNone(next(i for i in pl["cash"] if i["id"] == "D02")["report_note"])

    def test_indirect_support_not_affected(self):
        """원스톱 간접지원(요금 감면 등)은 금액 합계가 없으므로 신고 여부로 목록에서 빼지 않음"""
        r = match(Profile("48220", "광도면", "주택", "침수", {"is_resident": True, "reported": False}), EV, date(2026, 10, 31))
        self.assertIn("S26", {x.program_id for x in r})


class SecondPass(unittest.TestCase):
    """10.31. 2차 점검"""

    def test_press_only_deadline_change_flagged_in_alert(self):
        """기한 변경 알림 문자: 보도 기준 기한이면 '(보도 기준, 시청 확인)', 공식 확인이면 표시 없음"""
        from match import changes
        notes = changes(Profile("48310", "고현동", "주택", "침수", {"is_resident": True}), EV, date(2026, 8, 22), date(2026, 8, 26))
        moved = [n for n in notes if n["type"] == "기한 변경" and n["program_id"] == "D01"]
        self.assertEqual(len(moved), 1)
        self.assertTrue(moved[0]["verified"])                                   # 거제 연장은 공고 원문 확인
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
        try:
            import store
        except ImportError:
            self.skipTest("app.store 의존성 없음")
        self.assertNotIn("보도 기준", store.message(notes))
        self.assertIn("보도 기준", store.message([dict(moved[0], verified=False)]))

    def test_explain_guard_korean_numerals(self):
        """설명 가드: 한글 수사 금액·고유어 날수도 사실과 대조 ('삼백만 원'이 통과하던 문제)"""
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from ai.explain import guard
        f = "주택 침수 재난지원금: 세대당 3,500,000원. 장기구호 1인 1일 10,000원 × 7일. 기한 2026-08-28."
        self.assertFalse(guard("세대당 삼백만 원 지원에 해당할 수 있어요.", f))
        self.assertFalse(guard("3백만 원에 해당할 수 있어요.", f))
        self.assertFalse(guard("열흘 안에 신고하면 해당할 수 있어요.", f))
        self.assertTrue(guard("세대당 삼백오십만 원 지원에 해당할 수 있어요.", f))
        self.assertTrue(guard("세대당 350만 원 지원에 해당할 수 있어요.", f))   # 같은 금액 다른 표기는 통과
        self.assertTrue(guard("이 원칙에 따라 사업장 일부도 해당할 수 있어요.", f))  # 수사 아닌 '이'·'일'은 무시

    def test_national_tax_special_zone_two_years(self):
        """국세 기한연장: 행안부 표의 9개월은 일반재난지역 기준 — 특별재난지역 최대 2년 안내"""
        pl = plan(Profile("48220", "광도면", "주택", "침수", {"is_resident": True}), EV, D)
        g03 = next(i for i in pl["other"] if i["id"] == "G03")
        self.assertTrue(any("최대 2년" in x for x in g03["limits"]))


class ThirdPass(unittest.TestCase):
    """10.31. 3차 점검"""

    def test_breakage_photo_guide_uses_annex_term(self):
        """주택 '파손'은 별표 1의 '소파' 정의로 촬영 안내 (전에는 안내가 비어 있었음)"""
        g = pg.guide(Profile("48220", "광도면", "주택", "파손", {"is_resident": True}), EV, D)
        self.assertIsNotNone(g["photos"]["by_type"])
        self.assertIn("균열", g["photos"]["by_type"]["definition"])
        self.assertIn("소파", g["photos"]["by_type"]["label"])

    def test_business_has_no_house_definition(self):
        """사업장에 주택 '주거생활 공간' 정의를 보여 주지 않음"""
        g = pg.guide(Profile("48310", "고현동", "사업장", "침수", {"is_business": True}), EV, D)
        self.assertIsNone(g["photos"]["by_type"])
        self.assertTrue(g["photos"]["business"])

    def test_no_personal_api_id_in_sources(self):
        """출처 링크에 법제처 OPEN API 인증 ID(OC)가 들어가지 않음 — 화면·HTML 가이드로 공개되는 값"""
        root = Path(__file__).resolve().parent.parent
        for f in list((root / "kb").glob("*.json")) + [root / "web" / "index.html"]:
            self.assertNotIn("OC=", f.read_text(encoding="utf-8"), f.name)


class FourthPass(unittest.TestCase):
    """10.31. 4차 점검 — AI 모듈·알림·현황판·서버 입력"""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from match import load_kb
        cls.areas = load_kb()[1][EV]["areas"]

    def slots(self, text, llm=None):
        from ai.intake import parse
        return {k: v["value"] for k, v in parse(text, self.areas, llm)["slots"].items()}

    def test_intake_negation(self):
        self.assertEqual(self.slots("반파는 아니고 침수됐어요")["damage_type"], "침수")
        self.assertEqual(self.slots("전파는 아니고 반파예요")["damage_type"], "반파")
        self.assertEqual(self.slots("물이 안 들어왔어요 벽에 금이 갔어요")["damage_type"], "파손")
        self.assertEqual(self.slots("세입자 아니고 집주인이에요")["tenure"], "own_live")
        self.assertEqual(self.slots("집주인은 아니에요 세 들어 살아요")["tenure"], "tenant")

    def test_intake_tens(self):
        self.assertEqual(self.slots("가족은 열두 명이에요")["household_size"], 12)
        self.assertEqual(self.slots("열한 식구예요")["household_size"], 11)
        self.assertEqual(self.slots("가족은 열 명")["household_size"], 10)

    def test_intake_high_schoolers(self):
        self.assertEqual(self.slots("고등학생 둘이에요 집이 잠겼어요")["high_schoolers"], 2)
        self.assertNotIn("high_schoolers", self.slots("고등학생은 작년에 졸업했어요"))
        self.assertNotIn("high_schoolers", self.slots("고3이었는데 지금은 대학생"))
        self.assertEqual(self.slots("고3 아들이 있어요")["high_schoolers"], 1)

    def test_intake_places(self):
        self.assertEqual(self.slots("광도면 아니고 무전동이에요")["emd"], "무전동")
        self.assertNotIn("emd", self.slots("거제시 광도면 집 침수"))                 # 시·군과 읍·면·동 불일치
        self.assertNotIn("sigungu_code", self.slots("거제 출신인데 통영 살아요 집이 잠겼어요"))
        self.assertEqual(self.slots("거제 살다가 통영 광도면으로 이사했어요 집이 잠겼어요")["emd"], "광도면")

    def test_intake_heavy_rain_word(self):
        """'집중호우'의 '집'을 주택으로 읽던 문제 — 차량·농업 피해가 범위 밖 안내를 우회"""
        self.assertNotIn("target", self.slots("집중호우로 차가 잠겼어요"))
        self.assertNotIn("target", self.slots("집중호우로 농작물이 다 잠겼어요"))

    def test_intake_ai_value_must_be_supported(self):
        import json as _j

        class Fake:
            def __init__(self, d): self.d = d
            def available(self): return True
            def chat(self, *a, **k): return _j.dumps(self.d, ensure_ascii=False)
        s = self.slots("가족이랑 살아요 집이 잠겼어요", Fake({"household_size": {"value": 6, "evidence": "가족"},
                                                       "damage_type": {"value": "전파", "evidence": "집"},
                                                       "floor_area_m2": {"value": 9999, "evidence": "집"}}))
        self.assertNotIn("household_size", s)
        self.assertNotIn("floor_area_m2", s)
        self.assertEqual(s["damage_type"], "침수")
        ok = self.slots("다섯 식구 25평 집이 잠겼어요", Fake({"floor_area_m2": {"value": 83, "evidence": "25평"}}))
        self.assertEqual(ok["floor_area_m2"], 83)

    def test_notice_date_order_and_invalid(self):
        from ai import notice
        f = notice.extract(["부산지방국세청 호우피해지역 세정지원 안내", "대상 지역: 통영시, 거제시",
                            "당초 납부기한 2026년 11월 2일", "변경 납부기한 2026년 8월 31일"])
        self.assertEqual(notice.compare(f)["status"], "검증 실패")              # 변경 기한이 당초보다 앞섬
        self.assertIsNone(notice._iso("2026년 2월 30일"))                        # 500 오류 대신 None
        before = notice.EVENTS.read_text(encoding="utf-8")
        with self.assertRaises(ValueError):   # 화면에서 돌아온 후보를 다시 확인 — 형식 오류 날짜는 반영 거부
            notice.approve({"status": "변경 후보", "deadline_id": "DL-NTS-INCOMETAX-2025",
                            "fields": {"original": "2026-08-31", "new": "9999-99-99", "method": "rule"}}, None, "운영자")
        self.assertEqual(notice.EVENTS.read_text(encoding="utf-8"), before)    # 지식베이스는 그대로

    def test_photo_kst_and_boundary(self):
        from datetime import datetime, timedelta, timezone
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_ai_demo import jpeg
        from ai import photo
        from match import load_kb
        ev = load_kb()[1][EV]
        now_kst = datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None)
        r = photo.check(jpeg((now_kst - timedelta(hours=1)).strftime("%Y:%m:%d %H:%M:%S"), (34.87, 128.43)), "48220", ev)
        self.assertNotEqual(r["checks"][0]["title"], "촬영 시각 이상")         # 서버가 UTC여도 '미래'로 안 봄
        self.assertIn(r["checks"][0]["title"], ("촬영 시각 확인", "재난 한참 뒤 사진"))   # (11.13. 재난 30일 뒤면 '한참 뒤')
        r = photo.check(jpeg("2026:08:17 09:30:00", (34.87, 128.43)), "48310", ev, now=datetime(2026, 10, 31))
        self.assertFalse(next(c for c in r["checks"] if "위치" in c["title"])["ok"])   # 통영 시가지를 거제로 신고 → 불일치
        r = photo.check(jpeg("2026:08:17 09:30:00", (34.78, 128.50)), "48220", ev, now=datetime(2026, 10, 31))
        self.assertIsNone(next(c for c in r["checks"] if "위치" in c["title"])["ok"])  # 겹치는 곳은 확인 필요

    def test_store_phone_and_rollback(self):
        import tempfile
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
        try:
            import store
        except ImportError:
            self.skipTest("app.store 의존성 없음")
        db = Path(tempfile.mkdtemp()) / "t.db"
        prof = {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수", "extra": {"is_resident": True}}
        a = store.subscribe("010-1234-5678", prof, date(2026, 9, 10), path=db)
        b = store.subscribe("01012345678", prof, date(2026, 8, 22), path=db)
        self.assertEqual(a, b)                                                   # 하이픈 유무와 무관하게 같은 신청
        with store._conn(db) as c:
            self.assertEqual(c.execute("SELECT last_checked FROM subscribers").fetchone()[0], "2026-09-10")  # 기준일 되돌리지 않음

    def test_dashboard_small_cells(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
        import tempfile
        try:
            from app import insight
            import store
        except ImportError:
            self.skipTest("app 의존성 없음")
        c = store._conn(Path(tempfile.mkdtemp()) / "t.db")
        p6 = Profile("48220", "광도면", "주택", "침수", {"is_resident": True})
        p1 = Profile("48220", "광도면", "주택", "전파", {"is_resident": True})
        for i in range(6):
            insight.log_query(c, p6, date(2026, 9, 1 + i % 3), match(p6, EV, D))
        insight.log_query(c, p1, date(2026, 9, 3), match(p1, EV, D))
        d = insight.dashboard(c, "48220", date(2026, 9, 5))
        row = next(r for r in d["emd"] if r["emd"] == "광도면")
        self.assertEqual(row["by_type"]["전파"], "5 미만")
        self.assertIsInstance(row["total"], str)                                 # 계 − 침수로 전파 1건이 계산되지 않게
        self.assertTrue(all(t["n"] == 0 or isinstance(t["n"], str) or t["n"] >= 5 for t in d["trend"]))

    def test_server_as_of_range(self):
        try:
            from fastapi.testclient import TestClient
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            from app.server import app
        except ImportError:
            self.skipTest("fastapi 미설치")
        c = TestClient(app)
        body = {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수", "extra": {}}
        self.assertEqual(c.post("/api/analyze", json={**body, "as_of": "1990-01-01"}).status_code, 422)
        self.assertEqual(c.post("/api/analyze", json={**body, "as_of": "2099-01-01"}).status_code, 422)
        self.assertEqual(c.post("/api/analyze", json={**body, "as_of": "2026-09-05"}).status_code, 200)


class FifthPass(unittest.TestCase):
    """10.31. 5차 — 남은·애매한 항목 정리"""

    def test_geoje_supplementary_window(self):
        """거제 추가 신고(9.14.~9.23.) — 보도 기준, 지급 '검토' 안내 포함"""
        p = Profile("48310", "고현동", "주택", "침수", {"is_resident": True})
        self.assertEqual(ids(p, date(2026, 9, 10))["D01"].deadline, "2026-09-04")      # 추가 신고 공고 전
        r = ids(p, date(2026, 9, 15))["D01"]
        self.assertEqual(r.deadline, "2026-09-23")
        self.assertTrue(r.deadline_verified)                                    # 거제시 공고 원문(9.14.)
        self.assertIn("입증자료", r.deadline_note)
        self.assertIsNone(ids(Profile("48220", "광도면", "주택", "침수"), date(2026, 9, 15))["D01"].deadline_note)  # 통영은 해당 없음

    def test_geoje_unreported_can_use_supplementary_window(self):
        """추가 신고 기간 안이면 미신고자도 합계에서 빼지 않음, 지나면 뺌"""
        x = {"is_resident": True, "household_size": 2, "reported": False}
        mid = plan(Profile("48310", "고현동", "주택", "침수", x), EV, date(2026, 9, 20))
        after = plan(Profile("48310", "고현동", "주택", "침수", x), EV, date(2026, 10, 31))
        self.assertGreater(mid["cash_total_confirmed"], 0)                     # 추가 신고 기간 안 — 지금 신고하면 됨
        self.assertEqual(after["cash_total_confirmed"], 0)                     # 기간 지남 — 확정 합계에서 제외
        self.assertGreater(after["cash_total_if_eligible"], 0)                 # 지방비 지원 대상(제8조제3항제3호) — 조건부로 남김

    def test_pay_tv_resident_only(self):
        r = ids(Profile("48220", "광도면", "주택", "침수", {"is_owner": True, "is_tenant": False, "is_resident": False}))
        self.assertNotIn("S30", r)

    def test_house_breakage_explains_no_cash(self):
        pl = plan(Profile("48220", "광도면", "주택", "파손", {"is_resident": True}), EV, D)
        self.assertTrue(pl["damage_notes"])
        self.assertIn("지진", pl["damage_notes"][0])
        self.assertFalse(plan(Profile("48220", "광도면", "주택", "침수", {}), EV, D)["damage_notes"])

    def test_intake_home_and_shop(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from ai.intake import parse
        from match import load_kb
        areas = load_kb()[1][EV]["areas"]

        def s(t):
            return {k: v["value"] for k, v in parse(t, areas)["slots"].items()}, parse(t, areas)
        v, r = s("상가 2층 집에 살아요 물이 찼어요")
        self.assertNotIn("target", v)
        self.assertTrue(any("주택인지 사업장인지" in x for x in r["dropped"]))
        self.assertEqual(s("식당에서 일하는데 집이 침수됐어요")[0]["target"], "주택")
        self.assertEqual(s("빵집이 물에 잠겼어요")[0]["target"], "사업장")
        self.assertEqual(s("카페 하는데 매장이 침수됐어요. 집은 세 들어 사는데 괜찮아요.")[0]["target"], "사업장")
        self.assertEqual(s("차 침수됐어요")[1]["scope"], ["차량"])
        self.assertEqual(s("배가 떠내려갔어요")[1]["scope"], ["어업"])
        self.assertNotIn("target", s("고깃배가 뒤집혔어요")[0])                     # '뒤집'의 '집'
        self.assertEqual(s("통영 봉평동 1층이 물이 차 잠겼어요")[1]["scope"], [])    # '차다'는 차량 아님

    def test_retention_day_90(self):
        import tempfile
        from datetime import timedelta
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
        try:
            import store
        except ImportError:
            self.skipTest("app.store 의존성 없음")
        db = Path(tempfile.mkdtemp()) / "t.db"
        store.subscribe("01012345678", {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수",
                                        "extra": {}}, date(2026, 9, 5), path=db)
        last = store.retention_date()
        self.assertEqual(store.purge_expired(last - timedelta(days=1), path=db), 0)
        self.assertEqual(store.purge_expired(last, path=db), 1)                   # 90일째 삭제

    def test_unknown_extra_key_rejected(self):
        try:
            from fastapi.testclient import TestClient
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            from app.server import app
        except ImportError:
            self.skipTest("fastapi 미설치")
        c = TestClient(app)
        body = {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수", "as_of": "2026-09-05"}
        bad = c.post("/api/analyze", json={**body, "extra": {"is_resdent": False}})
        self.assertEqual(bad.status_code, 422)
        self.assertIn("is_resdent", bad.text)
        ok = c.post("/api/analyze", json={**body, "extra": {"is_resident": True, "reported": True, "hs_tuition_charged": False,
                                                            "tongyeong_resident_0415": True}})
        self.assertEqual(ok.status_code, 200)


class SixthPass(unittest.TestCase):
    """11.1. 6차 — 시간대·사진 요청·인증"""

    def test_today_is_korean_date(self):
        """서버가 UTC여도 '오늘'은 한국 날짜 — 새벽 0~9시에 하루 밀리던 문제"""
        from datetime import datetime, timedelta, timezone
        import match as m
        real = m.datetime

        class Fake(real):
            @classmethod
            def now(cls, tz=None):  # UTC 10.31. 18:30 = 한국 11.1. 03:30
                return real(2026, 10, 31, 18, 30, tzinfo=timezone.utc).astimezone(tz) if tz else real(2026, 10, 31, 18, 30)
        m.datetime = Fake
        try:
            self.assertEqual(m.today_kst(), date(2026, 11, 1))
        finally:
            m.datetime = real

    def test_photo_breakage_shot_list(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        import json as _j
        from datetime import datetime
        from test_ai_demo import jpeg
        from ai import photo
        from match import load_kb
        g = _j.loads((Path(__file__).resolve().parent.parent / "kb" / "proof_guide.json").read_text(encoding="utf-8"))
        r = photo.check(jpeg("2026:08:17 09:30:00"), "48220", load_kb()[1][EV], "파손", g, now=datetime(2026, 10, 31))
        self.assertTrue(any("균열" in x for x in r["shot_list"]))                # 소파 촬영 목록

    def test_photo_endpoint_validation(self):
        try:
            from fastapi.testclient import TestClient
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            from app.server import app
        except ImportError:
            self.skipTest("fastapi 미설치")
        c = TestClient(app)
        self.assertEqual(c.post("/api/photo/check", json={"image_base64": "AAAA", "sigungu_code": "11110"}).status_code, 404)
        self.assertEqual(c.post("/api/photo/check", json={"image_base64": "AAAA", "sigungu_code": "48220",
                                                          "damage_type": "x"}).status_code, 422)
        big = "A" * (15 * 1024 * 1024 * 4 // 3 + 8)
        self.assertEqual(c.post("/api/photo/check", json={"image_base64": big, "sigungu_code": "48220"}).status_code, 413)


class SeventhPass(unittest.TestCase):
    """11.1. 통영시 원문 확인 — 이재민 의료급여(L04)"""

    def test_medical_aid_tongyeong(self):
        r = ids(Profile("48220", "광도면", "주택", "침수", {"is_resident": True}), date(2026, 11, 1))
        self.assertEqual(r["L04"].status, AVAILABLE)
        self.assertEqual(r["L04"].deadline, "2026-11-13")
        self.assertNotIn("L04", ids(Profile("48220", "광도면", "주택", "침수", {"is_resident": False}), date(2026, 11, 1)))

    def test_announcement_date_keeps_past_results(self):
        """10.30. 공지 전 기준일에는 안내하지 않음 — 9/4 확대 알림(기획서 '5개 새로 해당')이 바뀌지 않게"""
        from match import changes
        p = Profile("48220", "광도면", "주택", "침수", {"is_resident": True})
        self.assertNotIn("L04", ids(p, date(2026, 9, 5)))
        new = [n["program_id"] for n in changes(p, EV, date(2026, 8, 22), date(2026, 9, 5), mvp_only=True)
               if n["type"] == "새로 해당되는 지원"]
        self.assertEqual(sorted(new), ["S26", "S27", "S29", "S32", "S33"])
        later = [n["program_id"] for n in changes(p, EV, date(2026, 9, 5), date(2026, 11, 1), mvp_only=True)
                 if n["type"] == "새로 해당되는 지원"]
        self.assertIn("L04", later)                                              # 공지 후 구독자에게 새 지원 알림


if __name__ == "__main__":
    unittest.main()
