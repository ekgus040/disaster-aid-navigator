"""11.24. 실사용 의견(40대·노안, 40~50대)
- '쉬운 말로 설명 듣기'가 글만 보여 줌 → 설명을 소리로 읽고(한국어 음성), '다시 듣기'·'읽기 멈추기'
- 공식 피해신고서 미리 채우기가 입증 가이드 안에 접혀 못 찾음 → 신고 줄·피해 신고 카드에서 바로 엶
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")


class ExplainVoice(unittest.TestCase):
    def test_reads_explanation(self):
        self.assertIn("sayText(d.text, sb, out.querySelector('.exp-hint'))", HTML)
        self.assertIn("function sayText(text, btn, hint)", HTML)
        self.assertIn("u.lang = 'ko-KR'", HTML)
        self.assertIn("🔊 다시 듣기", HTML)

    def test_speak_event_allowed(self):
        import sys
        sys.path.insert(0, str(ROOT))
        from app import usertest
        self.assertIn("speak", usertest.EVENTS)
        self.assertTrue(usertest.VAL.match("exp:G15"))


class Form1Shortcut(unittest.TestCase):
    def test_links(self):
        self.assertIn("'<a href=\"#\" data-f1go>공식 신고서 미리 채우기</a>'", HTML)
        self.assertIn("e.target.closest('[data-f1go]')", HTML)
        self.assertIn("피해 기록지·공식 신고서 미리 채우기", HTML)

    def test_d01_card_button(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        i = HTML.index("const telHref"); j = HTML.index("document.addEventListener('click', e => { const b = e.target.closest('.ctc-b')")
        esc = HTML[HTML.index("const esc ="):HTML.index("\n", HTML.index("const esc ="))]
        r = {"program_id": "D01", "program": {"method": "신청", "via_report": False, "local_office": "행정복지센터", "contacts": []}}
        js = (esc + "\nconst SIDO={'48':'경남'}; const META={event:{crisis:'자연재난'}, areas:{'48220':{sigungu:'통영시'}}}; const LAST={sigungu_code:'48220', emd:'광도면'};\n"
              + HTML[i:j] + f"\nprocess.stdout.write(ctcHtml({json.dumps(r, ensure_ascii=False)}));")
        out = subprocess.run([node, "-e", js], capture_output=True, text=True, check=True).stdout
        self.assertIn("data-f1go", out)
        self.assertIn("광도면 행정복지센터 전화·위치", out)


if __name__ == "__main__":
    unittest.main()
