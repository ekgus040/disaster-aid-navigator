"""11.24. 실사용 의견 반영: 연령대 선택지를 나누고, 글로 적기를 녹음과 같은 무게로"""
import re, unittest
from pathlib import Path
from app import usertest

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class AgeChoices(unittest.TestCase):
    def test_age_buttons_are_distinct(self):
        seg = re.search(r'<div class="seg" id="utAge">(.*?)</div>', HTML).group(1)
        labels = re.findall(r'<button data-v="(\d+)">([^<]+)</button>', seg)
        self.assertEqual([l for _, l in labels], ["20대 이하", "30대", "40대", "50대", "60대", "70대 이상"])
        for v, l in labels:
            self.assertEqual(usertest.AGES[v], l)

    def test_old_code_kept_for_earlier_records(self):
        self.assertEqual(usertest.AGES["40"], "40대 이하(11.24. 이전)")
        self.assertEqual(usertest._age([{"ev": "consent", "val": "age=41"}]), "40대")


class TextInputEqual(unittest.TestCase):
    def test_tile_names_text_first(self):
        self.assertIn("<b>글이나 말로 설명하기</b>", HTML)
        self.assertNotIn("<b>말로 설명하기</b>", HTML)

    def test_recording_privacy_note(self):
        self.assertIn("목소리는 저장하지 않아요", HTML)


if __name__ == "__main__":
    unittest.main()


class SecondTester(unittest.TestCase):
    """11.24. 두 번째 의견: 고등학생 수를 왜 따로 묻는지, 저장·알림에서 막힘"""
    def test_high_school_reason(self):
        self.assertIn('id="hsWhy"', HTML)
        self.assertIn("수업료 면제", HTML[HTML.index('id="hsWhy"'):HTML.index('id="hsWhy"') + 200])

    def test_alert_card_first(self):
        self.assertLess(HTML.index('id="subBox"'), HTML.index('id="svBox"'))

    def test_inapp_open_external(self):
        self.assertIn("kakaotalk://web/openExternal?url=", HTML)
        self.assertIn("if (IN_APP) return inAppNote();", HTML)
