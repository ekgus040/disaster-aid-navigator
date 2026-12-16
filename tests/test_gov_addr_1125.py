"""11.25. 독립 채점 감점 요인 보강
- 지자체 현황판이 모의 데이터뿐 → 거제시 정보공개 회신(실제 피해 신고 14,275건, 읍·면·동별)을 나란히
- 도로명주소 API 성공률 85.7% → 검색어 문제는 실패로 세지 않음, 연결 끊김 한 번 더 시도, 안 되면 적은 글에서 읍·면·동 찾기
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
import address  # noqa: E402
from app import insight  # noqa: E402

FOI = json.loads((ROOT / "kb" / "foi_reports.json").read_text(encoding="utf-8"))
GOV = (ROOT / "web" / "gov.html").read_text(encoding="utf-8")
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")


class FoiData(unittest.TestCase):
    def test_geoje_totals_match_reply(self):
        g = FOI["EV-2026-08-GN-RAIN"]["48310"]
        self.assertEqual(sum(g["by_emd"].values()), g["total"])
        self.assertEqual(g["total"], 14275)
        myeon = sum(v for k, v in g["by_emd"].items() if k.endswith("면"))
        self.assertEqual((myeon, g["total"] - myeon), (9840, 4435))

    def test_emd_names_are_event_areas(self):
        ev = {e["id"]: e for e in json.loads((ROOT / "kb" / "events.json").read_text(encoding="utf-8"))["events"]}
        self.assertEqual(set(FOI["EV-2026-08-GN-RAIN"]["48310"]["by_emd"]), set(ev["EV-2026-08-GN-RAIN"]["areas"]["48310"]["emd"]))

    def test_dashboard_carries_reports(self):
        import sqlite3
        c = sqlite3.connect(":memory:")
        insight.ensure(c)
        c.execute("CREATE TABLE IF NOT EXISTS subscribers (id INTEGER PRIMARY KEY, phone TEXT, profile TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS notifications (subscriber INTEGER, kind TEXT, dry_run INTEGER)")
        from datetime import date
        d = insight.dashboard(c, "48310", date(2026, 9, 5))
        self.assertEqual(d["foi"]["total"], 14275)
        self.assertEqual({r["emd"]: r["reported"] for r in d["emd"]}["거제면"], 2300)
        self.assertEqual(d["emd"][0]["emd"], "거제면")   # 조회가 없으면 실제 신고가 많은 곳부터
        t = insight.dashboard(c, "48220", date(2026, 9, 5))
        self.assertEqual(t["foi"]["total"], 3396)   # 통영 정보공개 회신(2026.11.30.)
        self.assertEqual({r["emd"]: r["reported"] for r in t["emd"]}["산양읍"], 1178)

    def test_page_shows_column_and_source(self):
        self.assertIn("실제 피해 신고 접수 (정보공개 회신)", GOV)
        self.assertIn('<th style="text-align:center">실제 신고</th>', GOV)
        self.assertIn('id="foiNote"', GOV)


class AddressFallback(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        self.tmp.close()
        os.environ["COLLECT_LOG"] = self.tmp.name

    def tearDown(self):
        os.environ.pop("COLLECT_LOG", None)
        os.unlink(self.tmp.name)

    def test_clean(self):
        self.assertEqual(address.clean("통영시  도남로 347!!#"), "통영시 도남로 347")

    def test_guess(self):
        g = lambda q: [(x["sigungu"], x["emd"]) for x in address.guess(q)]
        self.assertEqual(g("통영시 광도면 죽림리 123"), [("통영시", "광도면")])
        self.assertEqual(g("도남동"), [("통영시", "봉평동")])          # 법정동 → 행정동
        self.assertEqual(g("거제 옥포동"), [("거제시", None)])          # 1·2동에 걸침 → 화면에서 고름
        self.assertEqual(g("서울 강남구"), [])
        self.assertTrue(all(x["needs_check"] for x in address.guess("고현동")))

    def _resp(self, code, juso=None):
        body = json.dumps({"results": {"common": {"errorCode": code, "errorMessage": "msg"}, "juso": juso or []}}).encode()
        m = mock.MagicMock()
        m.__enter__.return_value.read.return_value = body
        return m

    def test_input_error_not_counted_as_failure(self):
        from engine import collectlog
        with mock.patch.object(address, "_key", return_value="k"), \
             mock.patch("urllib.request.urlopen", return_value=self._resp("E0006")):
            with self.assertRaises(address.InputError):
                address.search("경상남도")
        s = collectlog.load()["도로명주소 API"]
        self.assertEqual((s["fail"], s.get("input_err")), (0, 1))

    def test_system_error_still_failure(self):
        from engine import collectlog
        with mock.patch.object(address, "_key", return_value="k"), \
             mock.patch("urllib.request.urlopen", return_value=self._resp("-999")):
            with self.assertRaises(RuntimeError):
                address.search("통영시 도남로 347")
        self.assertEqual(collectlog.load()["도로명주소 API"]["fail"], 1)

    def test_retry_once_on_timeout(self):
        calls = [TimeoutError("t"), self._resp("0", [{"admCd": "4822025000", "emdNm": "광도면"}])]
        with mock.patch.object(address, "_key", return_value="k"), \
             mock.patch("urllib.request.urlopen", side_effect=calls):
            self.assertEqual(len(address.search("통영시 광도면 죽림")), 1)

    def test_endpoint_falls_back_to_guess(self):
        from fastapi.testclient import TestClient
        from app.server import app
        c = TestClient(app)
        with mock.patch.object(address, "search", side_effect=OSError("down")):
            r = c.post("/api/address", json={"q": "통영시 광도면 어딘가"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()[0]["emd"], "광도면")
        with mock.patch.object(address, "search", side_effect=OSError("down")):
            self.assertEqual(c.post("/api/address", json={"q": "서울 강남구 테헤란로"}).status_code, 503)
        with mock.patch.object(address, "search", return_value=[]):
            self.assertEqual(c.post("/api/address", json={"q": "없는길 999"}).json(), [])

    def test_empty_result_message(self):
        self.assertIn("if (!d.length) { $('#addrErr').textContent = \"주소를 찾지 못했어요.", HTML)


if __name__ == "__main__":
    unittest.main()
