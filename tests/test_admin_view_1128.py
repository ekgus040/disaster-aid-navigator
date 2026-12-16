"""11.28. 보기 전용 시연 — 발표 QR로 운영자 화면·지자체 현황판을 토큰 없이 둘러보기(읽기만)"""
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402

V = {"X-Admin-View": "1"}


class AdminView1128(unittest.TestCase):
    def setUp(self):
        self.env = {k: os.environ.get(k) for k in ("ALLOW_OPEN_ADMIN", "ADMIN_TOKEN", "ADMIN_PUBLIC_VIEW")}
        os.environ.pop("ALLOW_OPEN_ADMIN", None); os.environ.pop("ADMIN_PUBLIC_VIEW", None)
        os.environ["ADMIN_TOKEN"] = "t-1128"
        from app.server import app
        self.c = TestClient(app)

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_read_endpoints_open_in_view(self):
        for u in ("/api/admin/status", "/api/admin/layer2", "/api/admin/watch", "/api/gov/dashboard?sigungu=48310",
                  "/api/gov/reports?sigungu=48310"):
            self.assertEqual(self.c.get(u, headers=V).status_code, 200, u)
            self.assertEqual(self.c.get(u).status_code, 401, u)

    def test_write_and_private_stay_locked(self):
        for u in ("/api/admin/ut", "/api/admin/board", "/api/admin/gov24-candidates"):
            self.assertEqual(self.c.get(u, headers=V).status_code, 401, u)
        self.assertEqual(self.c.post("/api/admin/demo/seed", headers=V).status_code, 401)
        self.assertEqual(self.c.post("/api/admin/update", json={"as_of": "2026-09-05"}, headers=V).status_code, 401)
        self.assertEqual(self.c.post("/api/admin/watch/run", json={}, headers=V).status_code, 401)

    def test_view_reports_hide_real_rows(self):
        d = self.c.get("/api/gov/reports?sigungu=48310", headers=V).json()
        self.assertTrue(d["view_only"])
        self.assertTrue(all(r["demo"] for r in d["rows"]))

    def test_can_turn_off(self):
        os.environ["ADMIN_PUBLIC_VIEW"] = "0"
        self.assertEqual(self.c.get("/api/admin/status", headers=V).status_code, 401)

    def test_pages_have_view_mode(self):
        a = (ROOT / "web" / "admin.html").read_text(encoding="utf-8")
        g = (ROOT / "web" / "gov.html").read_text(encoding="utf-8")
        self.assertIn("const VIEW = new URLSearchParams(location.search).has('view') && !tok();", a)
        self.assertIn("'X-Admin-View': VIEW ? '1' : ''", a)
        self.assertIn("'X-Admin-View': VIEW ? '1' : ''", g)


if __name__ == "__main__":
    unittest.main()
