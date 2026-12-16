"""11.28. 실사용(20대) 의견 반영

1. 지원 목록: 피해 신고가 '기한 지남'이면 아래 지원도 못 받는지 헷갈림 → 신고서 묶음 맨 위에서 '기한 안에 신고했나요?'를 먼저 묻고,
   답하면 그 자리에서 다시 판정(못 했다면 지방비 지원 조항과 행정복지센터 문의 안내)
2. 받을 조합: 조건마다 예/아니오로 바로 확인 — 답한 조건은 칩으로 보이고 ✕로 지움, 결과 링크에도 남음
3. 입증 가이드: '지금 할 일'만 펼치고 사진·서류 준비 순서·준비 서류는 기본으로 접음
4. 말로 설명하기: 예시를 입력칸 아래에 늘 보이게, 적으면 좋은 조건 5가지를 ✓로 표시
"""
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class User20s1128(unittest.TestCase):
    def test_report_question_first(self):
        self.assertIn("기한 안에 신고했나요?", HTML)
        self.assertIn("피해 신고가 접수돼야</b> 받는 지원이에요", HTML)
        self.assertIn('data-ans="reported" data-v="${v}"', HTML)
        self.assertIn("규정 제8조제3항제3호", HTML)

    def test_combo_inline_answers(self):
        self.assertIn('data-ans="${esc(x.key || \'\')}" data-v="${v}"', HTML)
        self.assertIn("const extra = () => Object.assign(extraBase(), XO);", HTML)
        self.assertIn("await go({nav: 'pop', keep: true, page});", HTML)
        self.assertIn("if (opt.keep) history.replaceState(history.state, '', h);", HTML)
        self.assertIn("showPage(opt.page || 'sum', false)", HTML)
        self.assertIn("if (!(k in fx)) XO[k] = x[k];", HTML)

    def test_guide_folded_by_default(self):
        self.assertIn('<details class="card lfold gfold"><summary><b>피해 사진 남기기</b>', HTML)
        self.assertIn('<details class="card lfold gfold"><summary><b>준비 서류</b>', HTML)
        self.assertIn('<details class="card lfold gfold" id="dqBox"${open ? \' open\' : \'\'}>', HTML)
        self.assertIn("docQuestHtml(LASTD, true)", HTML)

    def test_input_guide(self):
        for k in ("사는 곳", "피해 본 곳", "피해 정도", "내 집인지", "가족 수"):
            self.assertIn(f"['{k}', t =>", HTML)
        self.assertIn('<div class="nlchips" id="nlChips"></div>', HTML)
        self.assertIn("$('#nl').addEventListener('input', nlGuideSync);", HTML)


if __name__ == "__main__":
    unittest.main()
