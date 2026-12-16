"""11.25. 70대 이상 서버 기록: 첫 결과까지 약 3시간·7번 실패 — 위치 단계(읍·면·동 다시 물음 뒤)와 4단계(기준일)에서 멈춤

- 테스트 링크에서 60대·70대 이상을 고르면(SENIOR) 기준일 단계를 건너뜀(운영 재난은 '오늘'이 기본이라 결과 같음)
- 시·군·읍·면·동을 큰 버튼으로(쉬운 화면도 같음), '모르겠어요' 버튼 — 고르지 않아도 다시 묻지 않음
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")


class SeniorLocation(unittest.TestCase):
    def test_age_saved(self):
        self.assertIn("sessionStorage.setItem('dn_age', age.v); localStorage.setItem('dn_age:' + UT.tester, age.v);", HTML)
        self.assertIn("return ['60', '70'].includes(", HTML)

    def test_skip_asof_step(self):
        self.assertIn("(SENIOR() && !META.event.demo) ? 3 : 4", HTML)
        self.assertIn("$('#fDots [data-s=\"4\"]').classList.toggle('hidden', LASTSTEP() === 3);", HTML)

    def test_big_buttons(self):
        self.assertIn('<div id="locPick" class="hidden">', HTML)
        self.assertIn('data-pk-emd="">모르겠어요</button>', HTML)
        self.assertIn("!EMDASKED && !BIGPICK()", HTML)

    def test_event_logged(self):
        from app.usertest import EVENTS
        self.assertIn("emd_pick", EVENTS)


if __name__ == "__main__":
    unittest.main()
