"""11.21. 시연 화면·데이터 수집 보강.

- 지난 재난 시연: 추천 예시(정답셋 조건)가 /api/meta로 나가고 모두 판정되는지, 한 줄 안내, 시·군 전역 지역 주소의 동 이름 처리
- 원문 확인 66/66(L03 통영시 보도자료·조례)
- 지자체 게시판(통영 <li>·거제 <tr>) 새 글 중 재난 관련만 '지자체 공고 확인'으로
- 긴급재난문자(DSSP-IF-00247) 정규화·캐시, 수집 현황 표시(지난 실패 숨김, 위기 데이터 '비어 있음')
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402
from match import load_kb  # noqa: E402

from app import watch  # noqa: E402
from app.server import app, norm_emd  # noqa: E402
from engine import disaster_msg  # noqa: E402

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
DATA = (ROOT / "web" / "data.html").read_text(encoding="utf-8")
KST = timezone(timedelta(hours=9))

TY_LIST = """<div class="list1f1t3i1"><ul class="lst1">
<li class="li1"><div class="wrap1"><a href="?amode=view&amp;not_ancmt_mgt_no=51997&amp;" class="a1"><span class="wrap1texts">
<strong class="t1">2026년 호우피해 주택 재산세 감면 신청 안내 공고</strong><i class="wrap1t3"><span class="t3">고시번호 : 통영시 공고 제2026-2209호</span>
<span class="t3">등록일 : 2026-11-20</span></i></span></a></div></li>
<li class="li1"><div class="wrap1"><a href="?amode=view&amp;not_ancmt_mgt_no=51996&amp;" class="a1"><span class="wrap1texts">
<strong class="t1">통영시 연화도 마을버스 운송사업자 모집 공고 알림</strong><i class="wrap1t3"><span class="t3">등록일 : 2026-11-20</span></i></span></a></div></li>
</ul></div>"""
GJ_LIST = """<table><tbody>
<tr><td>43113</td><td class="title"><a href="/index.geoje?menuCd=DOM_000008902001002001&amp;m=D&amp;idx=71292&amp;startPage=1">호우 피해 지방세 납부기한 연장 공고</a></td><td>세무과</td><td>2026.11.21</td>
<td><a href="/board/download.geoje?boardId=X&amp;dataSid=1&amp;fileSid=2">첨부</a></td></tr>
<tr><td>43112</td><td class="title"><a href="/index.geoje?menuCd=DOM_000008902001002001&amp;m=D&amp;idx=71291&amp;startPage=1">민방위 교육 통지서 반송에 따른 공시송달 공고(피해 없음)</a></td><td>옥포2동</td><td>2026.11.20</td></tr>
</tbody></table>"""


class DemoSamples(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app)

    def test_samples_in_meta_and_all_analyze(self):
        for eid in ("EV-2025-07-GN-RAIN", "EV-2020-09-TYPHOON", "EV-2025-03-YN-FIRE"):
            m = self.c.get("/api/meta", params={"event": eid}).json()
            self.assertGreaterEqual(len(m["samples"]), 3, eid)
            self.assertTrue(m["event"]["demo_line"] and len(m["event"]["demo_line"]) < 80)   # 한 줄
            dates = {p["date"] for p in m["presets"]}
            for s in m["samples"]:
                self.assertIn(s["body"]["as_of"], dates)           # 기준일 버튼과 같은 날짜
                r = self.c.post("/api/analyze", json={**s["body"], "event_id": eid})
                self.assertEqual(r.status_code, 200, s["label"])

    def test_samples_show_declaration_change(self):
        """'같은 집 · 추가 선포 뒤' 예시는 앞 예시보다 확인 가능한 지원이 늘어남"""
        m = self.c.get("/api/meta", params={"event": "EV-2025-07-GN-RAIN"}).json()
        ok = lambda s: sum(x["status"] == "현재 확인 가능" for x in self.c.post("/api/analyze", json={**s["body"], "event_id": "EV-2025-07-GN-RAIN"}).json()["results"])  # noqa: E731
        before, after = m["samples"][1], m["samples"][2]
        self.assertLess(ok(before), ok(after))

    def test_operating_event_has_no_samples(self):
        m = self.c.get("/api/meta").json()
        self.assertEqual(m["samples"], [])
        self.assertIsNone(m["event"]["demo_line"])

    def test_whole_county_area_drops_dong_name(self):
        """진주(시 전역 선포, 읍·면·동 목록 없음) 주소 검색의 동 이름이 422가 되지 않게"""
        self.assertEqual(norm_emd("48170", "가호동", "EV-2025-07-GN-RAIN"), "")
        r = self.c.post("/api/analyze", json={"event_id": "EV-2025-07-GN-RAIN", "sigungu_code": "48170", "emd": "가호동", "target": "주택",
                                               "damage_type": "침수", "extra": {}, "as_of": "2025-08-07"})
        self.assertEqual(r.status_code, 200)

    def test_page_wiring(self):
        for frag in ("function renderSamples", "data-smp", "function demoAlert", "id=\"ldDemo\"", "get('ev')", "demo_line"):
            self.assertIn(frag, HTML)
        self.assertNotIn("if (META.event.demo) return '';\n  return `<div${inner", HTML)   # 피해 기록지는 시연에서도
        self.assertNotIn("['#nlSec', '#addrSec', '#subBox'].forEach", HTML)              # 말로 설명·주소·알림 숨기지 않음


class Verified66(unittest.TestCase):
    def test_all_verified(self):
        programs, _ = load_kb()
        self.assertEqual({p["verification"]["status"] for p in programs.values()}, {"verified"})
        l03 = programs["L03"]["verification"]["sources"]
        self.assertTrue(any("tongyeong.go.kr" in s["url"] and s.get("official") for s in l03))


class LocalBoards(unittest.TestCase):
    def test_parse_tongyeong_li(self):
        items = watch.parse_html_list(TY_LIST, "https://www.tongyeong.go.kr/00852/00853/00858.web")
        self.assertEqual([i["title"] for i in items][0], "2026년 호우피해 주택 재산세 감면 신청 안내 공고")
        self.assertEqual(items[0]["pub"], "2026-11-20")
        self.assertIn("not_ancmt_mgt_no=51997", items[0]["link"])
        self.assertEqual(watch.item_key(items[0]), "www.tongyeong.go.kr:not_ancmt_mgt_no=51997")

    def test_parse_geoje_tr_skips_download(self):
        items = watch.parse_html_list(GJ_LIST, "https://www.geoje.go.kr/index.geoje?menuCd=DOM_000008902001002001")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["pub"], "2026-11-21")
        self.assertTrue(all("download" not in i["link"] for i in items))

    def test_relevance(self):
        self.assertTrue(watch.relevant_local("호우 피해 지방세 납부기한 연장 공고"))
        self.assertFalse(watch.relevant_local("민방위 교육 통지서 반송에 따른 공시송달 공고(피해 없음)"))
        self.assertFalse(watch.relevant_local("통영시 연화도 마을버스 운송사업자 모집 공고 알림"))

    def test_run_puts_local_items(self):
        tmp = tempfile.mkdtemp()
        env = {k: os.environ.get(k) for k in ("DECL_WATCH_STATE", "DECL_FEEDS", "LOCAL_FEEDS")}
        os.environ.update(DECL_WATCH_STATE=str(Path(tmp) / "w.json"), DECL_FEEDS="https://feed.test/rss",
                          LOCAL_FEEDS="https://ty.test/list,https://gj.test/list")
        try:
            pages = {"https://feed.test/rss": "<rss><channel></channel></rss>", "https://ty.test/list": TY_LIST, "https://gj.test/list": GJ_LIST}
            f = lambda u: pages[u].encode("utf-8")  # noqa: E731
            r = watch.run(load_kb()[1], fetcher=f, now=datetime(2026, 11, 21, 10, tzinfo=KST))
            self.assertEqual(len(r["new"]), 2)   # 재산세 감면·납부기한 연장만
            ib = watch.inbox(load_kb()[1])
            self.assertEqual(ib["local"], 2)
            self.assertTrue(all(x["status"] == "local" and x["matches"] == [] for x in ib["items"]))
            self.assertTrue(all(v["ok"] for v in ib["local_feeds"].values()))
            r2 = watch.run(load_kb()[1], fetcher=f, now=datetime(2026, 11, 21, 10, 30, tzinfo=KST))
            self.assertEqual(r2["new"], [])     # 같은 글은 한 번만
        finally:
            for k, v in env.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


class FakeMsg:
    def __init__(self, rows):
        self.rows = rows

    def available(self):
        return True

    def fetch(self, since):
        return self.rows


class DisasterMsgs(unittest.TestCase):
    ROWS = {"header": {"resultCode": "00"}, "body": [
        {"SN": "1", "CRT_DT": "2026/08/19 09:10:00", "MSG_CN": "[통영시청] 호우 피해 주택은 8.28.까지 읍면동 행정복지센터에 피해 신고 바랍니다", "RCPTN_RGN_NM": "경상남도 통영시", "EMRG_STEP_NM": "안전안내", "DST_SE_NM": "호우"},
        {"SN": "2", "CRT_DT": "2026/08/16 05:00:00", "MSG_CN": "[거제시청] 호우경보 발효 중, 저지대 침수 주의", "RCPTN_RGN_NM": "경상남도 거제시", "EMRG_STEP_NM": "안전안내", "DST_SE_NM": "호우"},
        {"SN": "3", "CRT_DT": "2026/08/16 06:00:00", "MSG_CN": "[창원시청] 하천 출입 금지", "RCPTN_RGN_NM": "경상남도 창원시", "EMRG_STEP_NM": "안전안내", "DST_SE_NM": "호우"}]}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()) / "m.json"
        self.orig = disaster_msg.CACHE
        disaster_msg.CACHE = self.tmp

    def tearDown(self):
        disaster_msg.CACHE = self.orig

    def test_normalize_and_cache(self):
        now = datetime(2026, 8, 20, 9, tzinfo=KST)
        d = disaster_msg.load(now, FakeMsg(disaster_msg._rows(self.ROWS)))
        self.assertTrue(d["available"])
        self.assertEqual([m["sn"] for m in d["messages"]], ["1", "2"])   # 창원 제외, 최신 먼저
        self.assertTrue(d["messages"][0]["support"]); self.assertFalse(d["messages"][1]["support"])
        self.assertEqual(disaster_msg.recent(d, "48220", support_only=True)[0]["sn"], "1")
        # 1시간 안에는 다시 부르지 않음
        d2 = disaster_msg.load(now + timedelta(minutes=10), FakeMsg([]))
        self.assertEqual(len(d2["messages"]), 2)

    def test_no_key(self):
        d = disaster_msg.load(datetime(2026, 8, 20, tzinfo=KST), disaster_msg.DisasterMsgClient(key=""))
        self.assertFalse(d["available"])


class DataStatus(unittest.TestCase):
    def test_sources_and_waiting(self):
        d = TestClient(app).get("/api/data-status").json()
        names = [s["name"] for s in d["sources"]]
        self.assertIn("긴급재난문자 API", names)
        self.assertIn("지자체 고시·공고·새소식 게시판", names)
        crisis = next(s for s in d["sources"] if s["name"] == "위기 데이터 API")
        self.assertIn("비어 있음", crisis["waiting"])
        self.assertEqual(d["kb"]["verified"], d["kb"]["programs"])

    def test_old_failure_hidden(self):
        self.assertIn("const down = s =>", DATA)
        self.assertNotIn("최근 실패 ${ago(s.last_fail)}", DATA)


if __name__ == "__main__":
    unittest.main()


class BigText(unittest.TestCase):
    """운영자 화면·지자체 현황판 — 본문 16px 이상, 운영자 화면은 탭으로 나누고 설명은 접음(11.21.)"""

    def test_admin(self):
        a = (ROOT / "web" / "admin.html").read_text(encoding="utf-8")
        self.assertIn("font-size:16px;line-height:1.6", a)
        for t in ("todo", "setup", "read", "alert", "test", "conn"):
            self.assertIn(f'data-tab-btn="{t}"', a)
            self.assertIn(f'data-tab="{t}"', a)
        self.assertGreaterEqual(a.count('<details class="help">'), 6)
        for i in ("sPend", "sLocal", "sWx", "sUt"):
            self.assertIn(f'id="{i}"', a)

    def test_gov(self):
        g = (ROOT / "web" / "gov.html").read_text(encoding="utf-8")
        self.assertIn("font-size:16px;line-height:1.6", g)
        self.assertNotRegex(g, r"font-size:1[0-2]px")
