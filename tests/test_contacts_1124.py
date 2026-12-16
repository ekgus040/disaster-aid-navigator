"""11.24. 실사용 의견(40~50대 2명) — 따로 신청하는 지원에 바로가기·전화 연결

- 따로 신청(application.separate) 지원은 공식 전화·주소(contacts) 또는 주민 주소의 창구(local_office) 중 하나를 가짐
  (예외: G17 의약품 중복처방 예외 — 담당 기관 '-', G21 과태료 징수 유예 — '관계 행정청'으로 한 곳이 아님)
- 번호마다 출처·확인일, 번호 형식(국번 없는 3~4자리 또는 하이픈 번호)
- 시·도 한정 창구(경남신용보증재단)는 경남 주소에서만
- 화면: 번호는 tel: 링크(숫자만), 시·군·구 지원은 시·군청/행정복지센터 지도·전화
"""
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402

KB = json.loads((ROOT / "kb" / "programs.json").read_text(encoding="utf-8"))["programs"]
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
NO_CONTACT = {"G17", "G21"}
TEL = re.compile(r"^(\d{3,4}|\d{4}-\d{4}|0\d{1,2}-\d{3,4}-\d{4})$")


class ContactsKB(unittest.TestCase):
    def test_every_separate_program_has_a_way_to_reach(self):
        miss = [p["id"] for p in KB if p["application"]["separate"] and p["id"] not in NO_CONTACT
                and not p.get("contacts") and not p.get("local_office")]
        self.assertEqual(miss, [])

    def test_contact_format_and_source(self):
        for p in KB:
            for c in p.get("contacts", []):
                self.assertTrue(c.get("tel") or c.get("url"), p["id"])
                if c.get("tel"):
                    self.assertRegex(c["tel"], TEL, p["id"])
                if c.get("url"):
                    self.assertTrue(c["url"].startswith("https://"), p["id"])
                self.assertTrue(c["source"]["title"], p["id"])
                self.assertIn(c["source"]["date"], ("2026-11-24", "2026-11-25", "2026-11-26"), p["id"])   # 11.25. W10, 11.26. 거제시 부서별 문의처

    def test_known_numbers(self):
        by = {p["id"]: p for p in KB}
        tels = lambda pid: [c.get("tel") for c in by[pid]["contacts"]]
        self.assertEqual(tels("G15"), ["1588-3366", "1544-7777"])   # 삼성전자서비스·LG전자(외부 C 요청)
        self.assertEqual(tels("G09"), ["1599-1900"])                # 우체국예금 — 1588-1900 아님
        self.assertEqual(tels("N01"), ["1670-9512"])
        self.assertEqual(by["D02B"]["local_office"], "시·군청")
        self.assertEqual(by["D01"]["local_office"], "행정복지센터")


class ContactsAPI(unittest.TestCase):
    def view(self, sigungu, pid):
        from app.server import app
        r = TestClient(app).post("/api/analyze", json={"sigungu_code": sigungu, "target": "사업장", "damage_type": "침수",
                                                       "extra": {"is_business": True}, "as_of": "2026-09-05"})
        self.assertEqual(r.status_code, 200, r.text)
        return next((x["program"] for x in r.json()["results"] if x["program_id"] == pid), None)

    def test_regional_guarantee_only_in_gyeongnam(self):
        g = self.view("48310", "G08E")   # 거제
        self.assertIsNotNone(g)
        self.assertEqual([c["name"] for c in g["contacts"]], ["경남신용보증재단 보증상담 예약"])
        from app.server import _contacts
        g08e = next(p for p in KB if p["id"] == "G08E")
        self.assertEqual(_contacts(g08e, "47170"), [])   # 경북 주소에는 경남신보를 보이지 않음
        d = self.view("48310", "G08D")
        self.assertEqual(d["contacts"][0]["tel"], "1533-0100")


