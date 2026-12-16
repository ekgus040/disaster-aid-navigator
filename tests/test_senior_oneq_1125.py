"""11.25. 고령층 비교 화면(?ui=c) — 50대 의견 "한 화면에 짧게 질문하고 '다음'", "중요한 글씨는 굵고 크게 색깔"
- C: 간단 화면 + 쉬운 화면 자동(기기에 저장 안 함) + 피해 내용을 한 화면에 한 질문 + 지원금 성격 안내
- 기존 B 화면은 그대로(비교용)
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")


class SeniorOneQ(unittest.TestCase):
    def test_variant(self):
        self.assertIn("q === 'c' ? 'C'", HTML)
        self.assertIn("const SIMPLE = UI !== 'A';", HTML)
        self.assertIn("if (ONEQ) { document.body.classList.add('uic'); setEasy(true); }", HTML)
        self.assertIn("if (!ONEQ) try { localStorage.setItem('easy'", HTML)   # 같은 휴대폰으로 B를 볼 때 쉬운 화면이 남지 않게

    def test_question_groups(self):
        groups = re.findall(r'data-oq="(\w+)"', HTML)
        self.assertEqual(groups, ["target", "dmg", "tenure", "hh", "farm", "biz", "job", "reported"])
        self.assertIn('body.uic .fstep[data-s="3"] [data-oq]:not(.oq-on){display:none!important}', HTML)

    def test_navigation(self):
        self.assertIn("if (OQ < L.length - 1) { oqShow(OQ + 1); return; }", HTML)
        self.assertIn("if (ONEQ && FSTEP === 3 && OQ > 0) { oqShow(OQ - 1); return; }", HTML)

    def test_support_nature_note(self):
        self.assertIn("재난지원금은 피해를 모두 갚아 주는 돈이 아니라", HTML)
        self.assertIn('class="uic-only sum-what"', HTML)

    def test_server_accepts_c(self):
        from app.server import app
        from fastapi.testclient import TestClient
        r = TestClient(app).post("/api/ut/event", json={"tester": "PTEST", "sid": "abcdefgh12", "ui": "C", "ev": "oq", "step": 3, "val": "dmg", "ms": 10})
        self.assertNotEqual(r.status_code, 422, r.text)


if __name__ == "__main__":
    unittest.main()
