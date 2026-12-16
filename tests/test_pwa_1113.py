"""11.13. 앱 설치·아이콘 — favicon 없음(탭에 지구본), 아이폰 아이콘 경로 404, 서비스 워커가 알림 켤 때만 등록."""
import json
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app.server import ICONS, app

WEB = Path(__file__).resolve().parent.parent / "web"


class Icons(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app)

    def test_icon_routes(self):
        for n in sorted(ICONS) + ["apple-touch-icon-precomposed.png"]:
            r = self.c.get("/" + n)
            self.assertEqual(r.status_code, 200, n)
            self.assertTrue(r.headers["content-type"].startswith("image/"), n)
        self.assertEqual(self.c.get("/nope.png").status_code, 404)
        for page in ("/", "/gov", "/admin", "/partner"):   # 아이콘 경로가 화면 경로를 가리지 않음
            self.assertEqual(self.c.get(page).status_code, 200, page)

    def test_icon_sizes(self):
        for n, size in [("icon-192.png", 192), ("icon-512.png", 512), ("icon-maskable-192.png", 192),
                        ("icon-maskable-512.png", 512), ("apple-touch-icon.png", 180), ("favicon-32.png", 32)]:
            self.assertEqual(Image.open(WEB / n).size, (size, size), n)
        self.assertEqual(Image.open(WEB / "apple-touch-icon.png").mode, "RGB")   # iOS는 투명 부분을 검게 칠함

    def test_manifest(self):
        m = json.loads((WEB / "manifest.webmanifest").read_text(encoding="utf-8"))
        purposes = {(i["sizes"], i["purpose"]) for i in m["icons"]}
        self.assertTrue({("192x192", "any"), ("512x512", "any"), ("192x192", "maskable"), ("512x512", "maskable")} <= purposes)
        self.assertEqual(m["id"], "/")
        self.assertEqual(m["display"], "standalone")
        for i in m["icons"]:
            self.assertTrue((WEB / i["src"].lstrip("/")).exists())


class Pages(unittest.TestCase):
    def test_favicon_on_every_page(self):
        for f in ("index.html", "admin.html", "gov.html", "partner.html"):
            s = (WEB / f).read_text(encoding="utf-8")
            self.assertIn('rel="icon" href="/favicon.ico"', s, f)
            self.assertIn('rel="apple-touch-icon" href="/apple-touch-icon.png"', s, f)

    def test_sw_registered_on_load_and_offline(self):
        s = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn("window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js')", s)
        self.assertIn("beforeinstallprompt", s)
        sw = (WEB / "sw.js").read_text(encoding="utf-8")
        self.assertIn("self.addEventListener('fetch'", sw)
        self.assertIn("r.mode === 'navigate'", sw)
        self.assertNotIn("/api/", sw.split("self.addEventListener('fetch'")[1].split("self.addEventListener('push'")[0])   # 판정은 캐시 안 함


if __name__ == "__main__":
    unittest.main()
