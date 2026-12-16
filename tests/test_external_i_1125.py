"""11.25. 실사용 외부 I(서면 답) 반영

1. 뭘 해야 할지 알겠음
2. ① '다른 재난도 볼 수 있어요(3개)'에서 다른 재난을 고르면 목록이 닫혔으면 — 재난을 다시 불러오며 목록을 새로 그려
      누른 버튼이 문서에서 빠져 닫는 코드가 돌지 않던 문제
   ② 녹음하면 전에 쓴 글 뒤에 이어 붙음 — '글 모두 지우기'·'지우고 다시 녹음'
   ③ 고등학생 수는 0에서 늘리고 줄이는 식으로 — 가족 수·고등학생 수에 − / + (아무것도 안 누르면 지금처럼 입력 안 함)
3. 내 지원 결과에서 뒤로 가면 늘 피해 위치 단계로 — 바로 전 화면(결과 보기를 누른 단계, 한 화면 한 질문이면 마지막 질문)으로
"""
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class ExternalI(unittest.TestCase):
    def test_event_list_closes(self):
        self.assertIn("const inIb = !!ev.closest('#ibEvs');", HTML)

    def test_clear_buttons(self):
        self.assertIn('<button type="button" id="nlClear">글 모두 지우기</button>', HTML)
        self.assertIn('<button type="button" id="nlReRec" class="hidden">지우고 다시 녹음</button>', HTML)
        self.assertIn("$('#nl').addEventListener('input', nlClrSync);", HTML)
        self.assertIn("if (REC) REC.stop(); nlClear(); $('[data-mic=\"nl\"]').click();", HTML)

    def test_steppers(self):
        for k in ("hh", "hs"):
            self.assertIn(f'data-stp="{k}" data-d="-1"', HTML)
            self.assertIn(f'data-stp="{k}" data-d="1"', HTML)
        self.assertIn('inputmode="numeric" placeholder="0">', HTML)

    def test_back_to_previous_step(self):
        self.assertIn("if (!opt.nav) RSTEP = document.body.classList.contains('v-form') ? FSTEP : 0;", HTML)
        self.assertIn("!!back && ONEQ && RSTEP === 3", HTML)


if __name__ == "__main__":
    unittest.main()
