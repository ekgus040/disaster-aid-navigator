"""11.25. 실사용 60대 — "세대·직업이 있어야 할 듯 — 회사·농사·자영업·무직·공무원"

- 피해 내용 단계에 '하시는 일' 한 질문(한 화면 한 질문 화면에도 한 칸)
- 공무원 재난부조금(W10): 공무원이라고 고른 사람에게만, 집이 반파·전파·유실이고 본인·배우자 소유일 때(인사혁신처 공식 안내)
- 공무원·교직원·군인은 국민연금 납부 예외(G07) 대상이 아님(직역연금 가입자)
- 직업을 고르지 않은 사람의 결과는 그대로(정답셋 52건 영향 없음)
- 2026 호우에서도 '농업' 피해 대상을 고를 수 있음 — 농사·가게를 고르면 결과에서 '한 번 더 보기'
- 말·글 입력에서 '공무원이에요', '농사 짓는데'처럼 본인 직업을 말하면 칸을 채움('공무원이 조사 왔어요'는 아님)
"""
import json
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402
from match import AVAILABLE, NEED_INFO, Profile, load_kb, match  # noqa: E402

from ai.intake import parse  # noqa: E402

RAIN = "EV-2026-08-GN-RAIN"
D = date(2026, 9, 5)
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
OWNER = {"is_owner": True, "is_tenant": False, "is_resident": True, "household_size": 3}


def ids(extra, dmg="반파", target="주택"):
    return {r.program_id: r for r in match(Profile("48310", "고현동", target, dmg, extra), RAIN, D)}


class CivilServantKB(unittest.TestCase):
    def test_source_official(self):
        p = load_kb()[0]["W10"]
        self.assertEqual(p["verification"]["status"], "verified")
        self.assertTrue(all(s["official"] and "mpm.go.kr" in s["url"] for s in p["verification"]["sources"]))
        self.assertIn("1.3배~3.9배", p["criteria"])
        self.assertEqual(p["contacts"][0]["tel"], "1588-4321")
        self.assertEqual(p["eligibility"]["only_if_true"], ["is_civil_servant"])

    def test_only_when_chosen(self):
        self.assertNotIn("W10", ids(OWNER))                                   # 직업 안 고름 → 안내 안 함
        self.assertNotIn("W10", ids({**OWNER, "job_employee": True}))         # 회사원
        r = ids({**OWNER, "is_civil_servant": True})["W10"]
        self.assertEqual(r.status, AVAILABLE)
        self.assertEqual(ids({"is_civil_servant": True})["W10"].status, NEED_INFO)   # 소유 여부 모름 → 추가 확인

    def test_damage_and_tenure(self):
        self.assertNotIn("W10", ids({**OWNER, "is_civil_servant": True}, dmg="침수"))   # 침수는 부서진 피해가 아님 → 화면 안내로
        self.assertIn("W10", ids({**OWNER, "is_civil_servant": True}, dmg="전파"))
        tenant = {"is_owner": False, "is_tenant": True, "is_resident": True, "is_civil_servant": True}
        self.assertNotIn("W10", ids(tenant))                                   # 세입자는 본인 소유 주택이 아님
        self.assertNotIn("W10", ids({"is_business": True, "is_civil_servant": True}, target="사업장"))

    def test_pension_exception(self):
        self.assertIn("G07", ids(OWNER))
        self.assertNotIn("G07", ids({**OWNER, "is_civil_servant": True, "is_pension_insured": False}))

    def test_all_programs_still_verified(self):
        self.assertEqual({p["verification"]["status"] for p in load_kb()[0].values()}, {"verified"})


