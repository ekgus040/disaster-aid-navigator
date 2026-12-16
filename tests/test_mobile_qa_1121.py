"""11.21. 휴대폰 점검 — 아이폰(사파리)·안드로이드(크롬) 크기 6종에서 발견한 것."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import usertest as ut  # noqa: E402

W = ROOT / "web"
HTML = (W / "index.html").read_text(encoding="utf-8")


class MobileQA(unittest.TestCase):
    def test_reported_not_red(self):
        self.assertIn("!!(s2 && s2.deadline && s2.d_day < 0) && !REP()", HTML)       # 신고했으면 빨간 상자 아님
        self.assertIn("s.id === 'S2' && s.d_day < 0 && REP() ? '<span class=\"lv\">신고 완료</span>'", HTML)   # 입증 가이드 2단계

    def test_tap_targets(self):
        self.assertIn("padding:10px 4px;min-height:44px}", HTML)                    # 토스트 '보기' 버튼
        a = (W / "admin.html").read_text(encoding="utf-8")
        self.assertIn(".links a{color:var(--accent);font-weight:700;text-decoration:none;display:inline-flex;align-items:center;min-height:44px}", a)
        self.assertIn("min-height:44px;box-sizing:border-box}", a)
        self.assertIn("min-width:44px;min-height:44px", (W / "data.html").read_text(encoding="utf-8"))

    def test_form1_logged(self):
        """공식 신고서 만들기가 테스트 기록에 남음 — 전엔 'form1'이 허용 목록에 없고 값의 '/'도 거부돼 버려졌음"""
        self.assertTrue(ut.valid("P01", "abcdefgh1", "form1", "n:3"))
        self.assertFalse(ut.valid("P01", "abcdefgh1", "form1", "3/7"))

    def test_ios_safe(self):
        """사파리 탭(알림·음성 인식 없음)에서도 스크립트가 멈추지 않게 — 기능 확인 후 사용"""
        self.assertIn("'PushManager' in window && 'Notification' in window", HTML)
        self.assertIn("window.SpeechRecognition || window.webkitSpeechRecognition", HTML)
        self.assertNotRegex(HTML, r"\(\?<[=!]")    # 정규식 lookbehind는 iOS 16.4 미만에서 문법 오류로 전체 스크립트가 멈춤
        self.assertIn("viewport-fit=cover", HTML)


if __name__ == "__main__":
    unittest.main()
