"""AI ①③⑤ 시연 기능 테스트 — 게시판 분류, 자연어 입력, 사진 기록 보조. 외부 API 없이."""
import base64
import os
import io
import json
import sys
import unittest
from datetime import datetime
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from ai import intake, notice, photo  # noqa: E402
from match import load_kb  # noqa: E402

_, EVENTS = load_kb()
EV = EVENTS["EV-2026-08-GN-RAIN"]
AREAS = EV["areas"]


class FakeLLM:
    def __init__(self, answer):
        self.answer = answer

    def available(self):
        return True

    def chat(self, system, user, **kw):
        return self.answer


def jpeg(taken: str | None = None, gps: tuple | None = None, size=(1600, 1200)) -> bytes:
    img = Image.new("RGB", size, (120, 110, 90))
    ex = Image.Exif()
    if taken:
        ex.get_ifd(0x8769)[36867] = taken
    if gps:
        def dms(x):
            d = int(x); m = int((x - d) * 60); s = round(((x - d) * 60 - m) * 60, 2)
            return (float(d), float(m), float(s))
        ex.get_ifd(0x8825).update({1: "N", 2: dms(gps[0]), 3: "E", 4: dms(gps[1])})
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=ex)
    return buf.getvalue()


class Intake(unittest.TestCase):
    def test_tenant_flood_tongyeong(self):
        r = intake.parse("통영 광도면에 사는데 1층 거실까지 물이 찼어요. 세 들어 살고 가족은 세 명이에요", AREAS)
        v = {k: s["value"] for k, s in r["slots"].items()}
        self.assertEqual((v["sigungu_code"], v["emd"], v["target"], v["damage_type"], v["tenure"], v["household_size"]),
                         ("48220", "광도면", "주택", "침수", "tenant", 3))
        self.assertEqual(r["missing"], [])

    def test_business(self):
        v = {k: s["value"] for k, s in intake.parse("거제 고현동에서 식당을 하는데 가게가 물에 잠겼어요", AREAS)["slots"].items()}
        self.assertEqual((v["target"], v["damage_type"], v["biz"], v["emd"]), ("사업장", "침수", "small", "고현동"))

    def test_pyeong_and_high_schooler(self):
        v = {k: s["value"] for k, s in intake.parse("우리 집 벽이 무너졌어요. 25평이고 고등학생 한 명 있어요. 4인 가구", AREAS)["slots"].items()}
        self.assertEqual((v["damage_type"], v["floor_area_m2"], v["high_schoolers"], v["household_size"]), ("반파", 83, 1, 4))

    def test_missing_asked_not_guessed(self):
        r = intake.parse("집이 떠내려갔어요", AREAS)
        self.assertIn("시·군", r["missing"])
        self.assertNotIn("tenure", r["slots"])

    def test_llm_value_without_evidence_dropped(self):
        llm = FakeLLM('{"tenure": {"value": "tenant", "evidence": "월세 살아요"}, "household_size": {"value": 2, "evidence": "둘이 살아요"}}')
        r = intake.parse("통영 도남동 집에 물이 들어왔어요. 둘이 살아요", AREAS, llm=llm)
        self.assertNotIn("tenure", r["slots"])                 # '월세'는 문장에 없음 → 버림
        self.assertEqual(r["slots"]["household_size"]["value"], 2)
        self.assertTrue(any("tenure" in x for x in r["dropped"]))


class BoardClassify(unittest.TestCase):
    def test_sample_posts(self):
        posts = json.loads((ROOT / "tests" / "fixtures" / "board_posts.json").read_text(encoding="utf-8"))["posts"]
        rel = [p["title"] for p in posts if notice.classify(p["title"], p["body"])["relevant"]]
        self.assertEqual(len(rel), 3)
        self.assertNotIn("2026년 하반기 귀농교육 교육생 모집", rel)

    def test_ambiguous_posts_go_to_llm(self):
        posts = json.loads((ROOT / "tests" / "fixtures" / "board_posts.json").read_text(encoding="utf-8"))["posts"]
        kepco = next(p for p in posts if p["source"] == "한국전력공사")
        c = notice.classify(kepco["title"], kepco["body"], llm=FakeLLM('{"relevant": true, "types": ["지원·감면"], "evidence": "특별재난지역으로 선포된 지역"}'))
        self.assertTrue(c["relevant"])                         # 지역명이 없어 규칙은 제외 → 경량 모델이 근거와 함께 관련 판단
        self.assertEqual(c["method"], "HCX-DASH-002 + 근거 검증")

    def test_llm_needs_evidence(self):
        c = notice.classify("수해 복구 자원봉사자 감사 행사", "봉사자 감사 행사", llm=FakeLLM('{"relevant": true, "types": ["지원·감면"], "evidence": "통영 지원"}'))
        self.assertFalse(c["relevant"])                        # 근거 구절이 글에 없음 → 규칙 결과 유지


