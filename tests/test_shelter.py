"""피해 직후 기능 — 이재민 임시주거시설 연동 테스트 (외부 호출 없음).

픽스처는 재난안전데이터공유플랫폼 DSSP-IF-10945 출력결과 명세(필드명)에 맞춘 '형식 예시'이며 실제 시설 정보가 아니다.
"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import shelter  # noqa: E402

FAKE = {"header": {"resultCode": "00"}, "totalCount": 4, "body": [
    {"ARCD": "4822025000", "ACMDFCLTY_SE_CD": "001", "VT_ACMDFCLTY_NM": "형식예시 광도초 체육관", "DTL_ADRES": "경상남도 통영시 광도면 예시리 1",
     "RN_DTL_ADRES": "경상남도 통영시 광도면 예시로 1", "VT_ACMD_PSBL_NMPR": "300", "LO": "128.4", "LA": "34.9"},
    {"ARCD": "4822025000", "ACMDFCLTY_SE_CD": "002", "VT_ACMDFCLTY_NM": "형식예시 광도 마을회관", "DTL_ADRES": "경상남도 통영시 광도면 예시리 2",
     "VT_ACMD_PSBL_NMPR": "40"},
    {"ARCD": "4831011100", "ACMDFCLTY_SE_CD": "018", "VT_ACMDFCLTY_NM": "형식예시 고현동 주민센터", "DTL_ADRES": "경상남도 거제시 고현동 예시 3",
     "VT_ACMD_PSBL_NMPR": "120"},
    {"ARCD": "4613000000", "VT_ACMDFCLTY_NM": "형식예시 다른 시", "DTL_ADRES": "전라남도 여수시 예시"},
]}


class FakeClient(shelter.ShelterClient):
    def __init__(self):
        super().__init__(key="test")
        self.calls = 0

    def page(self, no, size=1000):
        self.calls += 1
        return FAKE if no == 1 else {"body": []}


class Shelter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = shelter.CACHE
        shelter.CACHE = Path(self.tmp.name) / "shelters.json"

    def tearDown(self):
        shelter.CACHE = self.orig
        self.tmp.cleanup()

    def test_xml_parse_and_target_filter(self):
        d = shelter.load(date(2026, 10, 25), FakeClient())
        self.assertTrue(d["available"])
        self.assertEqual(len(d["shelters"]), 3)            # 여수시 제외
        s = {x["name"]: x for x in d["shelters"]}
        self.assertEqual(s["형식예시 광도초 체육관"]["emd"], "광도면")
        self.assertEqual(s["형식예시 광도초 체육관"]["capacity"], 300)
        self.assertEqual(s["형식예시 광도초 체육관"]["kind"], "학교")
        self.assertEqual(s["형식예시 고현동 주민센터"]["kind"], "공공시설")

    def test_cache_once_per_day(self):
        c = FakeClient()
        shelter.load(date(2026, 10, 25), c)
        shelter.load(date(2026, 10, 25), c)
        self.assertEqual(c.calls, 1)

    def test_no_key_is_pending_not_error(self):
        d = shelter.load(date(2026, 10, 25), shelter.ShelterClient(key=""))
        self.assertFalse(d["available"])
        self.assertIn("연동 대기", d["message"])

    def test_xml_fallback(self):
        x = shelter._xml_to_obj("<response><body><totalCount>1</totalCount><items><item><ARCD>4822025000</ARCD>"
                                "<VT_ACMDFCLTY_NM>형식예시</VT_ACMDFCLTY_NM><DTL_ADRES>경상남도 통영시 광도면 예시</DTL_ADRES></item></items></body></response>")
        self.assertEqual(shelter._total(x), 1)
        self.assertEqual(shelter.normalize(shelter._rows(x)[0])["emd"], "광도면")

    def test_for_area_prefers_same_emd_by_capacity(self):
        d = shelter.load(date(2026, 10, 25), FakeClient())
        a = shelter.for_area(d, "48220", "광도면")
        self.assertEqual(a["scope"], "emd")
        self.assertEqual([x["capacity"] for x in a["shelters"]], [300, 40])
        b = shelter.for_area(d, "48310", "장승포동")
        self.assertEqual(b["scope"], "sigungu")
        self.assertEqual(b["shelters"][0]["name"], "형식예시 고현동 주민센터")
        self.assertEqual(b["capacity_sigungu"], 120)

    def test_island_by_coord_when_address_missing(self):
        """11.26. 실서버 응답처럼 주소가 비어 emd=None이어도, 육지(광도면) 주민에게 섬(사량도) 시설은 빼고 섬 주민에게는 보여 준다."""
        def s(name, cap, lat, lon):
            return {"name": name, "kind": "학교", "sigungu_code": "48220", "emd": None, "address": None,
                    "capacity": cap, "lat": lat, "lon": lon, "tel": None}
        live = {"available": True, "shelters": [
            s("통영체육관", 1202, 34.85685634654587, 128.39755811643727), s("충무체육관", 991, 34.85126112273961, 128.42912273556732),
            s("인평초등학교", 335, 34.84219730683141, 128.39419107508482), s("사량중학교", 309, 34.844269140463645, 128.21956799719138),
            s("산양초등학교", 305, 34.8017738715355, 128.39073005847033), s("형식예시 한산 시설", 200, 34.78, 128.49),
            s("형식예시 욕지 시설", 150, 34.63, 128.27)]}
        land = [x["name"] for x in shelter.for_area(live, "48220", "광도면")["shelters"]]
        self.assertEqual(land, ["통영체육관", "충무체육관", "인평초등학교", "산양초등학교"])   # 섬 3곳 모두 빠짐
        isl = shelter.for_area(live, "48220", "사량면")
        self.assertEqual(isl["scope"], "emd")
        self.assertEqual([x["name"] for x in isl["shelters"]], ["사량중학교"])
        for nm in ("통영체육관", "충무체육관", "인평초등학교", "산양초등학교"):          # 시내·미륵도(산양읍)는 섬으로 보지 않음
            self.assertIsNone(shelter._emd_of(next(x for x in live["shelters"] if x["name"] == nm)))


if __name__ == "__main__":
    unittest.main()
