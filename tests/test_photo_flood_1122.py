"""11.22. 실사용 테스트 — 물 찬 방 사진에 '피해를 찾지 못했어요'

실서버 재현(위키미디어 공용 침수 주택 실내 사진 4장): 모델이 거실은 알아보는데 place를 '기타', water_mark를 '없음'으로 답해
피해 대상·유형이 비고, 카트리나 침수 주택은 '파손'으로만 잡힘.
→ 물 흔적 여부(flooded)를 따로 묻고, 물 흔적이 있으면 침수가 먼저, 거실·방·주방이 보이면 주택으로 채움.
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "tests"))

from ai import photo_intake  # noqa: E402
from test_feedback2_1118 import FakeVision, jpg  # noqa: E402
from match import load_kb  # noqa: E402


class PhotoFlood(unittest.TestCase):
    programs = load_kb()[0]

    def run1(self, v):
        return photo_intake.intake([jpg()], self.programs, llm=FakeVision([json.dumps(v, ensure_ascii=False)]))

    def test_rooms_mean_house(self):
        out = self.run1({"place": "기타", "rooms": ["거실"], "flooded": True, "water_mark": "없음", "structure": [], "items": ["의자"]})
        self.assertEqual(out["suggest"], {"target": "주택", "damage_type": "침수"})
        self.assertIn("물에 잠긴 흔적이 보여요 (거실)", out["why"])

    def test_flood_before_structure(self):
        out = self.run1({"place": "주택", "rooms": ["거실"], "flooded": "true", "water_mark": "없음",
                         "structure": ["벽 균열", "천장 파손"], "items": ["소파", "냉장고"]})
        self.assertEqual(out["suggest"]["damage_type"], "침수")
        self.assertTrue(any("벽 균열" in w for w in out["why"]))

    def test_shop_room(self):
        out = self.run1({"place": "기타", "rooms": ["매장"], "flooded": False, "water_mark": "무릎", "structure": [], "items": []})
        self.assertEqual(out["suggest"], {"target": "사업장", "damage_type": "침수"})

    def test_no_damage_stays_empty(self):
        out = self.run1({"place": "기타", "rooms": [], "flooded": False, "water_mark": "없음", "structure": [], "items": []})
        self.assertEqual(out["suggest"], {})
        self.assertFalse(out["flooded"])

    def test_prompt_and_message(self):
        self.assertIn('"flooded"', photo_intake.VISION)
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("사진만으로는 피해 종류를 정하지 못했어요", html)
        self.assertNotIn("사진에서 피해를 찾지 못했어요", html)


if __name__ == "__main__":
    unittest.main()
