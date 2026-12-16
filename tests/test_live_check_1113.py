"""11.13. 실서버 점검 — 자녀 수를 가족 수로 채움, 지난 재난에서 자연어 입력·사진 점검이 기본 재난 지역으로만 동작."""
import base64
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_ai_demo import jpeg  # noqa: E402

from ai import intake  # noqa: E402


class FakeLLM:
    def __init__(self, raw): self.raw = raw
    def available(self): return True
    def chat(self, *a, **k): return self.raw


class ChildrenNotHousehold(unittest.TestCase):
    def test_rule_skips_children_count(self):
        for t in ["아이가 둘이에요", "애가 셋이에요. 집이 잠겼어요", "자녀는 둘이에요", "아들이 둘이에요", "직원 셋이에요"]:
            self.assertIsNone(intake.household(t), t)

    def test_family_still_counted(self):
        self.assertEqual(intake.household("가족은 넷이에요, 아이가 둘이에요")["value"], 4)
        self.assertEqual(intake.household("우리 둘이 살아요")["value"], 2)
        self.assertEqual(intake.household("네 식구예요")["value"], 4)

    def test_ai_value_from_children_dropped(self):
        llm = FakeLLM('{"household_size": {"value": 2, "evidence": "둘이에요"}}')
        r = intake.parse("세입자고 아이가 둘이에요. 집이 잠겼어요", None, llm=llm)
        self.assertNotIn("household_size", r["slots"])
        self.assertIn("가족 수", r["missing"])
        self.assertTrue(any("가족 전체 수가 아니" in d for d in r["dropped"]))

    def test_ai_value_kept_for_family(self):
        llm = FakeLLM('{"household_size": {"value": 3, "evidence": "셋이에요"}}')
        r = intake.parse("우리 가족 셋이에요", None, llm=llm)
        self.assertEqual(r["slots"]["household_size"]["value"], 3)


class EventAware(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from app.server import app
        self.c = TestClient(app)

    def test_intake_uses_selected_event(self):
        r = self.c.post("/api/intake", json={"text": "산청군 시천면 집이 다 탔어요", "event": "EV-2025-03-YN-FIRE"}).json()
        self.assertEqual(r["slots"]["sigungu_code"]["value"], "48860")
        r = self.c.post("/api/intake", json={"text": "산청군 시천면 집이 다 탔어요"}).json()   # 기본 재난엔 산청 없음
        self.assertNotIn("sigungu_code", r["slots"])
        self.assertEqual(self.c.post("/api/intake", json={"text": "집이 잠겼어요", "event": "EV-없음"}).status_code, 404)

    def test_photo_on_past_event(self):
        img = "data:image/jpeg;base64," + base64.b64encode(jpeg("2025:03:23 09:30:00")).decode()
        r = self.c.post("/api/photo/check", json={"image_base64": img, "sigungu_code": "48860", "event_id": "EV-2025-03-YN-FIRE"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post("/api/photo/check", json={"image_base64": img, "sigungu_code": "48860"})   # 기본 재난 지역 아님
        self.assertEqual(r.status_code, 404)

    def test_ui_sends_event(self):
        html = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("JSON.stringify({text: text.slice(0, 500), event: state.ev})", html)   # 11.18. 500자 제한
        self.assertIn("event_id: LAST.event_id", html)


if __name__ == "__main__":
    unittest.main()
