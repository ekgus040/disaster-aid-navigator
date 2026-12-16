"""12.15. 성과공유회 당일 점검에서 나온 문제 — AI 답(전기요금·차량·안내 지역), 말 입력, 현황판."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ai import intake, rag  # noqa: E402
from engine.match import load_kb  # noqa: E402

EV = "EV-2026-08-GN-RAIN"
PROGRAMS, EVENTS = load_kb()
AREAS = EVENTS[EV]["areas"]


class FakeLLM:
    """뜻 검색 점수를 모두 1로 — 키워드 점수가 0이어도 뜻 검색으로 올라오던 상황을 재현."""
    def __init__(self, text="자동차 검사기간을 연장할 수 있어요. [1][판정]"):
        self.text = text

    def embed(self, _):
        return [1.0, 0.0]

    def chat(self, *a, **k):
        return self.text


def index(hybrid=False):
    chunks = rag.build_chunks(PROGRAMS, EVENTS, EV)
    if not hybrid:
        return rag.Index(chunks)
    emb = rag.Embedder(FakeLLM())
    emb.cache, emb.save = {}, lambda: None
    ix = rag.Index(chunks, emb)
    emb.warm(ix.texts)
    return ix


class Ask(unittest.TestCase):
    def test_electricity_wording_not_reversible(self):
        c = PROGRAMS["S26"]["criteria"]
        self.assertIn("침수·파손된 건축물은 1개월분 요금의 50% 감면", c)
        self.assertNotIn("(침수", c)   # 괄호 예외 문장을 '침수되지 않으면 전액 면제'로 거꾸로 풀었음

    def test_other_city_only_chunks_never_shown(self):
        for hybrid in (False, True):
            ix = index(hybrid)
            for q in ("차가 침수됐는데 지원되나요?", "자동차세 면제돼요?", "재산세 깎아 주나요?"):
                for c, _ in ix.search(q, k=40, sigungu="48220"):
                    self.assertTrue(c.get("areas") in (None, "*") or "48220" in c["areas"], (q, c["id"]))
                    self.assertNotIn("거제시 세무과에 제출", c["text"])
        ids = [c["id"] for c, _ in index(True).search("차가 침수됐는데 자동차세 면제돼요?", k=40, sigungu="48310")]
        self.assertIn("P:L02", ids)   # 거제 주민에게는 그대로
        self.assertIn("D:5", ids)

    def test_verdict_mark_removed(self):
        r = rag.answer("차가 침수됐는데 지원되나요?", index(), llm=FakeLLM(), sigungu="48220")
        self.assertNotIn("[판정]", r["answer"])
        self.assertIn("[1]", r["answer"])

    def test_area_question(self):
        ev = EVENTS[EV]
        for q in ("서울에서도 쓸 수 있나요?", "다른 지역도 되나요?", "부산은 안내 안 하나요?", "전국에서 쓸 수 있어요?"):
            r = rag.answer(q, index(), llm=FakeLLM("x"), event=ev)
            self.assertEqual(r["sources"][0]["id"], "AREA", q)
            self.assertIn("거제시·통영시", r["answer"])
        for q in ("서울 사는데 통영 집이 잠겼어요. 받을 수 있나요?", "세입자도 재난지원금 받을 수 있나요?", "주택 침수 지원금은 얼마예요?",
                  "다른 곳에 사는 집주인도 받나요?", "전부 합치면 얼마 받아요?"):
            self.assertFalse(rag.asks_area(q, ev), q)


class Intake(unittest.TestCase):
    def test_outside_region_is_told(self):
        for t, w in (("서울 강남구 역삼동에 사는데 반지하가 침수됐어요. 월세로 혼자 살아요", "서울은"), ("부산 해운대에서 카페 하는데 가게에 물이 들어왔어요", "부산은"),
                     ("경기도 안양시에 사는데 집이 잠겼어요", "경기도는")):
            d = intake.parse(t, AREAS)
            self.assertNotIn("sigungu_code", d["slots"])
            self.assertEqual(d["scope"], [])
            self.assertTrue(d["scope_notes"] and d["scope_notes"][0].startswith(w), (t, d["scope_notes"]))

    def test_no_notice_inside_region(self):
        for t in ("통영 광도면에 사는데 1층 거실까지 물이 찼어요. 세 들어 살고 가족은 세 명이에요", "서울에 사는데 통영 광도면 집이 잠겼어요",
                  "집이 물에 잠겼어요", "요즘 경기가 안 좋은데 가게가 잠겼어요", "경남에 사는데 집이 침수됐어요"):
            self.assertEqual(intake.parse(t, AREAS)["scope_notes"], [], t)

    def test_every_event_region_is_not_flagged(self):
        for ev in EVENTS.values():
            for a in ev["areas"].values():
                d = intake.parse(f"{a['sigungu']}에 사는데 집이 잠겼어요", ev["areas"])
                self.assertFalse(any("안내 지역이 아니" in n for n in d["scope_notes"]), a["sigungu"])

    def test_restaurant_kitchen_is_business(self):
        d = intake.parse("거제 고현동에서 식당 하는데 주방까지 잠겼어요", AREAS)
        self.assertEqual(d["slots"]["target"]["value"], "사업장")
        self.assertEqual(intake.parse("주방까지 물이 찼어요", AREAS)["slots"]["target"]["value"], "주택")
        both = intake.parse("식당도 잠기고 집 안방도 잠겼어요", AREAS)   # 둘 다 피해면 전처럼 고르게 함
        self.assertNotIn("target", both["slots"])


class Dashboard(unittest.TestCase):
    def test_tongyeong_reports(self):
        f = json.loads((ROOT / "kb" / "foi_reports.json").read_text(encoding="utf-8"))[EV]["48220"]
        self.assertEqual(sum(f["by_emd"].values()), f["total"])
        self.assertEqual(f["total"], 3396)
        self.assertEqual(sum(v for k, v in f["by_emd"].items() if k[-1] in "읍면"), 1944)   # 회신: 읍·면 1,944 / 동 1,452
        self.assertEqual(set(f["by_emd"]), set(AREAS["48220"]["emd"]))

    def test_no_server_setting_names_in_public_status(self):
        from fastapi.testclient import TestClient
        from app.server import app
        t = TestClient(app).get("/api/data-status").text
        for k in ("FLOOD_TRACE_KEY", "RELIEF_REPORT_KEY", "DISASTER_MSG_KEY"):
            self.assertNotIn(k, t)


if __name__ == "__main__":
    unittest.main()
