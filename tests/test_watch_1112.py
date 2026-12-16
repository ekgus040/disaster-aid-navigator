"""선포 자동 감지 (11.12.) — 피드 → '특별재난지역 선포' 글만 → AI ⑥ 초안 → 승인 대기함(반영은 하지 않음).

네트워크 없이 가짜 피드로 확인: 관련 글만 고르는지, 이미 반영된 선포는 '반영됨'으로, 게시일과 먼 선포일은 옛 재난에 붙이지 않는지,
요약만 있는 피드는 원문 페이지에서 본문을 읽는지, 같은 글을 두 번 넣지 않는지, 피드 오류는 기록만 하는지.
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402
from match import load_kb  # noqa: E402

from app import watch  # noqa: E402

FIRE_0327_BODY = ("한덕수 대통령 권한대행은 27일 산불 피해가 심각한 경상북도 안동시, 청송군, 영양군, 영덕군을 특별재난지역으로 추가 선포했다. "
                  "앞서 정부는 22일 경남 산청군에 이어 24일 울산 울주군·경북 의성군·경남 하동군을 특별재난지역으로 선포한 바 있다. " * 2)
RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>행정안전부 보도자료</title>
<item><title>경북 안동·청송·영양·영덕 산불 피해 관련, 특별재난지역 추가 선포</title><link>https://www.korea.kr/briefing/pressReleaseView.do?newsId=1</link>
<guid>n1</guid><pubDate>Thu, 27 Mar 2025 15:00:00 +0900</pubDate><description><![CDATA[<p>{body}</p>]]></description></item>
<item><title>행정안전부, 핼러윈 인파 관리 특별대책</title><link>https://www.korea.kr/x/2</link><guid>n2</guid><pubDate>Mon, 20 Oct 2025 09:00:00 +0900</pubDate><description>인파 관리</description></item>
<item><title>울주 산불 피해 관련 특별재난지역 선포</title><link>https://www.korea.kr/x/3</link><guid>n3</guid><pubDate>Tue, 24 Mar 2026 10:00:00 +0900</pubDate>
<description>요약만 있음</description></item>
</channel></rss>""".replace("{body}", FIRE_0327_BODY)
PAGE3 = ("<html><nav>메뉴</nav><article><h1>울주 산불 피해 관련 특별재난지역 선포</h1><p>대통령은 24일 울산광역시 울주군을 특별재난지역으로 선포했다.</p>"
         "<p>" + "피해 복구 지원 내용 " * 30 + "</p></article><script>x()</script></html>")
