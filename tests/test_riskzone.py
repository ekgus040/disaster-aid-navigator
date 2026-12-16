"""평시 기능 — 재해위험지구 연동 테스트 (외부 호출 없음).

픽스처는 API 출력 명세(필드명)에 맞춘 '형식 예시'이며 실제 지구 정보가 아니다.
"""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import riskzone  # noqa: E402

FAKE = {"header": {"resultCode": "00"}, "totalCount": 4, "body": [
    {"DST_RSK_DSTRCT_MNG_NO": "T-1", "DST_RSK_DSTRCT_NM": "형식예시 침수위험지구 A", "STDG_CD": "4822034000",
     "DST_RSK_DSTRCT_HONU": "경상남도 통영시 광도면 예시리 1", "DSGN_YMD": "20190301", "RMV_YMD": "",
     "RSK_FACTR_CN": "저지대 배수 불량(예시)", "DAM_DAY_RNFL": "210.5", "HAB_NOHO": "12"},
    {"DST_RSK_DSTRCT_MNG_NO": "T-2", "DST_RSK_DSTRCT_NM": "형식예시 해제된 지구", "STDG_CD": "4822034000",
     "DST_RSK_DSTRCT_HONU": "경상남도 통영시 광도면 예시리 2", "DSGN_YMD": "20100101", "RMV_YMD": "20200101"},
    {"DST_RSK_DSTRCT_MNG_NO": "T-3", "DST_RSK_DSTRCT_NM": "형식예시 거제 지구", "STDG_CD": "4831010900",
     "DST_RSK_DSTRCT_HONU": "경상남도 거제시 고현동 예시 3", "DSGN_YMD": "20200505"},
    {"DST_RSK_DSTRCT_MNG_NO": "T-4", "DST_RSK_DSTRCT_NM": "형식예시 다른 시 지구", "STDG_CD": "1111010100",
     "DST_RSK_DSTRCT_HONU": "서울특별시 종로구 예시동"},
]}


class FakeClient(riskzone.RiskZoneClient):
    def __init__(self):
        super().__init__(key="test")
        self.calls = 0

    def page(self, no, size=1000):
        self.calls += 1
        return FAKE if no == 1 else {"body": []}


class RiskZone(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig = riskzone.CACHE
        riskzone.CACHE = Path(self.tmp.name) / "riskzones.json"

    def tearDown(self):
        riskzone.CACHE = self.orig
        self.tmp.cleanup()

    def test_filters_target_area_and_removed(self):
        zones = FakeClient().fetch_all()
        self.assertEqual(sorted(z["id"] for z in zones), ["T-1", "T-3"])
        a = next(z for z in zones if z["id"] == "T-1")
        self.assertEqual((a["sigungu_code"], a["emd"], a["designated"], a["rain_day_mm"]), ("48220", "광도면", "2019-03-01", 210.5))
        self.assertEqual(next(z for z in zones if z["id"] == "T-3")["emd"], "고현동")

    def test_cache_once_per_day(self):
        c = FakeClient()
        riskzone.load(date(2026, 10, 22), client=c)
        riskzone.load(date(2026, 10, 22), client=c)
        self.assertEqual(c.calls, 1)
        self.assertTrue(json.loads(riskzone.CACHE.read_text(encoding="utf-8"))["available"])

    def test_no_key_is_pending_not_error(self):
        d = riskzone.load(date(2026, 10, 22), client=riskzone.RiskZoneClient(key=""))
        self.assertFalse(d["available"])
        self.assertIn("연동 대기", d["message"])

    def test_for_area(self):
        d = riskzone.load(date(2026, 10, 22), client=FakeClient())
        a = riskzone.for_area(d, "48220", "광도면")
        self.assertEqual((a["in_sigungu"], len(a["in_emd"]), a["by_emd"]), (1, 1, {"광도면": 1}))


class LegalCodeEmd(unittest.TestCase):
    """실데이터(10.30.) 형태 — 주소 칸이 비어 있거나 '.'·지점번호뿐이라 법정동코드로 읍면동을 찾는다 (가상 지구명)"""

    def z(self, code, addr=None):
        return riskzone.normalize({"DST_RSK_DSTRCT_MNG_NO": "X", "DST_RSK_DSTRCT_NM": "형식예시 지구",
                                   "STDG_CD": code, "DST_RSK_DSTRCT_HONU": addr})

    def test_ri_code_without_address(self):
        z = self.z("4831039024")
        self.assertEqual((z["emd"], z["legal"]), ("장목면", "장목면 송진포리"))

    def test_legal_dong_to_admin(self):
        self.assertEqual(self.z("4831011400")["emd"], "수양동")      # 수월동 → 수양동
        self.assertEqual(self.z("4831010700", "덕포해수욕장 일원")["emd"], "옥포2동")
        self.assertEqual(self.z("4822011700")["emd"], "봉평동")      # 통영 도남동 → 봉평동

    def test_split_legal_dong_is_candidate_not_guess(self):
        z = self.z("4831010300")                                     # 두모동: 장승포동·능포동
        self.assertIsNone(z["emd"])
        self.assertEqual(z["emd_candidates"], ["능포동", "장승포동"])
        a = riskzone.for_area({"available": True, "zones": [z]}, "48310", "능포동")
        self.assertEqual((len(a["in_emd"]), a["by_emd"], a["unassigned"]), (1, {}, 0))

    def test_placeholder_address_ignored(self):
        self.assertIsNone(self.z("4822000000", "[지점번호:라라00000000]")["address"])
        self.assertIsNone(self.z("4831000000", ".")["address"])
        self.assertEqual(riskzone.for_area({"zones": [self.z("4831000000", ".")]}, "48310")["unassigned"], 1)

    def test_old_cache_schema_refetched_same_day(self):
        tmp = tempfile.TemporaryDirectory(); orig = riskzone.CACHE
        try:
            riskzone.CACHE = Path(tmp.name) / "riskzones.json"
            riskzone.CACHE.write_text(json.dumps({"available": True, "updated": "2026-10-30", "zones": []}), encoding="utf-8")
            c = FakeClient()
            d = riskzone.load(date(2026, 10, 30), client=c)
            self.assertEqual((c.calls, d["schema"]), (1, riskzone.SCHEMA))
        finally:
            riskzone.CACHE = orig; tmp.cleanup()


if __name__ == "__main__":
    unittest.main()


class KeyHandling(unittest.TestCase):
    """빈 키를 넘기면 .env 키로 대체하지 않고 '키 없음' (10.28. 버그 수정)"""

    def test_empty_key_is_unavailable(self):
        import os
        os.environ["SAFETYDATA_KEY"] = "ENV-KEY-FOR-TEST"
        try:
            self.assertFalse(riskzone.RiskZoneClient(key="").available())
            self.assertEqual(riskzone.RiskZoneClient().key, "ENV-KEY-FOR-TEST")
            self.assertEqual(riskzone.RiskZoneClient(key="K").key, "K")
        finally:
            del os.environ["SAFETYDATA_KEY"]
