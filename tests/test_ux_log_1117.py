"""11.17. 실사용 점검 반영 — 화면 오류·불편 수정과 실사용 테스트 기록(사용 기록 시트)"""
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402
from match import AVAILABLE, Profile, load_kb, match  # noqa: E402

from ai import intake  # noqa: E402
from app import server, store, usertest  # noqa: E402

RAIN = "EV-2026-08-GN-RAIN"
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
ADMIN = (ROOT / "web" / "admin.html").read_text(encoding="utf-8")


def areas():
    return load_kb()[1][RAIN]["areas"]


class SplitDong(unittest.TestCase):
    """'옥포동'만 말하면 옥포1동·옥포2동 중 하나를 고르게 — 조용히 비워 두지 않음"""

    def test_ambiguous_dong_gives_choices(self):
        r = intake.parse("거제 옥포동에 사는데 반지하 방이 물에 잠겼어요. 월세 살고 혼자 살아요", areas())
        self.assertEqual(r["emd_choices"], {"sigungu_code": "48310", "said": "옥포동", "choices": ["옥포1동", "옥포2동"]})
        self.assertEqual(r["slots"]["sigungu_code"]["value"], "48310")
        self.assertNotIn("emd", r["slots"])

    def test_city_from_dong_alone(self):
        r = intake.parse("옥포동 집이 침수됐어요", areas())
        self.assertEqual(r["slots"]["sigungu_code"]["value"], "48310")
        self.assertEqual(r["emd_choices"]["choices"], ["옥포1동", "옥포2동"])

    def test_exact_dong_unchanged(self):
        for t, emd in [("옥포2동 사는데 침수", "옥포2동"), ("통영 광도면 침수", "광도면")]:
            r = intake.parse(t, areas())
            self.assertEqual(r["slots"]["emd"]["value"], emd)
            self.assertIsNone(r["emd_choices"])


class ViaReport(unittest.TestCase):
    """재난지원금은 피해신고서(지급 계좌 포함)로 받음 — '따로 신청'으로 안내하지 않음"""

    def test_kb_flags(self):
        progs, _ = load_kb()
        for pid in ("D02", "D04", "D03"):
            a = progs[pid]["application"]
            self.assertTrue(a["via_report"], pid)
            self.assertFalse(a["separate"], pid)
        self.assertFalse(progs["D06"]["application"]["via_report"])   # 학자금은 따로

    def test_api_exposes_flag(self):
        c = TestClient(server.app)
        body = {"sigungu_code": "48310", "emd": "옥포1동", "target": "주택", "damage_type": "침수",
                "as_of": "2026-08-22", "extra": {"is_owner": False, "is_tenant": True, "is_resident": True, "household_size": 1}, "event_id": RAIN}
        d = c.post("/api/analyze", json=body).json()
        d02 = next(r for r in d["results"] if r["program_id"] == "D02")
        self.assertEqual(d02["status"], AVAILABLE)
        self.assertTrue(d02["program"]["via_report"])

    def test_screen_text(self):
        self.assertIn("피해 신고서를 내면 시·군·구가 조사해 신고한 계좌로 지급해요", HTML)
        self.assertIn("신고하면 조사 후 계좌로 지급", HTML)
        self.assertIn("const SEPR = r =>", HTML)


class Screen(unittest.TestCase):
    def test_fill_button_gone(self):
        self.assertNotIn("아래 칸 채우기", HTML)
        self.assertIn('id="nlbtn" tabindex="-1" aria-hidden="true"', HTML)   # 다음·녹음이 내부적으로 씀
        self.assertIn("$('#nl').value.trim() !== NLDONE", HTML)          # 글이 바뀌면 다시 채움
        self.assertIn("const qa = $('#askMore .qa');", HTML)               # 더 물을 것이 있으면 1단계에 머묾

    def test_red_box_removed_and_asked_once(self):
        self.assertNotIn("<strong>읍·면·동을 고르면 특별재난지역인지 알려드려요</strong>", HTML)
        self.assertIn("!state.emd && $('#emd').options.length > 1 && !EMDASKED", HTML)

    def test_no_confirmed_wording(self):
        self.assertNotIn("지금 확정 <b>", HTML)
        self.assertIn("지금 기준 금액 <b>", HTML)

    def test_zero_won_replaced(self):
        self.assertIn("확인되면 ${won(d.plan.cash_total_if_eligible)}", HTML)
        self.assertIn('data-goto-step="3"', HTML)

    def test_count_excludes_report_itself(self):
        # 11.20. 자기 신청 기한이 지난 지원도 빼고 따로(lateList)
        self.assertIn("const okList = d => d.results.filter(r => r.status === '현재 확인 가능' && r.program_id !== 'D01' && !LATE_R(r));", HTML)
        self.assertIn("$('#nOk').textContent = okList(d).length;", HTML)

    def test_ai_note_and_chevron(self):
        self.assertIn('id="aiNote2"', HTML)
        self.assertIn('id="aiNote3"', HTML)
        self.assertIn(".tl>summary::after", HTML)


