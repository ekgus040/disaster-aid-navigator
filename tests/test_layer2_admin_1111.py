"""운영자 화면 재난 설정(Layer 2 편집) — 선포 추가·기한 연장·새 재난, 미리보기·승인·되돌리기 (11.11.)"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from fastapi.testclient import TestClient  # noqa: E402

TY = "EV-2020-09-TYPHOON"
SRC = {"title": "시험용 근거", "official": False}


class Layer2Admin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False).name
        os.unlink(self.tmp)
        self.env = {k: os.environ.get(k) for k in ("LAYER2_EDITS", "ALLOW_OPEN_ADMIN", "ADMIN_TOKEN")}
        os.environ.update(LAYER2_EDITS=self.tmp, ALLOW_OPEN_ADMIN="1")
        os.environ.pop("ADMIN_TOKEN", None)
        from app.server import app
        self.c = TestClient(app)

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if os.path.exists(self.tmp):
            os.unlink(self.tmp)

    def post(self, path, **body):
        return self.c.post(path, json=body)

    def analyze(self, ev, sgg, emd, as_of):
        r = self.post("/api/analyze", event_id=ev, sigungu_code=sgg, emd=emd, target="주택", damage_type="침수",
                      as_of=as_of, extra={"is_resident": True, "is_owner": True})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_declaration_preview_apply_undo(self):
        dec = {"date": "2020-09-30", "type": "3차 선포(시험)", "scope": [{"sigungu_code": "47750", "emd": ["진보면"]}], "source": SRC}
        pv = self.post("/api/admin/layer2/preview", kind="declaration", event_id=TY, data=dec).json()
        self.assertEqual(pv["newly_in_zone"], ["청송군 진보면"])
        self.assertGreater(pv["sample"]["after"], pv["sample"]["before"])
        self.assertFalse(os.path.exists(self.tmp))                     # 미리보기는 저장 안 함
        self.assertEqual(self.post("/api/admin/layer2/apply", kind="declaration", event_id=TY, data=dec).status_code, 422)  # 승인자 없음
        r = self.post("/api/admin/layer2/apply", kind="declaration", event_id=TY, data=dec, approver="시험")
        self.assertEqual(r.status_code, 200)
        tl = self.analyze(TY, "47750", "진보면", "2020-10-01")["timeline"]
        self.assertTrue(tl[-1]["in_zone"] and tl[-1]["date"] == "2020-09-30")
        self.assertEqual(self.post("/api/admin/layer2/undo", seq=r.json()["seq"], approver="시험").status_code, 200)
        self.assertFalse(self.analyze(TY, "47750", "진보면", "2020-10-01")["timeline"][-1]["in_zone"])

    def test_validation_messages(self):
        bad = [{"date": "2020-09-30", "scope": [{"sigungu_code": "47750", "emd": ["없는면"]}], "source": SRC},
               {"date": "2020-09-30", "scope": [], "source": SRC},
               {"date": "2020-08-01", "scope": [{"sigungu_code": "47940", "emd": "*"}], "source": SRC},
               {"date": "2020-09-30", "scope": [{"sigungu_code": "47940", "emd": "*"}], "source": {"title": ""}}]
        for d in bad:
            r = self.post("/api/admin/layer2/preview", kind="declaration", event_id=TY, data=d)
            self.assertEqual(r.status_code, 422, d)

    def test_deadline_extension_supersedes_default(self):
        d = {"program_id": "D01", "date": "2020-09-25", "sigungu_code": ["47940"], "supersedes": "DL-REPORT-DEFAULT",
             "source": {"title": "울릉군 신고 기간 연장 공고(시험)", "official": True}}
        self.assertEqual(self.post("/api/admin/layer2/apply", kind="deadline", event_id=TY, data=d, approver="시험").status_code, 200)
        from datetime import date

        from match import Profile, match
        r = {x.program_id: x for x in match(Profile("47940", "울릉읍", "주택", "침수", {"is_resident": True}), TY, date(2020, 9, 16))}
        self.assertEqual(r["D01"].deadline, "2020-09-25")
        self.assertTrue(r["D01"].deadline_verified)
        r2 = {x.program_id: x for x in match(Profile("47770", "영덕읍", "주택", "침수", {"is_resident": True}), TY, date(2020, 9, 16))}
        self.assertEqual(r2["D01"].deadline, "2020-09-17")   # 다른 군은 기본 기한 그대로

    def test_new_event_then_declaration_shows_on_public_screen(self):
        ev = {"name": "2022년 9월 태풍 힌남노 (포항·경주)", "hazard": "태풍", "start": "2022-09-05", "end": "2022-09-06",
              "areas": [{"sigungu_code": "47110", "sigungu": "포항시", "emd": []}, {"sigungu_code": "47130", "sigungu": "경주시", "emd": []}]}
        r = self.post("/api/admin/layer2/apply", kind="event", data=ev, approver="시험")
        eid = r.json()["event_id"]
        meta = self.c.get("/api/meta").json()
        self.assertIn(eid, [e["id"] for e in meta["events"]])
        before = self.analyze(eid, "47110", "", "2022-09-06")   # 선포 전에도 재난지원금은 판정
        self.assertEqual(before["timeline"], [])
        dec = {"date": "2022-09-07", "type": "특별재난지역 우선 선포",
               "scope": [{"sigungu_code": "47110", "emd": "*"}, {"sigungu_code": "47130", "emd": "*"}],
               "source": {"title": "정책브리핑 힌남노 우선 선포", "url": "https://www.korea.kr/news/policyNewsView.do?newsId=148905736", "official": True}}
        pv = self.post("/api/admin/layer2/preview", kind="declaration", event_id=eid, data=dec).json()
        self.assertEqual(pv["newly_in_zone"], ["포항시 전역", "경주시 전역"])
        self.post("/api/admin/layer2/apply", kind="declaration", event_id=eid, data=dec, approver="시험")
        after = self.analyze(eid, "47110", "", "2022-09-08")
        self.assertTrue(after["timeline"][-1]["in_zone"])
        self.assertNotIn("T01", [x["id"] for x in after["plan"]["cash"]])
        # 선포가 남아 있으면 재난을 먼저 되돌릴 수 없음
        self.assertEqual(self.post("/api/admin/layer2/undo", seq=r.json()["seq"], approver="시험").status_code, 422)


if __name__ == "__main__":
    unittest.main()
