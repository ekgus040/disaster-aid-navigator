"""11.13. 실제 행안부 RSS 점검에서 나온 문제 — KST 시간대·큰 피드·깨진 RSS."""
import io
import unittest
from unittest import mock

from app import watch


class PubDate(unittest.TestCase):
    def test_kst_afternoon_stays_same_day(self):
        # 실제 피드 형식(대문자 요일·월, KST). 예전엔 15시 이후가 다음 날로 찍혔음
        self.assertEqual(watch._pubdate("THU, 12 NOV 2026 16:00:00 KST"), "2026-11-12")
        self.assertEqual(watch._pubdate("THU, 12 NOV 2026 23:59:00 KST"), "2026-11-12")
        self.assertEqual(watch._pubdate("Thu, 12 Nov 2026 00:10:00 KST"), "2026-11-12")

    def test_offsets_and_fallback(self):
        self.assertEqual(watch._pubdate("Thu, 12 Nov 2026 23:30:00 +0900"), "2026-11-12")
        self.assertEqual(watch._pubdate("Thu, 12 Nov 2026 16:00:00 GMT"), "2026-11-13")
        self.assertEqual(watch._pubdate("2026.11.12"), "2026-11-12")
        self.assertIsNone(watch._pubdate(""))


class Fetch(unittest.TestCase):
    def _open(self, body):
        cm = mock.MagicMock()
        cm.__enter__.return_value = io.BytesIO(body)
        return mock.patch("urllib.request.urlopen", return_value=cm)

    def test_big_feed_reports_error_not_zero(self):
        with mock.patch.object(watch, "MAX_BYTES", 100), self._open(b"x" * 101):
            with self.assertRaises(ValueError):
                watch.fetch("https://example.org/rss")

    def test_feed_within_limit(self):
        with mock.patch.object(watch, "MAX_BYTES", 100), self._open(b"x" * 100):
            self.assertEqual(len(watch.fetch("https://example.org/rss")), 100)

    def test_limit_fits_real_feed(self):
        self.assertGreaterEqual(watch.MAX_BYTES, 5_000_000)   # 11.13. 실제 1.07MB


class BrokenRss(unittest.TestCase):
    def test_broken_rss_is_error(self):
        with self.assertRaises(ValueError):
            watch.parse_any(b'<?xml version="1.0"?><rss><channel><item><title>x', "https://example.org/rss")

    def test_run_marks_feed_failed(self):
        with mock.patch.dict("os.environ", {"DECL_FEEDS": "https://example.org/rss", "LOCAL_FEEDS": "off"}), \
             mock.patch.object(watch, "state_path", return_value=__import__("pathlib").Path(self._tmp()) ):
            watch.run([], llm=None, fetcher=lambda u: b'<?xml version="1.0"?><rss><channel><item>')
            st = watch.load_state()["feeds"]["https://example.org/rss"]
            self.assertFalse(st["ok"])
            self.assertIn("RSS", st["error"])

    def _tmp(self):
        import tempfile, os
        d = tempfile.mkdtemp()
        return os.path.join(d, "w.json")


if __name__ == "__main__":
    unittest.main()
