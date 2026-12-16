"""재난 대응 시작 신호 — 기상특보 연동 테스트 (외부 호출 없음).

픽스처는 기상청 기상특보 통보문(getWthrWrnMsg) 출력 항목명에 맞춘 '형식 예시'이며 실제 특보가 아니다."""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import store  # noqa: E402
from engine import weather_alert as wa  # noqa: E402

FAKE = {"response": {"header": {"resultCode": "00", "resultMsg": "NORMAL_SERVICE"}, "body": {"items": {"item": [
    {"stnId": "159", "tmFc": 202608151600, "tmSeq": 31, "t1": "[특보] 제08-31호 : 2026.08.15.16:00 / 호우주의보 발표(*)",
     "t2": "o 호우주의보 : 경상남도(거제, 통영, 고성)", "t6": "o 호우주의보 : 경상남도(거제, 통영, 고성)\no 풍랑주의보 : 남해동부앞바다"},
    {"stnId": "159", "tmFc": 202608152100, "tmSeq": 33, "t1": "[특보] 제08-33호 : 2026.08.15.21:00 / 호우경보 변경(*)",
     "t2": "o 호우경보 : 경상남도(거제)", "t6": "o 호우경보 : 경상남도(거제)\no 호우주의보 : 경상남도(통영, 고성), 부산"},
]}}}}


class FakeKma(wa.KmaClient):
    def __init__(self):
        super().__init__(key="test")
        self.calls = 0

    def messages(self, stn, start, end):
        self.calls += 1
        return wa._items(FAKE)


class WeatherAlert(unittest.TestCase):
    def setUp(self):
        wa._CACHE.update(at=0.0, data=None)

    def test_status_parse(self):
        a = wa.active_from_status("o 호우경보 : 경상남도(거제)\no 호우주의보 : 경상남도(통영, 고성), 부산")
        self.assertEqual({(x["name"], x["kind"]) for x in a}, {("거제", "호우경보"), ("통영", "호우주의보")})

    def test_ignores_other_warnings_and_regions(self):
        self.assertEqual(wa.active_from_status("o 풍랑주의보 : 남해동부앞바다\no 호우주의보 : 전라남도(여수)"), [])
        self.assertEqual(wa.active_from_status("o 강풍주의보 : 경상남도(거제, 통영)"), [])

    def test_summary_uses_latest_status(self):
        d = wa.load(client=FakeKma(), today=date(2026, 8, 16), force=True)
        self.assertTrue(d["available"])
        self.assertEqual({(x["name"], x["kind"]) for x in d["active"]}, {("거제", "호우경보"), ("통영", "호우주의보")})
        self.assertEqual(d["latest_at"], "2026-08-15T21:00")
        self.assertEqual(len(d["history"]), 2)

    def test_cache(self):
        c = FakeKma()
        wa.load(client=c, force=True)
        wa.load(client=c)
        self.assertEqual(c.calls, len(wa.STATIONS))

    def test_no_key(self):
        d = wa.load(client=wa.KmaClient(key=""))
        self.assertFalse(d["available"])
        self.assertIn("KMA_KEY", d["message"])

    def test_prealert_text_has_no_amount(self):
        t = wa.prealert_text(["거제", "통영"])
        self.assertIn("사진", t)
        self.assertNotRegex(t, r"\d+\s*(만\s*)?원|지원금")

    def test_prealert_only_target_sigungu_and_dry_run(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "t.db"
            prof = lambda sig: {"sigungu_code": sig, "emd": "", "target": "주택", "damage_type": "침수", "extra": {}}
            store.subscribe("010-1111-2222", prof("48310"), date(2026, 8, 22), path=db)
            store.subscribe("010-3333-4444", prof("48220"), date(2026, 8, 22), path=db)
            out = store.prealert(["48310"], wa.prealert_text(["거제"]), dry_run=True, today=date(2026, 8, 16), path=db)
            self.assertEqual(len(out), 1)
            self.assertTrue(out[0]["dry_run"])
            self.assertTrue(out[0]["phone"].endswith("2222"))

    def test_prealert_live_without_keys_is_not_counted_as_sent(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "t.db"
            store.subscribe("01055556666", {"sigungu_code": "48220", "emd": "", "target": "주택", "damage_type": "침수", "extra": {}},
                            date(2026, 8, 22), path=db)
            import os
            saved = {k: os.environ.pop(k, None) for k in ("SENS_ACCESS_KEY", "SENS_SECRET_KEY", "SENS_SERVICE_ID", "SENS_FROM")}
            try:
                out = store.prealert(["48220"], "x", dry_run=False, today=date(2026, 8, 16), path=db)
            finally:
                for k, v in saved.items():
                    if v is not None:
                        os.environ[k] = v
            self.assertIn("error", out[0])
            with store._conn(db) as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM notifications").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
