"""화면 HTML은 Cache-Control: no-cache — 배포 직후 휴대폰에서 예전 화면이 보이지 않게(11.15.)"""
import unittest
from fastapi.testclient import TestClient
from app.server import app


class NoCacheTest(unittest.TestCase):
    def test_html_pages_no_cache(self):
        c = TestClient(app)
        for path in ("/", "/gov", "/partner", "/admin"):
            r = c.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertEqual(r.headers.get("cache-control"), "no-cache", path)


if __name__ == "__main__":
    unittest.main()
