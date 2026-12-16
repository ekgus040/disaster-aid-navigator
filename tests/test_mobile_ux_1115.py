"""모바일 사용성(11.15.) — 뒤로가기·새로고침 유지, 결과 공유, 신고하는 곳, 할 일 체크, 기한 캘린더"""
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class MobileUxTest(unittest.TestCase):
    def test_history_and_restore(self):
        self.assertIn("window.addEventListener('popstate', () => openFromHash(false));", HTML)
        self.assertIn("history.pushState({r: 1}, '', h)", HTML)
        self.assertIn("$('#back').onclick = $('#back2').onclick = () => { ut('back'); toForm(); };", HTML)   # 11.17. 테스트 기록
        self.assertIn("if (location.hash.startsWith('#r=')) await openFromHash(true);", HTML)

    def test_share_link_has_no_personal_fields(self):
        # 공유 링크는 판정 요청 본문(LAST)만 — 도로명주소(state.road)·연락처는 담지 않음
        self.assertIn("const shareUrl = () => location.origin + location.pathname + (LAST ? '#r=' + encR(LAST) : '');", HTML)
        self.assertIn('id="shareBtn"', HTML)

    def test_office_uses_map_search_not_hardcoded_phone(self):
        self.assertIn("https://map.kakao.com/link/search/", HTML)
        self.assertIn("https://map.naver.com/p/search/", HTML)

    def test_todo_check_and_calendar(self):
        self.assertIn('<ol class="tdl">', HTML)
        self.assertIn("const TD_KEY = 'dn_todo_v1';", HTML)
        self.assertIn("'BEGIN:VCALENDAR'", HTML)
        self.assertIn("TRIGGER:-PT15H", HTML)
        # 캘린더는 할 일과 같은 기준 — 원문 확인 전 지자체 지원 제외
        self.assertIn("&& !(r.program.issuer === '지자체' && r.status !== '현재 확인 가능')).sort", HTML)


if __name__ == "__main__":
    unittest.main()
