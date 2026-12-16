"""요청 수 제한(11.13.) — 공개 쓰기 API·유료 AI API는 IP별 10분에 정해진 횟수까지, 판정 API는 제한 없음."""
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from fastapi.testclient import TestClient  # noqa: E402

from app import server  # noqa: E402

FB = {"event_id": "EV-2026-08-GN-RAIN", "sigungu_code": "11110", "target": "주택", "helpful": True}   # 404(지역 아님) — 기록은 안 됨


class RateLimit(unittest.TestCase):
    def setUp(self):
        os.environ["RATE_LIMIT_TEST"] = "1"
        server.rate_reset()
        self.c = TestClient(server.app)

    def tearDown(self):
        os.environ.pop("RATE_LIMIT_TEST", None)
        server.rate_reset()

    def test_write_group_limited_per_ip(self):
        codes = [self.c.post("/api/feedback", json=FB).status_code for _ in range(10)]
        self.assertNotIn(429, codes)
        r = self.c.post("/api/feedback", json=FB)
        self.assertEqual(r.status_code, 429)
        self.assertIn("Retry-After", r.headers)
        self.assertEqual(self.c.post("/api/report", json={}).status_code, 429)   # 같은 묶음(쓰기)
        other = self.c.post("/api/feedback", json=FB, headers={"x-forwarded-for": "203.0.113.9"})
        self.assertEqual(other.status_code, 429)   # TestClient는 Caddy 뒤가 아니라 XFF를 믿지 않음(같은 IP)

    def test_analyze_not_limited(self):
        body = {"event_id": "EV-2026-08-GN-RAIN", "sigungu_code": "48310", "emd": "", "target": "주택",
                "damage_type": "침수", "extra": {}, "as_of": "2026-09-05"}
        self.assertTrue(all(self.c.post("/api/analyze", json=body).status_code == 200 for _ in range(25)))

    def test_proxy_ip(self):
        class R:
            client = type("C", (), {"host": "127.0.0.1"})()
            headers = {"x-forwarded-for": "198.51.100.7, 127.0.0.1"}
        self.assertEqual(server._client_ip(R()), "198.51.100.7")


if __name__ == "__main__":
    unittest.main()
