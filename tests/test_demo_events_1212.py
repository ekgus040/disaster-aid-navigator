"""지난 재난 3건 구체화·AI 질문 금액 답(12.12. 성과공유회 부스 대비)

- AI 질문 '주택 침수 지원금은 얼마예요?'에 '지원 100%입니다'라고 답하던 문제 — 근거에 기준 금액(지난 재난은 당시 기준)을 붙임
- '전부 합치면 얼마?'는 판정 엔진 합계(결과 화면과 같은 값)를 근거로
- 지난 재난 첫 화면 개요(피해 규모·그때 바뀐 지원), 세입자·가게·농업 추천 예시
- 2025 산불 간접지원 근거를 부처 원문(정책브리핑·복지부 보도자료)으로 확인 — 건보료·국세·지방세·통신·심리·공공임대
"""
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402
from match import AVAILABLE, NEED_INFO, Profile, load_kb, match  # noqa: E402
from ai import rag  # noqa: E402
from app import server  # noqa: E402

RAIN26, RAIN25, TY20, FIRE = "EV-2026-08-GN-RAIN", "EV-2025-07-GN-RAIN", "EV-2020-09-TYPHOON", "EV-2025-03-YN-FIRE"
C = TestClient(server.app)


class FakeLLM:
    def __init__(self):
        self.user = ""

    def available(self):
        return True

    def chat(self, system, user, **kw):
        self.user = user
        return "근거대로 안내해요 [1]"


def ask(ev, ctx, q):
    llm = FakeLLM()
    with mock.patch.object(server, "_llm_or_none", return_value=llm):
        r = C.post("/api/ask", json={"question": q, "event_id": ev, "ctx": {**ctx, "event_id": ev}})
    assert r.status_code == 200, r.text
    return llm.user, r.json()


OWN = {"is_resident": True, "is_owner": True, "is_tenant": False}
TEN = {"is_resident": True, "is_owner": False, "is_tenant": True}


class AskAmounts(unittest.TestCase):
    def test_amount_text(self):
        programs, events = load_kb()
        self.assertIn("세대당 350만 원", rag.amount_text(programs["D02"]))
        self.assertIn("700만 원", rag.amount_text(programs["D02"], events[RAIN25]))           # 2025 호우 당시 상향
        self.assertIn("미확인", rag.amount_text(programs["D04"], events[TY20]))              # 2020 세입자 — 당시 단가 못 찾음
        self.assertIn("6,000만 원", rag.amount_text(programs["D02B"], events[FIRE]))
        self.assertIn("소상공인 300만 원", rag.amount_text(programs["D03"]))

    def test_flood_amount_now(self):
        u, _ = ask(RAIN26, {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수",
                            "extra": {**TEN, "household_size": 3}, "as_of": "2026-09-05"}, "주택 침수 지원금은 얼마예요?")
        self.assertIn("기준 금액 350만 원", u)
        self.assertIn("'지원 100%·30%' 같은 비율은 금액이 아니라", rag.SYSTEM)

    def test_flood_amount_2025(self):
        u, _ = ask(RAIN25, {"sigungu_code": "48170", "emd": "", "target": "주택", "damage_type": "침수",
                            "extra": {**OWN, "household_size": 3}, "as_of": "2025-08-07"}, "주택 침수 지원금은 얼마예요?")
        self.assertIn("기준 금액 700만 원", u)

    def test_half_destroyed_2020(self):
        u, j = ask(TY20, {"sigungu_code": "47940", "emd": "울릉읍", "target": "주택", "damage_type": "반파",
                          "extra": {**OWN, "household_size": 2, "floor_area_m2": 70}, "as_of": "2020-09-16"}, "반파면 얼마 받을 수 있어요?")
        self.assertEqual(j["sources"][0]["id"], "P:D02B")                                  # 주택 복구비가 첫 근거(긴급복지 생계비가 아니라)
        self.assertIn("기준 금액 800만 원", u)                                              # 2020년 반파 정액

    def test_total(self):
        u, j = ask(RAIN26, {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수",
                            "extra": {**TEN, "household_size": 3}, "as_of": "2026-09-05"}, "전부 합치면 얼마 받아요?")
        self.assertEqual(j["sources"][0]["id"], "SUM")
        self.assertIn("지금 확인된 것 371만 원", u)
        self.assertIn("'추가 확인 필요' 조건까지 맞으면 476만 원", u)                                         # 결과 화면 합계와 같은 값
        self.assertNotIn("SUM", [s["id"] for s in ask(RAIN26, {"sigungu_code": "48220", "emd": "광도면", "target": "주택",
                                                               "damage_type": "침수", "extra": {**TEN, "household_size": 3},
                                                               "as_of": "2026-09-05"}, "세입자도 받을 수 있나요?")[1]["sources"]])


