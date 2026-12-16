"""11.13. 접근성 자동 점검(axe) 결과 — 선택 칸 이름, 글씨 대비, 본문 영역, 결과 화면 제목."""
import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"


def lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def ratio(a, b):
    x, y = sorted([lum(a), lum(b)])
    return (y + 0.05) / (x + 0.05)


class A11y(unittest.TestCase):
    def test_selects_named(self):
        for f in ("index.html", "gov.html", "partner.html", "admin.html"):
            s = (WEB / f).read_text(encoding="utf-8")
            body = s[s.find("<body"):s.find("<script")]
            for m in re.finditer(r"<select\b[^>]*>", body):
                tag = m.group(0)
                sid = re.search(r'id="([^"]+)"', tag)
                labelled = "aria-label" in tag or (sid and f'for="{sid.group(1)}"' in body)
                wrapped = body.rfind("<label", 0, m.start()) > body.rfind("</label>", 0, m.start())
                self.assertTrue(labelled or wrapped, f"{f}: {tag}")

    def test_sub_text_contrast(self):
        for f, bgs in (("index.html", ["#F2F4F6", "#FFFFFF", "#E8F1FD"]), ("admin.html", ["#F2F4F6", "#FFFFFF", "#E8F1FD"])):
            s = (WEB / f).read_text(encoding="utf-8")
            sub = re.search(r"--sub:(#[0-9A-Fa-f]{6})", s).group(1)
            for bg in bgs:
                self.assertGreaterEqual(ratio(sub, bg), 4.5, f"{f} {sub} on {bg}")
        g = (WEB / "gov.html").read_text(encoding="utf-8")
        self.assertGreaterEqual(ratio(re.search(r"--mute:(#[0-9A-Fa-f]{6})", g).group(1), "#FFFFFF"), 4.5)
        self.assertIn("dark = bg === 'var(--s5)';", g)

    def test_main_landmark(self):
        for f in ("index.html", "gov.html", "partner.html", "admin.html"):
            s = (WEB / f).read_text(encoding="utf-8")
            self.assertEqual(s.count("<main"), 1, f)
            self.assertEqual(s.count("</main>"), 1, f)

    def test_result_heading_and_focusable_code(self):
        self.assertIn('role="heading" aria-level="1">내 지원 결과', (WEB / "index.html").read_text(encoding="utf-8"))
        self.assertIn('<pre id="curl" tabindex="0"', (WEB / "partner.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