class JobApi(unittest.TestCase):
    def setUp(self):
        from app.server import app
        self.c = TestClient(app)

    def body(self, extra, target="주택", dmg="반파"):
        return {"event_id": RAIN, "sigungu_code": "48310", "emd": "고현동", "target": target, "damage_type": dmg,
                "extra": extra, "as_of": "2026-09-05"}

    def test_job_keys_accepted(self):
        for k in ("job_employee", "job_farm", "job_self", "is_civil_servant", "is_private_school_or_military", "job_none", "job_other"):
            r = self.c.post("/api/analyze", json=self.body({**OWNER, k: True}))
            self.assertEqual(r.status_code, 200, k)
        r = self.c.post("/api/analyze", json=self.body({**OWNER, "job": "공무원"}))   # 글자 값은 받지 않음(키는 true/false만)
        self.assertEqual(r.status_code, 422)

    def test_civil_result(self):
        d = self.c.post("/api/analyze", json=self.body({**OWNER, "is_civil_servant": True, "is_pension_insured": False})).json()
        got = {r["program_id"] for r in d["results"]}
        self.assertIn("W10", got)
        self.assertNotIn("G07", got)

    def test_farm_target_on_2026_rain(self):
        meta = self.c.get(f"/api/meta?event={RAIN}").json()
        self.assertIn("농어업", [t["v"] for t in meta["event"]["extra_targets"] or []])
        d = self.c.post("/api/analyze", json=self.body({"has_crop_damage": True, "has_farm_facility_damage": True,
                                                         "has_livestock_loss": False, "has_farm_machine_damage": False,
                                                         "main_livelihood_damaged": False, "job_farm": True},
                                                        target="농어업", dmg="해당없음")).json()
        got = {r["program_id"] for r in d["results"]}
        self.assertTrue({"A01", "A03"} <= got)
        self.assertNotIn("A02", got)


class JobIntake(unittest.TestCase):
    def job(self, t):
        return (parse(t)["slots"].get("job") or {}).get("value")

    def test_said_own_job(self):
        self.assertEqual(self.job("저는 공무원이에요. 고현동 집이 반파됐어요"), "is_civil_servant")
        self.assertEqual(self.job("시청에서 일하는데 집이 잠겼어요"), "is_civil_servant")
        self.assertEqual(self.job("사립학교 선생님이에요"), "is_private_school_or_military")
        self.assertEqual(self.job("군인인데 관사 말고 내 집이 잠겼어요"), "is_private_school_or_military")
        self.assertEqual(self.job("연초면에서 농사 짓는데 집도 잠겼어요"), "job_farm")
        self.assertEqual(self.job("가게 운영하는데 집이 물에 잠겼어요"), "job_self")
        self.assertEqual(self.job("회사 다니는데 옥포동 집이 침수"), "job_employee")
        self.assertEqual(self.job("은퇴하고 혼자 살아요"), "job_none")

    def test_not_own_job(self):
        self.assertIsNone(self.job("공무원이 조사 나왔어요. 집이 잠겼어요"))
        self.assertIsNone(self.job("세 들어 사는 집이 침수됐어요"))

    def test_summary_label(self):
        r = parse("저는 공무원이에요 고현동 집 반파")
        self.assertTrue(any(x.startswith("하시는 일: 공무원") for x in r["summary"]))


class JobScreen(unittest.TestCase):
    def test_question(self):
        self.assertIn('<div id="jobBox" data-oq="job">', HTML)
        for v in ("job_employee", "job_farm", "job_self", "is_civil_servant", "is_private_school_or_military", "job_none", "job_other"):
            self.assertIn(f'<option value="{v}">', HTML)
        self.assertIn("$('#jobBox').classList.toggle('hidden', EMP());", HTML)

    def test_extra_and_restore(self):
        self.assertIn("if (job) { x[job] = true; if (job === 'is_civil_servant' || job === 'is_private_school_or_military') x.is_pension_insured = false; }", HTML)
        self.assertIn("$('#job').value = JOB_OF(x);", HTML)
        self.assertIn("if (v('job')) $('#job').value = v('job');", HTML)

    def test_result_notes(self):
        self.assertIn("todoBox(d) + jobNotes() + officeCard()", HTML)
        self.assertIn("'농어업', '농사 피해로 한 번 더 보기'", HTML)
        self.assertIn("'사업장', '가게 피해로 한 번 더 보기'", HTML)
        self.assertIn("근로복지공단(1588-0075)", HTML)
        self.assertIn("사학연금공단이나 국군재정관리단", HTML)
        self.assertIn("ut('job_more'", HTML)

    def test_farm_scope_note_replaced(self):
        self.assertIn("농작물·가축·비닐하우스 피해는 아래 '피해 대상'에서 '농업'을 고르면", HTML)


if __name__ == "__main__":
    unittest.main()
