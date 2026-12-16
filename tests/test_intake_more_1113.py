"""11.13. 자연어 입력 추가 점검 — 지난 재난 지역 이름·같은 이름 면·조사·오인 표현."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ai import intake  # noqa: E402
from app.server import load_kb  # noqa: E402

EV = load_kb()[1]
A, F, T, R = (EV[k]["areas"] for k in ("EV-2026-08-GN-RAIN", "EV-2025-03-YN-FIRE", "EV-2020-09-TYPHOON", "EV-2025-07-GN-RAIN"))


def slots(text, areas):
    r = intake.parse(text, areas)
    return {k: v["value"] for k, v in r["slots"].items()}, r["dropped"]


class Places(unittest.TestCase):
    def test_gun_without_suffix(self):
        self.assertEqual(slots("집이 전부 타버렸어요 산청 시천면", F)[0]["sigungu_code"], "48860")
        self.assertEqual(slots("울주 언양읍 집이 반 탔어요", F)[0]["sigungu_code"], "31710")
        self.assertEqual(slots("거제도 집", A)[0]["sigungu_code"], "48310")
        self.assertNotIn("sigungu_code", slots("영양가 있는 밥", F)[0])

    def test_two_places_named(self):
        s, d = slots("산청이랑 하동에 집이 있어요", F)
        self.assertNotIn("sigungu_code", s)
        self.assertIn("산청군·하동군", d[0])
        self.assertNotIn("거제", d[0])   # 예전엔 어느 재난이든 '거제시와 통영시'

    def test_same_emd_name_in_two_gun(self):
        self.assertEqual(slots("울진 북면 집이 잠겼어요", T)[0]["sigungu_code"], "47930")
        self.assertEqual(slots("울릉 북면 집이 잠겼어요", T)[0]["sigungu_code"], "47940")
        s, d = slots("북면 집이 잠겼어요", T)
        self.assertNotIn("sigungu_code", s)
        self.assertIn("울릉군·울진군에 모두", d[0])

    def test_seomyeon_document(self):
        self.assertNotIn("sigungu_code", slots("서면으로 신청해야 하나요? 집이 잠겼어요", T)[0])
        self.assertEqual(slots("울릉 서면 집이 잠겼어요", T)[0]["emd"], "서면")

    def test_josa(self):
        d = slots("울진 북면이 아니라 거제 광도면 집", A)[1]
        self.assertTrue(all("와 " not in x or "시와 " in x for x in d))


class Words(unittest.TestCase):
    def test_city_center_is_not_my_house(self):
        self.assertNotIn("tenure", slots("통영 시내 집", A)[0])
        self.assertEqual(slots("내 집이 잠겼어요", A)[0]["tenure"], "own_live")

    def test_fire_damage(self):
        self.assertEqual(slots("집이 다 탔어요", F)[0]["damage_type"], "전파")
        self.assertEqual(slots("집이 전소됐어요", F)[0]["damage_type"], "전파")
        self.assertEqual(slots("집이 반 탔어요", F)[0]["damage_type"], "반파")
        self.assertNotIn("damage_type", slots("밥을 다 태웠어요", A)[0])

    def test_water_level(self):
        self.assertEqual(slots("반지하 전세 살아요 물이 무릎까지", A)[0]["damage_type"], "침수")
        self.assertEqual(slots("밀양 하남읍 집 잠김", R)[0]["damage_type"], "침수")

    def test_household_phrases(self):
        self.assertEqual(slots("고등학생 아들 하나 있어요. 4인 가족이에요", A)[0]["household_size"], 4)
        self.assertNotIn("household_size", slots("가게 직원이 다섯 명이에요. 가게가 잠겼어요", A)[0])
        self.assertNotIn("household_size", slots("직원들은 셋이에요", A)[0])


if __name__ == "__main__":
    unittest.main()


class Photo(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_ai_demo import jpeg
        from ai import photo
        self.jpeg, self.photo = jpeg, photo

    def title(self, r, key):
        return next(c for c in r["checks"] if key in c["title"] or key in c["detail"])

    def test_late_photo_flagged(self):
        from datetime import datetime
        ev = EV["EV-2020-09-TYPHOON"]
        r = self.photo.check(self.jpeg("2025:03:25 10:00:00"), "47930", ev, now=datetime(2026, 11, 13))
        c = r["checks"][0]
        self.assertEqual(c["title"], "재난 한참 뒤 사진")
        self.assertIsNone(c["ok"])
        r = self.photo.check(self.jpeg("2020:09:05 10:00:00"), "47930", ev, now=datetime(2026, 11, 13))
        self.assertEqual(r["checks"][0]["title"], "촬영 시각 확인")

    def test_no_bbox_not_mismatch(self):
        from datetime import datetime
        ev = EV["EV-2025-03-YN-FIRE"]
        r = self.photo.check(self.jpeg("2025:03:25 10:00:00", (35.41, 127.87)), "48860", ev, now=datetime(2025, 3, 26))
        c = next(c for c in r["checks"] if "위치" in c["title"])
        self.assertEqual(c["title"], "촬영 위치 미확인")
        self.assertIsNone(c["ok"])

    def test_ui_demo_event_photo_no_crash(self):
        html = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")
        # 11.18.: 시·군 보내기 칸(rpN 사진 수)이 없어지고 기기에서 만드는 피해 기록지로 — 사진 기록은 PHOTOS에 그대로 모임
        self.assertNotIn("$('#rpN')", html)
        self.assertIn("if (!PHOTOS.some(p => p.sha256 === d.sha256)) PHOTOS.push(", html)
        self.assertIn("한참 뒤/", html)
