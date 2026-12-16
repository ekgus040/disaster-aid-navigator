"""11.25. 지원금 성격 안내(외부 E) · 지원 수 표기 맞추기(독립 채점 '숫자 불일치')"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")


class AidNature(unittest.TestCase):
    def test_note_under_total(self):
        row = HTML[HTML.index('id="sumRow"'):]
        row = row[:row.index("</div>")]
        self.assertIn('id="sumNote"', row)
        self.assertIn("보상이 아니라, 복구와 생계를 돕는 최소한의 지원이에요", row)

    def test_note_only_when_amount(self):
        self.assertIn("$('#sumNote').classList.toggle('hidden', !(d.plan.cash_total_if_eligible > 0));", HTML)

    def test_not_twice_on_one_question_screen(self):
        self.assertIn('class="uic-only sum-what"', HTML)   # C 화면 안내(PR #74)
        self.assertIn("body.uic .hr-sum .sum-note{display:none!important}", HTML)


class ProgramCount(unittest.TestCase):
    def test_readme_matches_kb(self):
        n = len(json.loads((ROOT / "kb" / "programs.json").read_text(encoding="utf-8"))["programs"])
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"지원 제도 {n}개", readme)
        row = re.search(r"지원 제도 \d+개 — (.+?)\. 대상", readme).group(1)
        parts = re.sub(r"\([^)]*\)", "", row)   # 괄호 안 숫자(38개 세분, 날짜) 제외
        self.assertEqual(sum(int(x) for x in re.findall(r" (\d+)(?:,|$)", parts + ",")), n)

    def test_no_fixed_count_in_admin(self):
        self.assertNotRegex((ROOT / "web" / "admin.html").read_text(encoding="utf-8"), r"지식베이스\(\d+개\)")


if __name__ == "__main__":
    unittest.main()
