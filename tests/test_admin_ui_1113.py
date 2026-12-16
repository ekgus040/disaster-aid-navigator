"""11.13. 운영자 화면 점검 — 중복 id, 반영 안내, 첫 선포 문구, 미리보기 뒤 수정, 같은 이름 재난."""
import os
import re
import tempfile
import unittest
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "web" / "admin.html").read_text(encoding="utf-8")


class AdminHtml(unittest.TestCase):
    def test_no_duplicate_static_ids(self):
        body = HTML[:HTML.find("<script")]   # 화면 틀(스크립트 템플릿은 한 번에 한 갈래만 그려짐)
        ids = re.findall(r'\bid="([^"$]+)"', body)
        dup = sorted({i for i in ids if ids.count(i) > 1})
        self.assertEqual(dup, [])

    def test_weather_writes_own_box(self):
        seg = HTML[HTML.find("$('#wx').onclick"):HTML.find("// ── 재난 설정")]
        self.assertNotIn("$('#wres')", seg)
        self.assertIn("$('#wxres')", seg)

    def test_success_after_reload(self):
        i, j = HTML.find("await l2load(r.event_id);"), HTML.find("반영했어요 (#")
        self.assertTrue(0 < i < j)

    def test_first_declaration_type(self):
        self.assertIn("ev.declarations.length ? '특별재난지역 추가 선포' : '특별재난지역 선포'", HTML)

    def test_preview_relock_and_local_date(self):
        self.assertIn("$('#l2form').addEventListener('input'", HTML)
        self.assertNotIn("new Date().toISOString().slice(0, 10)", HTML)


class DuplicateEvent(unittest.TestCase):
    def test_same_name_rejected(self):
        d = tempfile.mkdtemp()
        old = os.environ.get("LAYER2_EDITS")
        os.environ["LAYER2_EDITS"] = d + "/e.json"
        try:
            from app import layer2
            data = {"name": "점검용 태풍", "hazard": "태풍", "start": "2026-10-01", "end": "2026-10-04",
                    "areas": [{"sigungu_code": "47110", "sigungu": "포항시", "emd": []}]}
            r = layer2.apply("event", "", data, "t")
            with self.assertRaises(ValueError):
                layer2.apply("event", "", data, "t")
            with self.assertRaises(ValueError):
                layer2.apply("event", "", {**data, "name": "2026년 8월 경남 집중호우 (거제·통영)"}, "t")
            layer2.undo(r["seq"], "t")
            layer2.apply("event", "", data, "t")   # 되돌린 뒤엔 다시 만들 수 있음
        finally:
            if old is None:
                os.environ.pop("LAYER2_EDITS", None)
            else:
                os.environ["LAYER2_EDITS"] = old


if __name__ == "__main__":
    unittest.main()
