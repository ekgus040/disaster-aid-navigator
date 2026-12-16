"""앱 화면(11.17.) — 첫 화면·입력 4단계도 결과 화면처럼 제목줄·아래 버튼 고정"""
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class AppShellTest(unittest.TestCase):
    def test_views(self):
        self.assertIn('<body class="v-home">', HTML)
        self.assertIn("body.v-home #form,body.v-form #landing", HTML)
        self.assertEqual(HTML.count('<div class="bbar">'), 2)     # 첫 화면·입력 화면 아래 버튼
        self.assertIn(".bbar{position:sticky;bottom:0", HTML)

    def test_four_steps(self):
        for n in range(1, 5):
            self.assertIn(f'<div class="fstep" data-s="{n}">', HTML)
        self.assertIn("const STEPS = ['말로 설명', '피해 위치', '피해 내용', '기준일'];", HTML)
        self.assertIn("if (FSTEP < LASTSTEP()) { setStep(FSTEP + 1); return; }", HTML)
        # 1단계에서 적은 말은 넘어갈 때 AI ③으로 칸 채움
        self.assertIn("await $('#nlbtn').onclick();", HTML)

    def test_back_order(self):
        # 결과 → 입력 → 첫 화면 순서로 뒤로가기
        self.assertIn("if (history.state && history.state.f) showForm(); else showHome();", HTML)
        self.assertIn("history.pushState({f: 1}, '', location.pathname + location.search)", HTML)

    def test_home_entries(self):
        for i in ("ldStart", "ldVoice", "ldPick", "ldSample"):
            self.assertIn(f'id="{i}"', HTML)


if __name__ == "__main__":
    unittest.main()