ATOM = """<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>t</title>
<entry><title>거제·통영 호우 피해 특별재난지역 선포</title><link href="https://www.mois.go.kr/a/9"/><id>a9</id><published>2026-08-21T18:00:00+09:00</published>
<summary>정부는 21일 경상남도 거제시와 통영시 일부를 특별재난지역으로 선포했다.</summary></entry></feed>"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.env = {k: os.environ.get(k) for k in ("DECL_WATCH_STATE", "DECL_FEEDS", "LAYER2_EDITS", "ALLOW_OPEN_ADMIN", "ADMIN_TOKEN", "LOCAL_FEEDS")}
        os.environ.update(DECL_WATCH_STATE=str(Path(self.tmp) / "w.json"), DECL_FEEDS="https://feed.test/rss", LOCAL_FEEDS="off",   # 지자체 게시판(11.21.)은 test_demo_data_1121에서
                          LAYER2_EDITS=str(Path(self.tmp) / "l2.json"), ALLOW_OPEN_ADMIN="1")
        os.environ.pop("ADMIN_TOKEN", None)
        self.events = load_kb()[1]

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    @staticmethod
    def fetcher(pages):
        def f(url):
            if url not in pages:
                raise OSError(f"없는 주소 {url}")
            return pages[url].encode("utf-8")
        return f


class Parse(Base):
    def test_rss_and_atom(self):
        r = watch.parse_feed(RSS.encode())
        self.assertEqual(len(r), 3)
        self.assertEqual((r[0]["guid"], r[0]["pub"]), ("n1", "2025-03-27"))
        a = watch.parse_feed(ATOM.encode())
        self.assertEqual((a[0]["link"], a[0]["pub"]), ("https://www.mois.go.kr/a/9", "2026-08-21"))

    def test_unsafe_link_dropped(self):
        bad = RSS.replace("https://www.korea.kr/x/2", "javascript:alert(1)")
        self.assertEqual(watch.parse_feed(bad.encode())[1]["link"], "")

    def test_relevant_and_text(self):
        self.assertTrue(watch.relevant("울산·경북·경남 산불 피해 관련, 특별재난지역 추가 선포"))
        self.assertFalse(watch.relevant("특별재난지역 복구계획 확정"))
        t = watch.to_text(PAGE3)
        self.assertIn("울주군을 특별재난지역으로 선포", t)
        self.assertNotIn("메뉴", t)
        self.assertNotIn("x()", t)


class Run(Base):
    def test_pipeline(self):
        pages = {"https://feed.test/rss": RSS, "https://www.korea.kr/x/3": PAGE3}
        r = watch.run(self.events, fetcher=self.fetcher(pages), now=datetime(2026, 11, 12, 9, 0))
        self.assertEqual(len(r["new"]), 2)                       # 핼러윈 글은 제외
        box = {x["title"][:4]: x for x in watch.inbox(self.events)["items"]}
        fire = box["경북 안"]
        self.assertEqual(fire["status"], "applied")              # 3.27. 선포는 이미 원문 대조로 반영돼 있음
        m = fire["matches"][0]
        self.assertEqual((m["event_id"], m["data"]["date"]), ("EV-2025-03-YN-FIRE", "2025-03-27"))
        self.assertEqual({x["sigungu_code"] for x in m["data"]["scope"]}, {"47170", "47750", "47760", "47770"})
        self.assertTrue(m["data"]["source"]["official"])          # korea.kr 원문
        ulju = box["울주 산"]                                     # 2026년 글 — 요약만 있어 원문 페이지를 읽었지만
        self.assertIn("울주군을 특별재난지역으로 선포", ulju["text"])
        self.assertEqual((ulju["status"], ulju["matches"]), ("new_event", []))   # 2025 산불(게시일과 1년 차이)에 붙지 않음
        again = watch.run(self.events, fetcher=self.fetcher(pages), now=datetime(2026, 11, 12, 9, 30))
        self.assertEqual(again["new"], [])                       # 같은 글은 한 번만

    def test_pending_then_dismiss(self):
        pages = {"https://feed.test/rss": ATOM.replace("21일 경상남도 거제시와 통영시 일부", "21일 경상남도 통영시 산양읍")}
        os.environ["DECL_FEEDS"] = "https://feed.test/rss"
        watch.run(self.events, fetcher=self.fetcher(pages), now=datetime(2026, 11, 12))
        box = watch.inbox(self.events)
        item = box["items"][0]
        self.assertEqual(item["status"], "pending")              # 반영된 선포와 범위가 다름 → 승인 대기
        self.assertEqual(box["pending"], 1)
        self.assertEqual(item["matches"][0]["event_id"], "EV-2026-08-GN-RAIN")
        self.assertEqual(json.loads(Path(os.environ["LAYER2_EDITS"]).read_text())["edits"] if Path(os.environ["LAYER2_EDITS"]).exists() else [], [])   # 반영은 안 함
        watch.dismiss(item["id"], "시험")
        self.assertEqual(watch.inbox(self.events)["pending"], 0)

    def test_feed_error_recorded(self):
        r = watch.run(self.events, fetcher=self.fetcher({}), now=datetime(2026, 11, 12))
        f = r["feeds"]["https://feed.test/rss"]
        self.assertFalse(f["ok"])
        self.assertIn("없는 주소", f["error"])


BOARD = """<html><body><nav>행정안전부 메뉴 거제시 통영시</nav><table><thead><tr><th>번호</th><th>제목</th><th>등록일</th></tr></thead><tbody>
<tr><td>16207</td><td class="l"><a href="/frt/bbs/type010/commonSelectBoardArticle.do;jsessionid=abc.node40?bbsId=BBSMSTR_000000000008&amp;nttId=130882">고속도로 대설 복합재난 대응역량 강화한다</a></td><td>2026.11.11.</td></tr>
<tr><td>16100</td><td class="l"><a href="/frt/bbs/type010/commonSelectBoardArticle.do;jsessionid=abc.node40?bbsId=BBSMSTR_000000000008&amp;nttId=116642">경북 안동·청송·영양·영덕 산불 피해 관련, 특별재난지역 추가 선포</a></td><td>2025.03.27.</td></tr>
</tbody></table></body></html>"""
ARTICLE = ("<html><nav>" + "메뉴 " * 400 + "</nav><div>경북 안동·청송·영양·영덕 산불 피해 관련, 특별재난지역 추가 선포</div><div>" + FIRE_0327_BODY + "</div></html>")
MOIS_RSS = RSS.replace("https://www.korea.kr/briefing/pressReleaseView.do?newsId=1",
                       "https://www.mois.go.kr/frt/bbs/type010/commonSelectBoardArticle.do?bbsId=BBSMSTR_000000000008&amp;nttId=116642")


class BoardList(Base):
    """행안부 보도자료 게시판 목록(HTML) — RSS가 안 될 때. RSS와 같은 글(nttId)은 한 번만(11.13.)."""
    LIST = "https://www.mois.go.kr/frt/bbs/type010/commonSelectBoardList.do?bbsId=BBSMSTR_000000000008"
    ART = "https://www.mois.go.kr/frt/bbs/type010/commonSelectBoardArticle.do?bbsId=BBSMSTR_000000000008&nttId=116642"

    def test_parse(self):
        r = watch.parse_any(BOARD.encode(), self.LIST)
        self.assertEqual(len(r), 2)
        self.assertEqual(r[1]["link"], self.ART)            # jsessionid 빼고 절대 주소
        self.assertEqual(r[1]["pub"], "2025-03-27")
        self.assertEqual(watch.item_key(r[1]), "ntt:116642")

    def test_board_only_and_dedupe_with_rss(self):
        os.environ["DECL_FEEDS"] = f"https://feed.test/broken-rss,{self.LIST},https://feed.test/rss"
        pages = {self.LIST: BOARD, self.ART: ARTICLE, "https://feed.test/rss": MOIS_RSS, "https://www.korea.kr/x/3": PAGE3}
        r = watch.run(self.events, fetcher=self.fetcher(pages), now=datetime(2026, 11, 13))
        self.assertFalse(r["feeds"]["https://feed.test/broken-rss"]["ok"])   # RSS 오류여도 게시판 목록으로 감지
        box = watch.inbox(self.events)["items"]
        fire = [x for x in box if "안동" in x["title"]]
        self.assertEqual(len(fire), 1)                         # 게시판·RSS 양쪽에 있어도 한 건
        self.assertEqual(fire[0]["status"], "applied")         # 원문 페이지(메뉴 건너뛰고 제목부터)에서 3.27. 선포 읽음
        self.assertIn("안동시, 청송군", fire[0]["text"])


class WholeAreaExpansion(Base):
    def test_partial_to_whole(self):
        """'통영시 전역 추가 선포 — 앞서 산양읍·봉평동' → 통영 전역(앞서 문장의 읍·면을 이번 범위로 착각하지 않음)."""
        from ai.declaration import draft
        t = ("통영 산양읍 호우 피해 특별재난지역 추가 선포\n정부는 9월 4일 경상남도 통영시 전역을 특별재난지역으로 추가 선포했다. "
             "앞서 8월 21일 거제시 전역과 통영시 산양읍·봉평동을 선포한 바 있다.")
        d = draft(t, self.events["EV-2026-08-GN-RAIN"], "x", "https://www.mois.go.kr/a")
        self.assertEqual(d["data"]["scope"], [{"sigungu_code": "48220", "emd": "*"}])
        self.assertEqual(d["dropped"], ["거제시"])
        self.assertEqual(watch.same_as(self.events["EV-2026-08-GN-RAIN"], d["data"])["date"], "2026-09-04")


class Api(Base):
    def test_endpoints(self):
        from app.server import app
        c = TestClient(app)
        orig = watch.fetch
        watch.fetch = self.fetcher({"https://feed.test/rss": RSS, "https://www.korea.kr/x/3": PAGE3})
        try:
            r = c.post("/api/admin/watch/run", json={})
        finally:
            watch.fetch = orig
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["new"]), 2)
        self.assertEqual(c.get("/api/admin/watch").json()["pending"], 0)
        self.assertIn("watch", c.get("/api/admin/status").json())
        self.assertEqual(c.post("/api/admin/watch/dismiss", json={"id": "W9999"}).status_code, 404)
        self.assertEqual(c.post("/api/admin/watch/dismiss", json={"id": "bad"}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