class DemoEvents(unittest.TestCase):
    def test_brief(self):
        for ev in (RAIN25, TY20, FIRE):
            b = C.get("/api/meta", params={"event": ev}).json()["event"]["brief"]
            self.assertEqual(len(b["lines"]), 2)
            self.assertTrue(b["sources"] and b["sources"][0]["url"])
        self.assertIsNone(C.get("/api/meta").json()["event"]["brief"])                     # 운영 재난은 개요 없음
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="ibBrief"', html)
        self.assertIn("그때 단가 확인 전", html)

    def test_samples_run(self):
        want = {"산청읍 · 가게 침수": ("D03", 10000000), "합천 율곡면 · 세입자 반파": ("D04", 6000000),
                "영덕읍 · 주택 전파": ("D02B", 16000000), "안동 · 세입자 집 전소": ("D04", 6000000),
                "영덕 · 횟집 전소": ("D03", 10000000)}
        seen = set()
        for ev in (RAIN25, TY20, FIRE):
            m = C.get("/api/meta", params={"event": ev}).json()
            for s in m["samples"]:
                r = C.post("/api/analyze", json={**s["body"], "event_id": ev})
                self.assertEqual(r.status_code, 200, s["label"])
                d = r.json()
                self.assertTrue(d["results"], s["label"])
                if s["label"] in want:
                    pid, amt = want[s["label"]]
                    self.assertEqual(next(i["amount"] for i in d["plan"]["cash"] if i["id"] == pid), amt, s["label"])
                    seen.add(s["label"])
                if s["label"] == "의성 · 사과 과수원":
                    self.assertIn("A01", {x["program_id"] for x in d["results"]})
                    seen.add(s["label"])
                if s["label"] == "포항 · 세입자 반파":   # 2020 당시 단가 미확인 → 금액 비움(지금 단가로 계산 안 함)
                    self.assertEqual(d["plan"]["cash_total_if_eligible"], 0)
                    self.assertTrue(any("당시 단가 미확인" in (i["amount_basis"] or "") for i in d["plan"]["other"]))
                    seen.add(s["label"])
        self.assertEqual(len(seen), 7)

    def test_fire_official_sources(self):
        p = Profile("47170", "", "주택", "전파", {**OWN, "household_size": 3, "floor_area_m2": 70})
        rs = {r.program_id: r for r in match(p, FIRE, date(2025, 3, 28))}
        for pid in ("G03", "G04", "S33", "N01", "S29"):
            self.assertTrue(rs[pid].verified, pid)
            self.assertEqual(rs[pid].status, AVAILABLE, pid)
        self.assertEqual(rs["S26"].status, NEED_INFO)                                       # 전기요금은 아직 보도 기준
        _, evs = load_kb()
        for pid in ("G03", "G04", "S33", "G07", "W01", "N01", "G01", "S29"):
            srcs = evs[FIRE]["share_programs"][pid]["verification"]["sources"]
            self.assertTrue(srcs[0]["official"] and srcs[0]["url"].startswith("https://"), pid)


class AnswerFormat(unittest.TestCase):
    def test_no_markdown_bold(self):
        from ai.explain import soften
        self.assertEqual(soften("기준 금액은 **350만 원**입니다. [1]"), "기준 금액은 350만 원입니다. [1]")
        self.assertIn("굵게(**) 같은 꾸밈 기호는 쓰지 않는다", rag.SYSTEM)


class PhotoChip(unittest.TestCase):
    def test_no_photo_evidence(self):
        """결과 화면 질문 버튼 '사진이 없으면요?'에 '근거 자료에서 찾지 못했어요'라고 답하던 문제(12.12. 운영 서버)
        — 근거 조각(G:S1)에 '사진이 없어도 신고할 수 있다'를 분명히 적음(제9조제9항·거제시 재난대응과 회신: 사진은 참고자료)"""
        programs, events = load_kb()
        s1 = next(c for c in rag.build_chunks(programs, events, RAIN26) if c["id"] == "G:S1")
        self.assertIn("사진이 없거나 이미 치웠어도 피해 신고는 할 수 있어요", s1["text"])


if __name__ == "__main__":
    unittest.main()
