"""2차 교류회 추가 피드백(11.18.) — 개인정보 최소화·되묻기·사진으로 입력·데이터 수집 현황·hwpx"""
import base64
import io
import json
import os
import sys
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from ai import hwpx, photo_intake  # noqa: E402
from app import server  # noqa: E402
from engine import collectlog  # noqa: E402
from match import load_kb  # noqa: E402

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
HP = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"'


def jpg(color=(120, 120, 200)):
    b = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(b, "JPEG")
    return b.getvalue()


def make_hwpx(section: str) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", f'<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" {HP}>{section}</hs:sec>')
    return b.getvalue()


def p(text):
    return f"<hp:p><hp:run><hp:t>{text}</hp:t></hp:run></hp:p>"


def tc(text, r, c, rs=1, cs=1, inner=""):
    return (f'<hp:tc><hp:subList>{p(text) if text else ""}{inner}</hp:subList><hp:cellAddr colAddr="{c}" rowAddr="{r}"/>'
            f'<hp:cellSpan colSpan="{cs}" rowSpan="{rs}"/></hp:tc>')


class FakeVision:
    def __init__(self, replies):
        self.replies = list(replies)

    def available(self):
        return True

    def chat(self, system, user, **kw):
        assert kw.get("image_b64")
        return self.replies.pop(0)


class PrivacyTest(unittest.TestCase):
    def test_personal_off_by_default(self):
        c = TestClient(server.app)
        body = {"event_id": "EV-2026-08-GN-RAIN", "sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수",
                "extra": {}, "as_of": "2026-09-05"}
        with mock.patch.dict(os.environ, {"COLLECT_PERSONAL": ""}):
            self.assertEqual(c.post("/api/subscribe", json={**body, "phone": "010-1234-5678", "consent": True}).status_code, 410)
            self.assertEqual(c.post("/api/report", json={**body, "addr": "통영시 광도면 죽림5로 1", "phone": "010-1234-5678",
                                                         "consent": True}).status_code, 410)
            self.assertFalse(c.get("/api/meta").json()["personal"])

    def test_screen_no_phone(self):
        self.assertNotIn('id="phone"', HTML)
        self.assertNotIn('id="rpPhone"', HTML)
        self.assertNotIn("fetch('/api/subscribe'", HTML)
        self.assertNotIn("fetch('/api/report'", HTML)
        self.assertIn("이름·전화번호·주소는 받지 않아요", HTML)
        self.assertIn("피해 기록지 만들기", HTML)


class AskMoreTest(unittest.TestCase):
    def test_follow_up_questions(self):
        for q in ("어느 읍·면·동인가요?", "어디가 피해를 입었나요?", "어떤 피해인가요?", "집은 어떤 경우인가요?", "함께 사는 가족은 몇 명인가요?"):
            self.assertIn(q, HTML)
        self.assertIn("Object.keys(d.slots).forEach(k => { if (v(k) != null && v(k) !== '') FILLED.add(k); });", HTML)


class PhotoIntakeTest(unittest.TestCase):
    def setUp(self):
        self.programs = load_kb()[0]

    def test_merge_two_photos(self):
        llm = FakeVision([
            json.dumps({"place": "주택", "rooms": ["거실"], "water_mark": "무릎", "structure": [], "items": ["냉장고", "장판"], "evidence": "벽에 물 자국"}),
            json.dumps({"place": "주택", "rooms": ["방"], "water_mark": "허리", "structure": [], "items": ["세탁기", "냉장고"], "evidence": "x"}),
        ])
        out = photo_intake.intake([jpg(), jpg((10, 10, 10))], self.programs, llm=llm)
        self.assertEqual(out["suggest"], {"target": "주택", "damage_type": "침수"})
        self.assertEqual(out["water_mark"], "허리")                       # 가장 높은 물 자국
        self.assertEqual(out["items"], ["냉장고", "장판", "세탁기"])       # 합집합, 중복 없음
        self.assertEqual([l["program_id"] for l in out["links"]], ["G15"])  # 가전 → 가전제품 수리 지원
        self.assertEqual(len(out["photos"]), 2)

    def test_blocks_judgement(self):
        out = photo_intake.intake([jpg()], self.programs, llm=FakeVision([
            json.dumps({"place": "주택", "water_mark": "등급 3", "items": ["반파된 벽", "소파", "보상 300만원 냉장고"], "structure": ["전파"]})]))
        self.assertEqual(out["items"], ["소파"])                       # 가구 '소파'는 남기고 판정·금액 섞인 것만 뺌
        self.assertEqual(out["water_mark"], "없음")                     # 정해진 값이 아니면 없음
        self.assertEqual(out["structure"], [])
        self.assertEqual(out["photos"][0]["error"], "판정·금액 표현 2개 뺌")

    def test_structure_suggests_damage_not_grade(self):
        out = photo_intake.intake([jpg()], self.programs, llm=FakeVision([
            json.dumps({"place": "주택", "water_mark": "없음", "structure": ["벽 균열", "지붕 파손"], "items": []})]))
        self.assertEqual(out["suggest"]["damage_type"], "파손")
        self.assertIn("공무원 현장 조사", out["why"][-1])

    def test_api(self):
        c = TestClient(server.app)
        img = "data:image/jpeg;base64," + base64.b64encode(jpg()).decode()
        with mock.patch.object(server, "_llm_or_none", return_value=None):
            d = c.post("/api/photo/intake", json={"images": [img]}).json()
        self.assertEqual(d["suggest"], {})
        self.assertEqual(len(d["photos"][0]["sha256"]), 64)
        self.assertEqual(c.post("/api/photo/intake", json={"images": [img] * 6}).status_code, 422)   # 5장까지


