"""11.22. 오류 점검
- 받을 조합: 확정 금액이 0이면 '지금 기준 금액 0원'(못 받는다로 읽힘) → '조건이 확인되면 ○원'
- 긴급복지 출처가 다른 지자체(동대문구·수원시) 누리집 → 법제처 생활법령정보
- 실사용 3명 모두 설문 미응답(맨 끝 '저장·알림' 화면 아래) → 테스트 때 요약 화면으로
"""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")


class Sweep1122(unittest.TestCase):
    def test_combo_zero(self):
        # 11.24. 첫 줄만 바꾸고 아래 목록은 남겨야 함(첫 줄만 돌려주면 받을 조합 화면이 빈 화면)
        self.assertIn("? `<div class=\"lsum\">조건이 확인되면", HTML)
        self.assertNotIn("pl.cash_total_if_eligible) return `<div class=\"lsum\">조건이 확인되면", HTML)

    def test_welfare_source(self):
        d = json.loads((ROOT / "kb" / "programs.json").read_text(encoding="utf-8"))
        ps = d if isinstance(d, list) else d.get("programs", d)
        ps = ps if isinstance(ps, list) else list(ps.values())
        w = next(p for p in ps if p["id"] == "W01")
        titles = " ".join(s["title"] for s in w["verification"]["sources"])
        self.assertIn("법제처", titles)
        self.assertNotIn("수원시", titles)
        self.assertNotIn("동대문", titles)
        self.assertIn("783,000원", titles)

    def test_survey_on_summary(self):
        self.assertIn("if (sv.parentElement.id !== 'p-sum') $('#askBox').after(sv);", HTML)


if __name__ == "__main__":
    unittest.main()
