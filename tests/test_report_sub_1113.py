"""11.13. 피해 기록·알림 신청 점검 — '모름'이 '세입'으로, 두 번 보내기, 대상 밖 시·군 구독, 푸시 주소 제한."""
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import push
from app.server import _tenure, app

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")
BASE = {"sigungu_code": "11110", "emd": None, "target": "주택", "damage_type": "침수", "extra": {}, "as_of": "2026-08-20", "consent": True}
SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/x", "keys": {"p256dh": "a", "auth": "b"}}



# 11.18.: 문자 알림·사전 접수는 기본 꺼짐(개인정보 최소화) — 이 테스트는 켠 상태(COLLECT_PERSONAL=1)의 동작을 확인
_PREV = None


def setUpModule():
    global _PREV
    import os
    _PREV = os.environ.get("COLLECT_PERSONAL")
    os.environ["COLLECT_PERSONAL"] = "1"


def tearDownModule():
    import os
    if _PREV is None:
        os.environ.pop("COLLECT_PERSONAL", None)
    else:
        os.environ["COLLECT_PERSONAL"] = _PREV

class Tenure(unittest.TestCase):
    def test_unknown_is_blank(self):
        self.assertEqual(_tenure({}), "")
        self.assertEqual(_tenure({"is_owner": False}), "")   # 소유자 아님 ≠ 세입(가족 집 등)

    def test_known(self):
        self.assertEqual(_tenure({"is_owner": True, "is_tenant": False, "is_resident": True}), "소유(거주)")
        self.assertEqual(_tenure({"is_owner": True, "is_tenant": False, "is_resident": False}), "소유(비거주)")
        self.assertEqual(_tenure({"is_owner": True}), "소유")
        self.assertEqual(_tenure({"is_owner": False, "is_tenant": True, "is_resident": True}), "세입")


class OutsideArea(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app)

    def test_subscribe_outside_rejected(self):
        self.assertEqual(self.c.post("/api/subscribe", json={**BASE, "phone": "010-1234-5678"}).status_code, 404)

    def test_push_outside_rejected(self):
        self.assertEqual(self.c.post("/api/push/subscribe", json={**BASE, "subscription": SUB}).status_code, 404)


class PushHosts(unittest.TestCase):
    def test_known_services(self):
        for ep in ["https://fcm.googleapis.com/fcm/send/x", "https://updates.push.services.mozilla.com/wpush/v2/x",
                   "https://web.push.apple.com/x", "https://wns2-par02p.notify.windows.com/w/?token=x"]:
            self.assertTrue(push.valid_subscription({**SUB, "endpoint": ep}), ep)

    def test_other_hosts_rejected(self):
        for ep in ["https://example.com/x", "https://127.0.0.1/x", "https://fcm.googleapis.com.evil.io/x",
                   "http://fcm.googleapis.com/x", "https://localhost:8000/api/admin"]:
            self.assertFalse(push.valid_subscription({**SUB, "endpoint": ep}), ep)


class SendTwice(unittest.TestCase):
    def test_button_locked(self):
        # 11.18.: 서버로 보내지 않고 기기에서 기록지만 열므로 두 번 접수될 일이 없음
        self.assertNotIn("fetch('/api/report'", HTML)
        self.assertIn("const w = window.open('', '_blank');", HTML)


if __name__ == "__main__":
    unittest.main()
