"""11.21. 실사용 테스트 연령대 — 동의 때 연령대 한 칸, 연령대별 결과까지 간 비율·걸린 시간."""
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import usertest as ut  # noqa: E402

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")


class Age(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")

    def add(self, tester, sid, ev, val=None, ms=None):
        self.assertTrue(ut.valid(tester, sid, ev, val))
        ut.log(self.c, tester, sid, "B", ev, None, val, ms)

    def test_by_age(self):
        self.add("P01", "aaaaaaaa1", "consent", "age=70")
        self.add("P01", "aaaaaaaa1", "result", "ok:14", 95000)
        self.add("P01", "aaaaaaaa1", "survey", "q1=2,q2=2,q3=1")
        self.add("P01", "aaaaaaaa2", "start", "start")            # 같은 사람이 새 탭 — 동의 기록 없음
        self.add("P02", "bbbbbbbb1", "consent", "age=50")
        self.add("P02", "bbbbbbbb1", "result", "ok:14", 40000)
        self.add("P03", "cccccccc1", "consent", "age=99")           # 없는 값은 '모름'
        rows = ut.sessions(self.c)
        self.assertEqual({r["세션"]: r["연령대"] for r in rows}, {"aaaaaaaa1": "70대 이상", "aaaaaaaa2": "70대 이상", "bbbbbbbb1": "50대", "cccccccc1": ""})
        ba = {a["age"]: a for a in ut.totals(rows)["by_age"]}
        self.assertEqual((ba["70대 이상"]["reached"], ba["70대 이상"]["sessions"], ba["70대 이상"]["reach_rate"]), (1, 2, 50))
        self.assertEqual(ba["70대 이상"]["median_sec"], 95)
        self.assertEqual((ba["70대 이상"]["easy_yes"], ba["70대 이상"]["easy_n"]), (1, 1))
        self.assertEqual(ba["50대"]["median_sec"], 40)
        self.assertIn("모름", ba)
        self.assertIn("연령대", ut.to_csv(rows).splitlines()[0])

    def test_page(self):
        self.assertIn('id="utAge"', HTML)
        self.assertIn("ut('consent', 'age=' + age.v)", HTML)
        self.assertIn("연령대를 먼저 골라 주세요", HTML)


if __name__ == "__main__":
    unittest.main()