class UserTestLog(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()) / "t.db"
        real = store._conn
        self.p = mock.patch.object(store, "_conn", lambda path=None: real(self.tmp))
        self.p.start()
        self.c = TestClient(server.app)

    def tearDown(self):
        self.p.stop()

    def post(self, **kw):
        body = {"tester": "P01", "sid": "abc12345xyz", "ui": "B", "ev": "start", "val": "voice", "ms": 0}
        body.update(kw)
        return self.c.post("/api/ut/event", json=body)

    def test_rejects_free_text(self):
        self.assertEqual(self.post(val="옥포동 반지하").status_code, 422)          # 한글 자유 입력 차단
        self.assertEqual(self.post(ev="whatever").status_code, 422)
        self.assertEqual(self.post(tester="참가자1").status_code, 422)
        self.assertEqual(self.post(sid="X").status_code, 422)

    def test_session_sheet(self):
        for ev, val, step, ms in [("consent", None, None, 0), ("start", "voice", None, 500),
                                  ("ai_fill", "ai:5,emd2", None, 4000), ("step", None, 2, 4100),
                                  ("emd_choice", None, None, 6000), ("step", None, 4, 9000),
                                  ("result", "ok:12,need:4,cash:1", None, 12000), ("tab", "list", None, 15000),
                                  ("feedback", "1", None, 20000), ("survey", "q1=2,q2=1,q3=0", None, 25000)]:
            self.assertEqual(self.post(ev=ev, val=val, step=step, ms=ms).status_code, 200)
        self.post(sid="other0001", tester="P02", ev="start", val="pick", ms=0)
        with mock.patch.dict(os.environ, {"ADMIN_TOKEN": "t"}):
            self.assertEqual(self.c.get("/api/admin/ut").status_code, 401)
            d = self.c.get("/api/admin/ut", headers={"X-Admin-Token": "t"}).json()
            csv_ = self.c.get("/api/admin/ut.csv", headers={"X-Admin-Token": "t"})
            ev_csv = self.c.get("/api/admin/ut.csv?kind=events", headers={"X-Admin-Token": "t"})
        t = d["totals"]
        self.assertEqual((t["testers"], t["sessions"], t["reached_result"], t["ai_ok"]), (2, 2, 1, 1))
        r = next(x for x in d["sessions"] if x["참가자"] == "P01")
        self.assertEqual(r["시작 방법"], "말로 설명")
        self.assertEqual(r["결과까지(초)"], 12)
        self.assertEqual(r["받을 수 있는 지원(건)"], 12)
        self.assertEqual(r["AI가 채운 칸 수"], 5)
        self.assertEqual((r["도움이 됐나요"], r["지원 찾기 쉬웠나요"], r["실제로 쓰겠나요"]), ("예", "그래요", "아니에요"))
        self.assertTrue(csv_.text.startswith("﻿참가자,"))   # 엑셀에서 한글 안 깨짐
        self.assertIn("attachment", csv_.headers["content-disposition"])
        self.assertEqual(len(ev_csv.text.strip().splitlines()), 12)   # 머리줄 + 11건

    def test_purge_90_days(self):
        from datetime import datetime, timedelta
        c = sqlite3.connect(":memory:")
        old = datetime.now(usertest.KST) - timedelta(days=91)
        usertest.log(c, "P01", "abc12345", "B", "start", None, "voice", 0, now=old)
        usertest.log(c, "P01", "abc12345", "B", "step", 2, None, 10)
        self.assertEqual(usertest.purge(c), 1)
        self.assertEqual(len(usertest.events(c)), 1)

    def test_screen_only_with_consent(self):
        self.assertIn("if (!UT || UT.ok !== '1') return;", HTML)
        self.assertIn('id="utYes"', HTML)
        self.assertIn("data-clarity-mask", HTML)
        self.assertIn("/api/admin/ut.csv?kind=", ADMIN)
        # 기록 값에 적은 글을 넣지 않음 — ut() 호출에 입력값(.value)을 넘기는 곳이 없어야 함
        self.assertFalse(re.search(r"ut\('[a-z_]+',[^)]*\.value", HTML))


if __name__ == "__main__":
    unittest.main()
