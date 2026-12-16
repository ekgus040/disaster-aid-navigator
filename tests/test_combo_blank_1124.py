"""11.24. 실사용(20대, 아이폰): 확정 금액이 0이고 '조건이 확인되면 ○원'일 때 받을 조합 화면에 첫 줄만 나오고 목록이 비던 문제"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")


def grab(src, start):
    i = src.index(start)
    if start.startswith("function"):
        depth, j = 0, src.index("{", i)
        for k in range(j, len(src)):
            depth += {"{": 1, "}": -1}.get(src[k], 0)
            if depth == 0:
                return src[i:k + 1]
    return src[i:src.index("\n", i)]


class ComboBlank1124(unittest.TestCase):
    def render(self, confirmed, if_eligible):
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        parts = [grab(HTML, "const esc ="), grab(HTML, "const man ="), grab(HTML, "const firm ="), grab(HTML, "function compactCombo")]
        d = {"plan": {"cash": [{"name": "주택 침수 재난지원금", "amount": 3570000, "status": "추가 확인 필요", "conditional": "세대주 확인", "verified": True}],
                      "cash_total_confirmed": confirmed, "cash_total_if_eligible": if_eligible, "merged": [], "blocked": [], "caveats": []},
             "compare": {"conditions": [{"question": "세대주인가요?", "delta": 3570000, "programs_if_yes": ["A01"]}], "amount_inputs": []}}
        js = "const won = n => n + '원';\n" + "\n".join(parts) + f"\nprocess.stdout.write(compactCombo({json.dumps(d, ensure_ascii=False)}));"
        return subprocess.run([node, "-e", js], capture_output=True, text=True, check=True).stdout

    def test_zero_confirmed_keeps_list(self):
        out = self.render(0, 3570000)
        self.assertIn("조건이 확인되면", out)
        self.assertNotIn("지금 기준 금액", out)
        self.assertIn("주택 침수 재난지원금", out)
        self.assertIn("이것만 확인하면 더 받아요", out)
        self.assertIn("세대주인가요?", out)

    def test_confirmed_unchanged(self):
        out = self.render(3570000, 3570000)
        self.assertIn("지금 기준 금액", out)
        self.assertIn("주택 침수 재난지원금", out)


if __name__ == "__main__":
    unittest.main()
