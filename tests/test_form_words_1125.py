"""11.25. 실사용(50대) — '신고서에 꼭 적을 칸'이라는 말이 이해가 잘 안 됨, '피해 신고서에 적을 내용'이 쉽고 명확

칸별 설명을 풀어 쓴 안(글이 길어짐)은 비교 화면을 보고 지금 화면이 더 깔끔하다고 해서 버리고, 제목만 바꿈
"""
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")


class FormTitle(unittest.TestCase):
    def test_title(self):
        self.assertNotIn("신고서에 꼭 적을 칸", HTML)
        self.assertEqual(HTML.count("피해 신고서에 적을 내용"), 3)   # 간단 화면 2곳 + 자세한 화면 1곳


if __name__ == "__main__":
    unittest.main()
