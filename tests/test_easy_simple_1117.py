"""쉬운 화면 = 큰 글씨 + 내용 줄이기(11.17.)"""
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class EasySimpleTest(unittest.TestCase):
    def test_hidden_parts(self):
        self.assertIn("body.easy .ez-hide{display:none!important}", HTML)
        for el in ('<ol class="trk ez-hide"', '<div id="addrSec" class="ez-hide">', '<div id="reportedBox" class="ez-hide" data-oq="reported">',
                   '<div class="hr-sub ez-hide">', '<header class="hero card ez-hide">'):
            self.assertIn(el, HTML)

    def test_three_steps_and_menu(self):
        self.assertIn("const LASTSTEP = () => document.body.classList.contains('easy') || (SENIOR() && !META.event.demo) ? 3 : 4;", HTML)   # 11.25. 고령층도 3단계
        self.assertIn('body.easy #tabs [data-t="combo"],body.easy #p-combo', HTML)
        self.assertIn("const ps = [...pg.children].filter(p => p.offsetWidth > 0);", HTML)   # 숨긴 페이지 빼고 넘김 위치 계산

    def test_list_and_guide(self):
        # 지금 받을 수 있는 것과 기한 남은 신청은 그대로, 나머지는 한 줄 안내 + 보통 화면 버튼
        self.assertIn("은 보통 화면에 있어요. <button", HTML)
        self.assertIn("data-easy-off", HTML)
        self.assertIn("${s.level === '안내' ? ' ez-hide' : ''}", HTML)
        self.assertIn("${x.level !== '필수' ? ' ez-hide' : ''}", HTML)
        self.assertIn(".gsteps>.lrow{counter-increment:gs}", HTML)   # 숨긴 단계가 있어도 번호 연속


if __name__ == "__main__":
    unittest.main()
