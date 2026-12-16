"""11.21. 공공데이터 4종 — 공공서비스(혜택) 새 지원 후보, 이재민 통계, 침수흔적도, 재해구호 상황보고."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402

from app.server import app  # noqa: E402
from engine import opendata as od  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 21, 10, tzinfo=KST)


class Base(unittest.TestCase):
    def setUp(self):
        self.orig = od.DATA
        od.DATA = Path(tempfile.mkdtemp())

    def tearDown(self):
        od.DATA = self.orig


class Gov24(Base):
    ROWS = [
        {"서비스ID": "A1", "서비스명": "주택 침수 재난지원금", "소관기관명": "행정안전부", "소관기관유형": "중앙행정기관", "지원대상": "자연재난 피해 주민"},
        {"서비스ID": "A2", "서비스명": "재해 피해 농가 영농자금 상환 유예", "소관기관명": "농림축산식품부", "소관기관유형": "중앙행정기관", "지원대상": "재해 피해 농가", "상세조회URL": "https://www.gov.kr/x"},
        {"서비스ID": "A3", "서비스명": "통영시 재난 피해 소상공인 이자 지원", "소관기관명": "경상남도 통영시", "소관기관유형": "지방자치단체", "지원대상": "호우 피해 소상공인"},
        {"서비스ID": "A4", "서비스명": "서울특별시 침수 피해 가구 지원", "소관기관명": "서울특별시", "소관기관유형": "지방자치단체", "지원대상": "침수 피해 가구"},
        {"서비스ID": "A5", "서비스명": "청년 월세 지원", "소관기관명": "국토교통부", "소관기관유형": "중앙행정기관", "지원대상": "청년"},
    ]

    def test_classify(self):
        items = od.gov24_classify(self.ROWS, ["주택 침수 재난지원금", "세입자 보조"], review={})
        ids = [i["id"] for i in items]
        self.assertNotIn("A4", ids)   # 다른 지역 지자체
        self.assertNotIn("A5", ids)   # 재난과 무관
        self.assertEqual({i["id"]: i["in_kb"] for i in items}, {"A1": True, "A2": False, "A3": False})
        self.assertEqual(ids[0], "A3")   # 새 후보 중 지역(통영) 먼저

    def test_cache_and_no_key(self):
        d = od.gov24_candidates([], NOW, key="", fetch=lambda k: self.ROWS)
        self.assertFalse(d["available"]); self.assertIn("활용신청", d["message"])
        d = od.gov24_candidates([], NOW, key="K", fetch=lambda k: self.ROWS)
        self.assertEqual(d["new"], 3)
        self.assertNotIn("rows", d)
        d2 = od.gov24_candidates([], NOW + timedelta(days=1), key="K", fetch=lambda k: [])   # 1주 캐시
        self.assertEqual(d2["new"], 3)

    def test_review_and_region(self):
        """사람 검토 기록이 판정을 정하고, 경남 다른 시·군은 빼고 경상남도(도)는 넣음(11.21. 실데이터 30건 검토)"""
        rows = self.ROWS + [{"서비스ID": "B1", "서비스명": "가축재해 예방장비 지원", "소관기관명": "경상남도 의령군", "소관기관유형": "지방자치단체", "지원대상": "재해 예방"},
                            {"서비스ID": "B2", "서비스명": "가축 재해보험 지원", "소관기관명": "경상남도", "소관기관유형": "지방자치단체", "지원대상": "재해보험 가입 농가"}]
        items = od.gov24_classify(rows, [], review={"A2": {"verdict": "in_kb", "kb": "A01"}, "B2": {"verdict": "prevent"}})
        by = {i["id"]: i for i in items}
        self.assertNotIn("B1", by)
        self.assertEqual((by["A2"]["verdict_label"], by["A2"]["kb"]), ("이미 있음", "A01"))
        self.assertEqual(by["B2"]["verdict_label"], "평시 대비(보험·예방)")
        self.assertEqual(by["A3"]["verdict_label"], "검토 전")
        self.assertEqual(items[0]["id"], "A3")   # 검토 전이 맨 위

    def test_review_file_matches_kb(self):
        """검토 기록의 kb 항목이 실제 지식베이스에 있음"""
        import json as _j
        from match import load_kb
        ids = set(load_kb()[0])
        rv = {k: v for k, v in _j.loads(od.REVIEW.read_text(encoding="utf-8")).items() if not k.startswith("_")}
        for k, v in rv.items():
            self.assertIn(v["verdict"], ("in_kb", "candidate", "prevent", "unrelated"), k)
            for kb in (v.get("kb") or "").split(","):
                if kb:
                    self.assertIn(kb, ids, k)


class Victims(Base):
    ROWS = [{"bas_yy": 2023, "disst_nm": "호우", "tot_houshol": "1,200", "tot_prsnum": "2,500", "lgyeongnam_houshol": "300", "lgyeongnam_prsnum": "600"},
            {"bas_yy": 2023, "disst_nm": "태풍", "tot_houshol": "100", "tot_prsnum": "200", "lgyeongnam_houshol": "0", "lgyeongnam_prsnum": "0"},
            {"bas_yy": 2023, "disst_nm": "계", "tot_houshol": "1300", "tot_prsnum": "2700"},
            {"bas_yy": 2024, "disst_nm": "호우", "tot_houshol": "700", "tot_prsnum": "1300", "lgyeongnam_houshol": "100", "lgyeongnam_prsnum": "150"}]

    def test_summary(self):
        s = od.victims_summarize(self.ROWS)
        self.assertEqual([(y["year"], y["households"], y["events"]) for y in s["years"]], [(2023, 1300, 2), (2024, 700, 1)])
        self.assertEqual(s["avg"]["households"], 1000)
        self.assertEqual(s["avg"]["gn_households"], 200)
        self.assertEqual(s["span"], "2023~2024")

    def test_hidden_total_row_and_median(self):
        """이름 없는 합계 행(값 = 나머지 합)은 빼고, 중앙값을 같이(11.21. 대조 — 2022년이 평균을 크게 끌어올림)"""
        rows = [{"bas_yy": 2022, "disst_nm": "호우", "disst_occu": "8.8~8.17", "tot_houshol": "100", "tot_prsnum": "200"},
                {"bas_yy": 2022, "disst_nm": "태풍", "disst_occu": "9.5~9.6", "tot_houshol": "50", "tot_prsnum": "90"},
                {"bas_yy": 2022, "disst_nm": "기간 합", "disst_occu": "1.1~12.31", "tot_houshol": "150", "tot_prsnum": "290"},
                {"bas_yy": 2023, "disst_nm": "소 계", "tot_houshol": "999", "tot_prsnum": "999"},
                {"bas_yy": 2023, "disst_nm": "호우", "tot_houshol": "30", "tot_prsnum": "60"},
                {"bas_yy": 2024, "disst_nm": "호우", "tot_houshol": "10", "tot_prsnum": "20"}]
        s = od.victims_summarize(rows)
        self.assertEqual({y["year"]: y["households"] for y in s["years"]}, {2022: 150, 2023: 30, 2024: 10})
        self.assertEqual(s["dropped_total_rows"], 2)
        self.assertEqual(s["median_households"], 30)

    def test_years_requested(self):
        got = {}
        od.victims_stats(NOW, key="K", fetch=lambda k, ys: got.setdefault("y", ys) and [])
        self.assertEqual(got["y"][0], 2015); self.assertEqual(got["y"][-1], 2025)


class Flood(Base):
    def test_sgg_codes(self):
        self.assertEqual(od._sgg({"STDG_SGG_CD": "48310"}), "48310")
        self.assertEqual(od._sgg({"STDG_CTPV_CD": "48", "STDG_SGG_CD": "220"}), "48220")
        self.assertEqual(od._sgg({"STDG_CD": "4822025021"}), "48220")

    def test_summary(self):
        rows = [{"STDG_SGG_CD": "48310", "FLDN_YR": "2020", "FLDN_DST_NM": "태풍 마이삭", "FLDN_DOWA": "0.8", "FLDN_AREA": "1200.5"},
                {"STDG_SGG_CD": "48310", "FLDN_YR": "2020", "FLDN_DST_NM": "태풍 마이삭", "FLDN_DOWA": "1.5", "FLDN_AREA": "300"},
                {"STDG_SGG_CD": "48310", "FLDN_YR": "2023", "FLDN_DST_NM": "호우", "FLDN_DOWA": "0.3", "FLDN_AREA": "50"},
                {"STDG_SGG_CD": "48170", "FLDN_YR": "2023", "FLDN_DST_NM": "호우"}]
        s = od.flood_summarize(rows)
        self.assertEqual(list(s), ["48310"])
        g = s["48310"]
        self.assertEqual((g["records"], g["max_depth_m"], g["area_m2"]), (3, 1.5, 1550))
        self.assertEqual([(e["year"], e["records"]) for e in g["events"]], [("2023", 1), ("2020", 2)])

    def test_paging_keeps_target_and_drops_geom(self):
        def fake(url, timeout=40):
            n = int(url.split("pageNo=")[1].split("&")[0])
            rows = [{"SN": f"{n}-{i}", "STDG_SGG_CD": "48310" if i == 0 else "11110", "GEOM": "POLYGON(...)"} for i in range(3)]
            return {"header": {}, "body": rows, "totalCount": 2500}
        with mock.patch.object(od, "_get_json", fake):
            rows = od._flood_fetch.__wrapped__("K") if hasattr(od._flood_fetch, "__wrapped__") else od._flood_fetch("K")
        self.assertEqual(len(rows), 3)   # 1000개씩 3쪽, 쪽마다 거제 1건
        self.assertNotIn("GEOM", rows[0])


class Relief(Base):
    def test_summary(self):
        rows = [{"SITU_RPT_MNG_NO": "1", "STDG_CD": "4822025021", "DAM_DT": "2026-08-16 05:00", "DAM_CS_CN": "호우로 하천 범람", "DCSD_CNT": "0", "INJPSN_CNT": "1", "EVPE_DSSTR_ETC": "광도면 12세대 대피"},
                {"SITU_RPT_MNG_NO": "2", "STDG_CD": "4822025021", "DAM_DT": "2026-08-17 09:00", "DAM_CS_CN": "임시저장", "TMPR_STRG_YN": "Y"},
                {"SITU_RPT_MNG_NO": "3", "STDG_CD": "1111010100", "DAM_DT": "2026-08-17"}]
        s = od.relief_summarize(rows)
        self.assertEqual(list(s), ["48220"])
        self.assertEqual(s["48220"][0]["injured"], 1)
        self.assertEqual(len(s["48220"]), 1)


class Api(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app)

    def test_endpoints_without_keys(self):
        with mock.patch.object(od, "env", lambda k, d=None: None), mock.patch.object(od, "DATA", Path(tempfile.mkdtemp())):
            self.assertFalse(self.c.get("/api/stats/victims").json()["available"])
            f = self.c.get("/api/area/flood-traces", params={"sigungu": "48310"}).json()
            self.assertFalse(f["available"]); self.assertIn("연결 예정", f["message"]); self.assertNotIn("_KEY", f["message"])
            r = self.c.get("/api/area/relief-reports", params={"sigungu": "48220"}).json()
            self.assertEqual(r["reports"], [])

    def test_public_readonly(self):
        with mock.patch.object(od, "env", lambda k, d=None: None), mock.patch.object(od, "DATA", Path(tempfile.mkdtemp())):
            self.assertEqual(self.c.get("/api/opendata/gov24-candidates").status_code, 200)
            self.assertNotIn("rows", self.c.get("/api/stats/victims").json())

    def test_data_status_lists_four(self):
        names = [s["name"] for s in self.c.get("/api/data-status").json()["sources"]]
        for n in ("공공서비스(혜택) API", "이재민 발생 통계 API", "침수흔적도 API", "재해구호 상황보고 API"):
            self.assertIn(n, names)

    def test_pages_wired(self):
        g = (ROOT / "web" / "gov.html").read_text(encoding="utf-8")
        a = (ROOT / "web" / "admin.html").read_text(encoding="utf-8")
        d = (ROOT / "web" / "data.html").read_text(encoding="utf-8")
        self.assertIn("/api/area/flood-traces", g); self.assertIn("/api/area/relief-reports", g)
        self.assertIn("/api/admin/gov24-candidates", a)
        self.assertIn("/api/stats/victims", d)


if __name__ == "__main__":
    unittest.main()
