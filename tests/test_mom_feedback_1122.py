"""11.22. 실사용 테스트(50대) 의견
- "'지금 할 일'보다 '지금 이렇게 해 보세요', 첫째·둘째 순서를 알려 주면 좋겠다"
- "피해 신고를 못 했을 때 바로 할 수 있는 링크가 옆에 있으면 좋겠다"
- "맨 밑 '말로 설명하고 시작하기'를 누르면 위로만 이동" — 카톡 브라우저를 다시 열면 sessionStorage가 비어 동의 칸으로만 이동
"""
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class MomFeedback(unittest.TestCase):
    def test_todo_title_and_numbers(self):
        self.assertIn("<b>순서대로 이렇게 해 보세요</b>", HTML)
        self.assertIn('<em class="tdi">${i + 1}.</em>', HTML)
        self.assertNotIn("<b>지금 할 일</b>", HTML)

    def test_simple_photo_first_before_deadline(self):
        i = HTML.index("if (early) it.push(['photo'")
        self.assertLess(i, HTML.index("it.push(['report',", i))

    def test_report_links(self):
        self.assertIn("function reportLinks()", HTML)
        self.assertIn("id === 'report' && rl ? `<div class=\"td-acts\">${rl}</div>`", HTML)
        self.assertIn("map.kakao.com/link/search/${q}", HTML)
        self.assertIn("온라인 신고(국민안전24)", HTML)
        self.assertIn("min-height:44px", HTML[HTML.index(".todo .td-acts a"):])

    def test_consent_persists_per_tester(self):
        self.assertIn("ok = localStorage.getItem('dn_ok:' + t)", HTML)
        self.assertIn("localStorage.setItem('dn_ok:' + UT.tester, '1')", HTML)

    def test_gate_only_age_and_consent(self):
        """첫 화면이 복잡함 → 테스트 링크 첫 화면은 연령대 + 동의하고 시작하기만, 누르면 바로 입력 1단계"""
        self.assertIn("body.utgate #landing .home-body>:not(#utBox),body.utgate #landing .bbar{display:none}", HTML)
        self.assertIn("document.body.classList.add('utgate')", HTML)
        self.assertIn("document.body.classList.remove('utgate'); ut('start', 'consent'); SKIP1 = false; openForm(1);", HTML)
        self.assertNotIn('id="utNo"', HTML)
        self.assertIn(">동의하고 시작하기</button>", HTML)

    def test_read_aloud_skips_links(self):
        self.assertIn("(li.querySelector('label > span') || li).textContent", HTML)


    def test_highschooler_living_alone(self):
        """20대 의견: 학교 근처에 혼자 자취하는 고등학생 — 가족 수 1·고등학생 1이 막히면 안 됨"""
        self.assertIn("+v('hs') > +v('hh')", HTML)
        self.assertNotIn("+v('hs') >= +v('hh')", HTML)

    def test_see_list_from_summary(self):
        """20대 의견: 요약에 건수만 보이고 13건이 각각 뭔지·얼마인지 못 찾음"""
        self.assertIn('id="seeList"', HTML)
        self.assertIn("document.querySelector('[data-t=\"list\"]')", HTML)
        from app import usertest
        self.assertIn("see_list", usertest.EVENTS)


if __name__ == "__main__":
    unittest.main()