class ContactsUI(unittest.TestCase):
    def test_render(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        i = HTML.index("const telHref"); j = HTML.index("document.addEventListener('click', e => { const b = e.target.closest('.ctc-b')")
        esc = HTML[HTML.index("const esc ="):HTML.index("\n", HTML.index("const esc ="))]
        r = {"program_id": "G15", "program": {"method": "신청", "via_report": False, "local_office": None,
             "contacts": [{"name": "삼성전자서비스", "tel": "1588-3366", "url": None}]}}
        loc = {"program_id": "D02B", "program": {"method": "신청", "via_report": False, "local_office": "시·군청", "contacts": []}}
        js = (esc + "\nconst SIDO={'48':'경남'}; const META={areas:{'48310':{sigungu:'거제시'}}}; const LAST={sigungu_code:'48310', emd:'옥포1동'};\n"
              + HTML[i:j] + f"\nprocess.stdout.write(ctcHtml({json.dumps(r, ensure_ascii=False)}) + '\\n' + ctcHtml({json.dumps(loc, ensure_ascii=False)}));")
        out = subprocess.run([node, "-e", js], capture_output=True, text=True, check=True).stdout
        self.assertIn('href="tel:15883366"', out)
        self.assertIn("삼성전자서비스", out)
        self.assertIn("map.kakao.com/link/search/", out)
        self.assertIn("거제시청 전화·위치", out)

    def test_onestop_shows_only_ask_contacts(self):
        """피해 신고로 받는 지원은 '금액·대상 문의'(ask) 번호만, 지도·신고서 버튼은 없음(11.26.)."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        i = HTML.index("const telHref"); j = HTML.index("document.addEventListener('click', e => { const b = e.target.closest('.ctc-b')")
        esc = HTML[HTML.index("const esc ="):HTML.index("\n", HTML.index("const esc ="))]
        ask = {"program_id": "D02", "program": {"method": "신청", "via_report": True, "local_office": None,
               "contacts": [{"name": "거제시 건축과 안전건축팀(주택 침수 등)", "tel": "055-639-4713", "url": None, "ask": True}]}}
        none = {"program_id": "S26", "program": {"method": "원스톱", "via_report": False, "local_office": None, "contacts": []}}
        js = (esc + "\nconst SIDO={'48':'경남'}; const META={areas:{'48310':{sigungu:'거제시'}},event:{crisis:'자연재난'}}; const LAST={sigungu_code:'48310', emd:'옥포1동'};\n"
              + HTML[i:j] + f"\nprocess.stdout.write(ctcHtml({json.dumps(ask, ensure_ascii=False)}) + '|' + ctcHtml({json.dumps(none, ensure_ascii=False)}));")
        a, b = subprocess.run([node, "-e", js], capture_output=True, text=True, check=True).stdout.split("|")
        self.assertIn('href="tel:0556394713"', a)
        self.assertIn("금액·대상 문의", a)
        self.assertNotIn("map.kakao.com", a)
        self.assertEqual(b, "")


class GeojeDeptContacts(unittest.TestCase):
    """11.26. 거제시 재난대응과 회신 — 부서별 문의처는 거제 주소에서만, 피해 신고로 받는 지원에도."""
    WANT = {"D01": "055-639-3847", "D02": "055-639-4713", "D02B": "055-639-4713", "D04": "055-639-4713",
            "D05": "055-639-3715", "D07": "055-639-3715", "D03": "055-639-4115", "D03B": "055-639-4115"}

    def test_kb(self):
        by = {p["id"]: p for p in KB}
        for pid, tel in self.WANT.items():
            gj = [c for c in by[pid]["contacts"] if c.get("sigungu") == "48310"]
            self.assertEqual([c["tel"] for c in gj], [tel], pid)
            self.assertTrue(gj[0]["ask"], pid)

    def test_only_geoje_address(self):
        from app.server import _contacts
        by = {p["id"]: p for p in KB}
        self.assertEqual([c["tel"] for c in _contacts(by["D02"], "48310")], ["055-639-4713"])
        self.assertEqual(_contacts(by["D02"], "48220"), [])   # 통영 주소에는 거제시 부서를 보이지 않음


if __name__ == "__main__":
    unittest.main()
