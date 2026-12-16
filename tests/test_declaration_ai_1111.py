"""AI ⑥ 선포 보도자료 → 재난 설정 '선포 추가' 초안 (11.11.)

원문에 있는 지역·날짜만, 이 재난에 등록된 지역만, '앞서 선포된' 지역은 빼고, 반영은 하지 않는지.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402
from match import load_kb  # noqa: E402
from ai.declaration import draft  # noqa: E402

FIRE_0327 = """행정안전부, 경북 안동·청송·영양·영덕 산불 피해 관련, 특별재난지역 추가 선포
한덕수 대통령 권한대행은 27일 산불 피해가 심각한 경상북도 안동시, 청송군, 영양군, 영덕군을 특별재난지역으로 추가 선포했다.
앞서 정부는 22일 경남 산청군에 이어 24일 울산 울주군·경북 의성군·경남 하동군을 특별재난지역으로 선포한 바 있다."""
FIRE_0324 = """행정안전부, 울산·경북·경남 산불 피해 관련, 특별재난지역 추가 선포
한덕수 대통령 권한대행은 오늘(24일) 울산광역시 울주군, 경상북도 의성군, 경상남도 하동군을 특별재난지역으로 선포했다.
지난 3월 22일 경상남도 산청군을 특별재난지역으로 선포한데 이어 이들 3개 지역을 추가로 선포하게 된 이유는"""
TY_0923 = "정부는 9월 23일 포항시·경주시 전역과 청송군 파천면, 거제시 동부면·장평동을 특별재난지역으로 추가 선포했다. 앞서 15일 울릉군·영덕군·울진군을 선포했다."


def codes(d):
    return {s["sigungu_code"]: s["emd"] for s in d["data"]["scope"]}


class DeclarationDraft(unittest.TestCase):
    def setUp(self):
        _, self.evs = load_kb()

    def test_fire_0327_drops_earlier(self):
        d = draft(FIRE_0327, self.evs["EV-2025-03-YN-FIRE"], url="https://www.mois.go.kr/x")
        self.assertEqual(d["data"]["date"], "2025-03-27")
        self.assertEqual(d["data"]["type"], "특별재난지역 추가 선포")
        self.assertEqual(codes(d), {"47170": "*", "47750": "*", "47760": "*", "47770": "*"})
        self.assertEqual(set(d["dropped"]), {"산청군", "울주군", "의성군", "하동군"})
        self.assertTrue(d["data"]["source"]["official"])
        self.assertEqual(d["missing"], [])
        self.assertFalse(any("산청" in e["field"] for e in d["evidence"]))   # 뺀 지역은 근거에도 없음

    def test_fire_0324_today_paren(self):
        d = draft(FIRE_0324, self.evs["EV-2025-03-YN-FIRE"])
        self.assertEqual(d["data"]["date"], "2025-03-24")             # '오늘(24일)'
        self.assertEqual(set(codes(d)), {"31710", "47730", "48850"})
        self.assertEqual(d["dropped"], ["산청군"])
        self.assertFalse(d["data"]["source"]["official"])               # 주소 없으면 보도 기준

    def test_emd_level(self):
        d = draft(TY_0923, self.evs["EV-2020-09-TYPHOON"])
        self.assertEqual(d["data"]["date"], "2020-09-23")
        self.assertEqual(codes(d), {"47110": "*", "47130": "*", "47750": ["파천면"], "48310": ["동부면", "장평동"]})
        self.assertEqual(set(d["dropped"]), {"울릉군", "영덕군", "울진군"})

    def test_missing_date_and_unknown_region(self):
        d = draft("통영시 전역 특별재난지역 추가 선포\n통영시 전역을 특별재난지역으로 추가 선포했습니다.", self.evs["EV-2026-08-GN-RAIN"])
        self.assertEqual(d["missing"], ["선포일"])
        d = draft("2026년 9월 1일 창원시를 특별재난지역으로 추가 선포했다.", self.evs["EV-2026-08-GN-RAIN"])
        self.assertEqual(d["data"]["scope"], [])                         # 이 재난에 없는 지역은 고르지 않음
        self.assertIn("새로 선포된 지역", d["missing"])

    def test_llm_guard(self):
        class Fake:
            def __init__(self, out): self.out = out
            def available(self): return True
            def chat(self, *a, **k): return self.out
        ev = self.evs["EV-2025-03-YN-FIRE"]
        ok = '{"date": "2025-03-27", "type": "특별재난지역 추가 선포", "regions": ["안동시", "청송군"], "emd": null, "until": null}'
        d = draft(FIRE_0327, ev, llm=Fake(ok))
        self.assertEqual(d["method"], "CLOVA Studio + 원문 검증")
        self.assertEqual(set(codes(d)), {"47170", "47750"})
        bad = '{"date": "2025-03-27", "type": "추가 선포", "regions": ["안동시", "봉화군"], "emd": null, "until": null}'
        d = draft(FIRE_0327, ev, llm=Fake(bad))                          # 원문·재난에 없는 지역 → 규칙 결과
        self.assertEqual(d["method"], "규칙")
        self.assertEqual(len(codes(d)), 4)
        wrong_day = '{"date": "2025-03-29", "type": "추가 선포", "regions": ["안동시"], "emd": null, "until": null}'
        self.assertEqual(draft(FIRE_0327, ev, llm=Fake(wrong_day))["method"], "규칙")


class DraftApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False).name
        os.unlink(self.tmp)
        self.env = {k: os.environ.get(k) for k in ("LAYER2_EDITS", "ALLOW_OPEN_ADMIN", "ADMIN_TOKEN", "CLOVA_STUDIO_KEY")}
        os.environ.update(LAYER2_EDITS=self.tmp, ALLOW_OPEN_ADMIN="1")
        for k in ("ADMIN_TOKEN", "CLOVA_STUDIO_KEY"):
            os.environ.pop(k, None)
        from app.server import app
        self.c = TestClient(app)

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if os.path.exists(self.tmp):
            os.unlink(self.tmp)

    def test_draft_with_preview_does_not_apply(self):
        # 산불 시연 재난에서 3.27. 선포를 되돌린 상태라고 가정할 수 없으니, 이미 반영된 선포라면 '이미 범위' 경고가 나와야 함
        r = self.c.post("/api/admin/layer2/draft", json={"event_id": "EV-2025-03-YN-FIRE", "text": FIRE_0327})
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertIsNotNone(d["preview"])
        self.assertEqual(d["same_as"]["id"], "DEC-3")                    # AI 초안 = 원문 대조로 넣은 기존 선포
        self.assertIn("전파", d["preview"]["sample"]["who"])              # 산불 예시 주민은 전파
        self.assertFalse(os.path.exists(self.tmp))                       # 반영 안 함
        r = self.c.post("/api/admin/layer2/draft", json={"event_id": "EV-2020-09-TYPHOON", "text": TY_0923})
        p = r.json()["preview"]
        self.assertEqual(p["item"]["date"], "2020-09-23")
        self.assertIsNone(r.json()["same_as"])        # 시연 데이터의 9.23. 범위(읍면 19곳)와 보도 요약은 달라 같은 선포 아님

    def test_errors(self):
        self.assertEqual(self.c.post("/api/admin/layer2/draft", json={"event_id": "EV-X", "text": FIRE_0327}).status_code, 404)
        self.assertEqual(self.c.post("/api/admin/layer2/draft", json={"event_id": "EV-2025-03-YN-FIRE", "text": "짧음"}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
