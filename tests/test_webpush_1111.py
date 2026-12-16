"""웹 푸시 알림 — 문자 발신번호 등록 전에도 '바뀌면 알려줌'이 실제로 동작하도록 (11.11.)"""
import base64
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402

from app import push, store  # noqa: E402

SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/test-1", "keys": {"p256dh": "BPx", "auth": "au"}}
P_GWANGDO = {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수", "extra": {"is_resident": True}}


class PushKeys(unittest.TestCase):
    def setUp(self):
        self.key = Path(tempfile.mkdtemp()) / "vapid.pem"
        self.old = os.environ.get("VAPID_PRIVATE_KEY_FILE")
        os.environ["VAPID_PRIVATE_KEY_FILE"] = str(self.key)

    def tearDown(self):
        if self.old is None:
            os.environ.pop("VAPID_PRIVATE_KEY_FILE", None)
        else:
            os.environ["VAPID_PRIVATE_KEY_FILE"] = self.old

    def test_key_created_once_and_public_key_is_p256_point(self):
        k1 = push.public_key()
        self.assertTrue(self.key.exists())
        self.assertEqual(oct(self.key.stat().st_mode)[-3:], "600")          # 개인키는 소유자만 읽기
        self.assertEqual(push.public_key(), k1)                            # 다시 만들지 않음(배포해도 구독 유지)
        raw = base64.urlsafe_b64decode(k1 + "=" * (-len(k1) % 4))
        self.assertEqual((len(raw), raw[0]), (65, 4))                       # 압축 안 한 P-256 점

    def test_subscription_validation(self):
        self.assertTrue(push.valid_subscription(SUB))
        self.assertFalse(push.valid_subscription({**SUB, "endpoint": "http://evil.example/x"}))
        self.assertFalse(push.valid_subscription({"endpoint": SUB["endpoint"], "keys": {}}))
        self.assertFalse(push.valid_subscription(None))


class PushStore(unittest.TestCase):
    def setUp(self):
        self.db = Path(tempfile.mkdtemp()) / "t.db"
        self.sent, self.orig = [], push.send

    def tearDown(self):
        push.send = self.orig

    def fake(self, result):
        def f(sub, title, body, url="/", dry_run=False):
            self.sent.append((sub["endpoint"], title, body))
            return {"type": "PUSH", "dry_run": dry_run} if dry_run else {"type": "PUSH", "dry_run": False, **result}
        push.send = f

    def test_same_device_resubscribe_updates_not_duplicates(self):
        a = store.push_subscribe(SUB, P_GWANGDO, date(2026, 8, 22), path=self.db)
        b = store.push_subscribe(SUB, {**P_GWANGDO, "damage_type": "반파"}, date(2026, 8, 22), path=self.db)
        self.assertEqual(a, b)
        self.assertEqual(store.push_get(a, path=self.db)["endpoint"], SUB["endpoint"])
        self.assertTrue(store.push_unsubscribe(a, path=self.db))
        self.assertIsNone(store.push_get(a, path=self.db))

    def test_expansion_pushes_once_without_phone(self):
        self.fake({})
        store.push_subscribe(SUB, P_GWANGDO, date(2026, 8, 22), path=self.db)
        pre = store.run_push_update(date(2026, 9, 5), path=self.db)                       # 미리보기
        self.assertEqual(len(pre), 1)
        self.assertTrue(pre[0]["dry_run"])
        self.assertIn("새로 해당되는 지원 5건", pre[0]["text"])                            # 통영 전역 확대
        self.assertNotIn("[재난지원 내비게이터]", self.sent[0][2])                         # 푸시 본문은 접두어 없이
        self.assertEqual(len(store.run_push_update(date(2026, 9, 5), path=self.db)), 1)   # 미리보기는 기록 안 함
        live = store.run_push_update(date(2026, 9, 5), dry_run=False, path=self.db)
        self.assertFalse(live[0]["dry_run"])
        self.assertEqual(live[0]["phone"], "이 기기 알림")
        self.assertEqual(store.run_push_update(date(2026, 9, 6), path=self.db), [])      # 보낸 변화는 다시 안 보냄

    def test_failed_push_is_retried_and_gone_device_deleted(self):
        sid = store.push_subscribe(SUB, P_GWANGDO, date(2026, 8, 22), path=self.db)
        self.fake({"error": "푸시 실패(500)"})
        self.assertTrue(store.run_push_update(date(2026, 9, 5), dry_run=False, path=self.db)[0]["error"])
        self.assertEqual(len(store.run_push_update(date(2026, 9, 6), path=self.db)), 1)   # 실패는 다음에 다시
        self.fake({"error": "푸시 실패(410)", "gone": True})
        self.assertIn("해지", store.run_push_update(date(2026, 9, 5), dry_run=False, path=self.db)[0]["error"])
        self.assertIsNone(store.push_get(sid, path=self.db))                               # 해지된 기기는 삭제

    def test_prealert_only_matching_sigungu(self):
        self.fake({})
        store.push_subscribe(SUB, P_GWANGDO, date(2026, 8, 22), path=self.db)
        self.assertEqual(store.push_prealert(["48310"], "x", path=self.db), [])
        self.assertEqual(len(store.push_prealert(["48220"], "x", path=self.db)), 1)


class PushApi(unittest.TestCase):
    def setUp(self):
        from app.server import app
        self.c = TestClient(app)
        self.body = {"event_id": "EV-2026-08-GN-RAIN", "sigungu_code": "48220", "emd": "광도면", "target": "주택",
                     "damage_type": "침수", "as_of": "2026-08-22", "subscription": SUB, "consent": True}

    def test_rejects_without_consent_demo_event_or_bad_subscription(self):
        self.assertEqual(self.c.post("/api/push/subscribe", json={**self.body, "consent": False}).status_code, 400)
        self.assertEqual(self.c.post("/api/push/subscribe", json={**self.body, "event_id": "EV-2020-09-TYPHOON"}).status_code, 422)
        bad = {**self.body, "subscription": {"endpoint": "http://x", "keys": {}}}
        self.assertEqual(self.c.post("/api/push/subscribe", json=bad).status_code, 422)

    def test_service_worker_and_manifest_served(self):
        r = self.c.get("/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("service-worker-allowed"), "/")
        self.assertIn("showNotification", r.text)
        m = self.c.get("/manifest.webmanifest")
        self.assertEqual(m.json()["start_url"], "/")
        self.assertEqual(self.c.get("/icon-192.png").headers["content-type"], "image/png")
        self.assertIn('rel="manifest"', self.c.get("/").text)


if __name__ == "__main__":
    unittest.main()
