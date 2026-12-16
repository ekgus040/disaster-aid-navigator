"""A/B 화면(11.15.) — B안(글 줄임) 표시와 '도움이 됐나요'의 화면별 기록"""
import sqlite3
import unittest
from datetime import date
from pathlib import Path

from app import insight

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class UiAbTest(unittest.TestCase):
    def test_b_variant_switch(self):
        # 11.17.: 간단 화면(B)이 기본, 예전 화면은 ?ui=a
        self.assertIn("sessionStorage.setItem('dn_ui', q === 'a' ? 'A' : q === 'c' ? 'C' : 'B'); return sessionStorage.getItem('dn_ui') || 'B';", HTML)
        self.assertIn(".simple .long{display:none!important}", HTML)
        self.assertIn("const PC = r => SIMPLE ? progCardS(r) : progCard(r);", HTML)
        self.assertIn("reason: reason || null, ui: UI", HTML)

    def test_feedback_by_ui(self):
        c = sqlite3.connect(":memory:")
        c.execute("""CREATE TABLE feedback(id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, event_id TEXT NOT NULL,
                     sigungu_code TEXT NOT NULL, target TEXT, helpful INTEGER NOT NULL, reason TEXT, source TEXT NOT NULL DEFAULT 'web')""")
        c.execute("INSERT INTO feedback(day, event_id, sigungu_code, target, helpful) VALUES ('2026-11-01','E','48220','주택',1)")
        insight.ensure(c)   # 기존 DB에 ui 열 추가 — 예전 응답은 A
        for i in range(6):
            insight.log_feedback(c, "E", "48220", "주택", i < 5, None if i < 5 else "hard_words", date(2026, 11, 15), "B")
        a, b, c3 = insight.feedback_by_ui(c)   # C: 고령층 비교 화면(11.25.)
        self.assertEqual((a["ui"], a["responses"], a["helpful_rate"]), ("A", 1, None))   # 5건 미만은 비율 비공개
        self.assertEqual((b["ui"], b["responses"], b["helpful_rate"]), ("B", 6, 83))
        self.assertEqual((c3["ui"], c3["responses"]), ("C", 0))


if __name__ == "__main__":
    unittest.main()
