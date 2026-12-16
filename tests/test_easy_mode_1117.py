"""쉬운 화면 모드(PR #24) — 11.15. 앱형 결과 화면과 합친 뒤(11.17.)"""
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class EasyModeTest(unittest.TestCase):
    def test_bottom_nav_not_hidden(self):
        # 아래 메뉴(#tabs)는 화면 이동 수단 — 쉬운 화면에서도 숨기지 않음
        self.assertNotIn("body.easy #tabs,", HTML)
        self.assertNotIn("body.easy #tabs{", HTML)
        self.assertIn("body.easy #banner .tl,body.easy #banner .banner,body.easy #rzBox,body.easy #shBox{display:none}", HTML)

    def test_zoom_content_not_frame(self):
        # 고정 틀(#out)을 키우면 아래 메뉴가 화면 밖으로 밀림 → 페이지 안 내용만 확대
        self.assertNotIn("body.easy .wrap{zoom", HTML)
        self.assertIn("body.easy .page>*{zoom:1.18}", HTML)
        self.assertIn("body.easy .home-body,body.easy .fstep", HTML)   # 첫 화면·입력도 틀(제목줄·아래 버튼)은 그대로, 내용만

    def test_toggle_in_appbar_on_result(self):
        # 11.17. 앱 화면: 첫 화면·입력·결과 제목줄마다 '가 크게' 버튼(떠 있는 버튼 없앰), 셋이 같이 바뀜
        for i in ("easyBtn", "easyBtn2", "easyBtn3"):
            self.assertIn(f'id="{i}"', HTML)
        self.assertNotIn("#easyBtn{position:fixed", HTML)
        self.assertIn("document.querySelectorAll('.ab-easy').forEach(b => b.setAttribute('aria-pressed', on));", HTML)

    def test_one_list_renderer(self):
        # 결과 그리기와 모드 전환이 같은 목록 함수를 씀(보통 화면 복귀 시 목록이 달라지지 않게)
        self.assertEqual(HTML.count("$('#t-list').innerHTML = listHtml("), 2)
        self.assertIn("const soon = needAll.filter(r => r.deadline && r.d_day >= 0)", HTML)

    def test_speak_is_local_tts(self):
        self.assertIn("u.lang = 'ko-KR'", HTML)
        self.assertIn("LASTD = d; render(d); stagger(); fbReset(); SPEAK = speakText(d);", HTML)


if __name__ == "__main__":
    unittest.main()