class Photo(unittest.TestCase):
    NOW = datetime(2026, 8, 20, 12, 0)

    def test_good_photo(self):
        r = photo.check(jpeg("2026:08:17 09:30:00", (34.87, 128.43)), "48220", EV, now=self.NOW)
        self.assertEqual([c["ok"] for c in r["checks"]], [True, True, True])
        self.assertEqual(len(r["sha256"]), 64)
        self.assertNotIn("34.87", json.dumps(r))               # 좌표 원문은 돌려주지 않음

    def test_before_disaster_and_outside(self):
        r = photo.check(jpeg("2026:07:01 10:00:00", (37.56, 126.97)), "48310", EV, now=self.NOW)
        self.assertEqual([c["title"] for c in r["checks"]][:2], ["재난 이전 사진", "촬영 위치 불일치"])

    def test_no_exif(self):
        r = photo.check(jpeg(size=(800, 600)), "48220", EV, now=self.NOW)
        self.assertEqual([c["ok"] for c in r["checks"]], [None, None, False])

    def test_vision_judging_amount_is_dropped(self):
        bad = FakeLLM('{"shot": "근접", "seen": ["벽지"], "tip": "반파로 보여 350만 원 받을 수 있어요"}')
        self.assertIsNone(photo.check(jpeg("2026:08:17 09:30:00"), "48220", EV, llm=bad, now=self.NOW)["vision"])
        good = FakeLLM('{"shot": "근접", "seen": ["젖은 벽지", "수위선"], "tip": "줄자를 대고 수위선을 한 장 더 찍어 주세요"}')
        r = photo.check(jpeg("2026:08:17 09:30:00"), "48220", EV, llm=good, now=self.NOW)
        self.assertEqual(r["vision"]["seen"], ["젖은 벽지", "수위선"])


try:
    import fastapi  # noqa: F401
    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False


@unittest.skipUnless(HAS_FASTAPI, "fastapi 미설치 — pip install -r requirements.txt")
class Endpoints(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from app.server import app
        self.c = TestClient(app)

    def test_intake_photo_board(self):
        r = self.c.post("/api/intake", json={"text": "통영 광도면 집이 물에 잠겼어요"})
        self.assertEqual(r.json()["slots"]["emd"]["value"], "광도면")
        img = "data:image/jpeg;base64," + base64.b64encode(jpeg("2026:08:17 09:30:00")).decode()
        r = self.c.post("/api/photo/check", json={"image_base64": img, "sigungu_code": "48220"})
        self.assertEqual(r.status_code, 200)
        os.environ["ALLOW_OPEN_ADMIN"] = "1"  # 로컬 시연 모드(토큰 미설정 허용)
        try:
            self.assertEqual(sum(x["relevant"] for x in self.c.get("/api/admin/board").json()), 3)
        finally:
            del os.environ["ALLOW_OPEN_ADMIN"]

    def test_admin_closed_without_token(self):
        """ADMIN_TOKEN 미설정 서버에서는 운영 기능이 닫혀 있어야 함(10.28. 리뷰)"""
        if os.environ.get("ADMIN_TOKEN"):
            self.skipTest("환경에 ADMIN_TOKEN 설정됨")
        self.assertEqual(self.c.get("/api/admin/status").status_code, 503)
        self.assertEqual(self.c.post("/api/admin/update", json={"as_of": "2026-09-05", "live": True}).status_code, 503)
        self.assertEqual(self.c.get("/api/gov/dashboard").status_code, 503)


if __name__ == "__main__":
    unittest.main()


class Crisis(unittest.TestCase):
    """플랫폼 위기 데이터 어댑터 — 응답 명세 형식 예시로 검증 (실제 관측 기록 아님)"""

    def setUp(self):
        from engine import crisis
        self.c = crisis
        self.ev = crisis.parse(json.loads((ROOT / "tests" / "fixtures" / "crisis_format_example.json").read_text(encoding="utf-8")))

    def test_parse_and_area_filter(self):
        self.assertEqual([e.kind for e in self.ev], ["홍수경보", "댐 방류"])
        self.assertEqual(self.ev[0].area[0], (34.86, 128.40))          # '경도 위도' 표기도 (위도, 경도)로
        hits = self.c.events_for(self.ev, photo.BBOX["48220"], datetime(2026, 8, 15), datetime(2026, 8, 18, 23, 59))
        self.assertEqual([e.event_id for e in hits], ["EX-1"])         # 통영 범위 밖 댐 이벤트 제외

    def test_photo_cross_check(self):
        r = photo.check(jpeg("2026:08:16 09:00:00", (34.87, 128.43)), "48220", EV, now=Photo.NOW, crisis_events=self.ev)
        self.assertIn("홍수경보 영향범위 안", [c["title"] for c in r["checks"]])
        r = photo.check(jpeg("2026:08:16 09:00:00", (34.95, 128.50)), "48220", EV, now=Photo.NOW, crisis_events=self.ev)
        self.assertIn("홍수경보 이력 없음", [c["title"] for c in r["checks"]])
