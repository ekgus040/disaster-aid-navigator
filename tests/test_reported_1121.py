"""'피해 신고 했어요'를 고른 사람에게 '기한 지남 — 바로 문의'를 띄우지 않음(11.21. 실사용 테스트 전 점검)."""
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class Reported(unittest.TestCase):
    def test_wiring(self):
        self.assertIn("const REP = () => !!(LAST && LAST.extra && LAST.extra.reported === true);", HTML)
        self.assertEqual(HTML.count("REP()"), 8)   # 신고 줄 바로 가기(11.22.) · 목록 머리·할 일·기한 줄 2곳·피해 신고 줄 + 기한 상자 색·입증 가이드 2단계(11.21. 휴대폰 점검)
        self.assertIn("피해 신고 완료 — 조사 뒤 계좌로 지급돼요", HTML)
        self.assertIn("피해 신고 기한 지남 — 못 했다면 행정복지센터에 문의", HTML)   # 고르지 않으면 그대로