class DataStatusTest(unittest.TestCase):
    def test_collect_log_and_api(self):
        with mock.patch.dict(os.environ, {"COLLECT_LOG": str(ROOT / "data" / "_test_collect.json")}):
            Path(os.environ["COLLECT_LOG"]).unlink(missing_ok=True)

            @collectlog.track("도로명주소 API", len)
            def ok():
                return [1, 2, 3]

            @collectlog.track("도로명주소 API")
            def bad():
                raise RuntimeError("x")

            ok()
            with self.assertRaises(RuntimeError):
                bad()
            d = TestClient(server.app).get("/api/data-status").json()
            s = next(x for x in d["sources"] if x["name"] == "도로명주소 검색 API")["stat"]
            self.assertEqual((s["calls"], s["ok"], s["fail"], s["last_n"], s["rate"]), (2, 1, 1, 3, 0.5))
            self.assertGreaterEqual(d["kb"]["verified"], 50)
            self.assertTrue(any(x["how"].startswith("사람") for x in d["sources"]))   # 수동 부분도 숨기지 않음
            Path(os.environ["COLLECT_LOG"]).unlink(missing_ok=True)

    def test_page(self):
        self.assertEqual(TestClient(server.app).get("/data").status_code, 200)
        self.assertIn('href="/data"', HTML)


class HwpxTest(unittest.TestCase):
    def test_table_merge_nested_checkbox(self):
        inner = ('<hp:tbl><hp:tr>' + tc("세목", 0, 0) + tc("기한", 0, 1) + '</hp:tr><hp:tr>' + tc("종합소득세", 1, 0) + tc("11.2.", 1, 1)
                 + '</hp:tr></hp:tbl>')
        table = ('<hp:p><hp:run><hp:tbl>'
                 '<hp:tr>' + tc("구분", 0, 0) + tc("내용", 0, 1) + tc("비고", 0, 2) + '</hp:tr>'
                 '<hp:tr>' + tc("대상 지역", 1, 0, rs=2) + tc("경상남도 통영시 , 거제시", 1, 1, cs=2) + '</hp:tr>'
                 '<hp:tr>' + tc("☑ 주택 □ 상가", 2, 1) + tc("", 2, 2, inner=inner) + '</hp:tr>'
                 '</hp:tbl></hp:run></hp:p>')
        lines = hwpx.to_lines(make_hwpx(p("호우피해지역 세정지원 안내") + table + p("※이미 납부한 경우 해당 없음")))
        self.assertEqual(lines[0], "호우피해지역 세정지원 안내")
        self.assertEqual(lines[1], "[표] 구분 | 내용 | 비고")
        self.assertIn("구분: 대상 지역 | 내용: 경상남도 통영시 , 거제시 | 비고: 경상남도 통영시 , 거제시", lines)   # 가로 병합 → 칸마다 값
        row3 = next(x for x in lines if "[선택] 주택" in x)
        self.assertIn("구분: 대상 지역", row3)            # 세로 병합 → 다음 줄에도 값
        self.assertIn("[ ] 상가", row3)                   # 체크박스 기호
        self.assertIn("세목: 기한 / 종합소득세: 11.2.", row3)   # 표 안의 표 → 한 줄
        self.assertEqual(lines[-1], "※이미 납부한 경우 해당 없음")

    def test_old_hwp_rejected(self):
        with self.assertRaises(ValueError):
            hwpx.to_lines(b"\xd0\xcf\x11\xe0 old hwp")
        c = TestClient(server.app)
        with mock.patch.dict(os.environ, {"ADMIN_TOKEN": "t"}):
            r = c.post("/api/admin/notice", json={"image_base64": "AAAA", "filename": "a.hwp"}, headers={"x-admin-token": "t"})
        self.assertEqual(r.status_code, 415)

    def test_notice_pipeline_from_hwpx(self):
        doc = make_hwpx("".join(p(x) for x in ["부산지방국세청", "대상 지역", "경상남도 통영시 , 거제시", "대상 세목", "'25년 귀속 종합소득세 확정신고",
                                              "당초 납부기한", "2026년 08월 31일(월)", "변경 납부기한", "2026년 11월 02일(월)"]))
        c = TestClient(server.app)
        with mock.patch.dict(os.environ, {"ADMIN_TOKEN": "t"}), mock.patch.object(server, "ClovaStudio") as cs:
            cs.return_value.available.return_value = False
            d = c.post("/api/admin/notice", json={"image_base64": base64.b64encode(doc).decode(), "filename": "공고.hwpx"},
                       headers={"x-admin-token": "t"}).json()
        self.assertTrue(d["source"].startswith("hwpx 구조 읽기"))
        self.assertEqual(d["candidate"]["fields"]["new"], "2026-11-02")


if __name__ == "__main__":
    unittest.main()
