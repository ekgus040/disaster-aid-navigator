"""11.25. 실사용 테스트 외부 F·G 의견
- F: '운영 중인 재난'이 무슨 뜻인지 모호, 다른 재난은 안 되는 줄 알 수 있음 → '지금 안내 중인 재난' + 카드 아래 '다른 재난도 볼 수 있어요'
- F: 입증 가이드 신고서 칸 앞 번호(1·1·1·2·4·1)가 무슨 뜻인지 모름 → 서식 칸 번호별로 묶고 '신고서 1번 칸 · 피해자 정보'
- F: AI 안내에 '48860'(산청군 코드)이 그대로 보이고, 읍·면·동 칸이 열리지 않음(시·군 전체 지역이라 목록 없음)
- G: '어떤 지원인지 하나씩 보기'가 눈에 잘 안 띔 — 이 앱의 메인 → 파란 주요 버튼, 건수 숫자도 누르면 목록
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ai import intake  # noqa: E402
from app.server import load_kb  # noqa: E402
from app.usertest import EVENTS  # noqa: E402

HTML = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(encoding="utf-8")
EV = load_kb()[1]


class DisasterCard(unittest.TestCase):
    def test_resident_wording(self):
        self.assertNotIn(": '운영 중인 재난'", HTML)
        self.assertNotIn(">운영 중인 재난<", HTML)
        self.assertIn('id="ibSub">지금 안내 중인 재난</div>', HTML)

    def test_other_disasters_under_card(self):
        card = HTML[HTML.index('<div class="evc">'):HTML.index('<div class="tiles">')]
        self.assertIn('id="ibMore"', card)
        self.assertIn('id="ibEvs"', card)
        self.assertNotIn("ez-hide", card[card.index('id="ibMore"') - 40:])   # 쉬운 화면에서도 보임
        self.assertIn("#ldEvs [data-ev], #ibEvs [data-ev]", HTML)
        self.assertIn("ev_more", EVENTS)


class FormFieldNumbers(unittest.TestCase):
    def test_grouped_by_form_section(self):
        self.assertIn("function formFieldsHtml(fs, item)", HTML)
        self.assertIn("번호는 「자연재난 피해신고서」 서식의 칸 번호예요", HTML)
        self.assertIn("신고서 ${n}번 칸 · ", HTML)
        self.assertEqual(HTML.count("formFieldsHtml(g.form_fields"), 3)   # 간단 화면·쉬운 요약·자세한 화면 모두
        self.assertNotIn("<b>${esc(f.field)}</b>", HTML)

    def test_fields_start_with_known_section(self):
        import json
        g = json.loads((Path(__file__).resolve().parent.parent / "kb" / "proof_guide.json").read_text(encoding="utf-8"))
        fs = g["form_fields_always"] + list(g["form_fields_by_program"].values())
        for f in fs:
            self.assertRegex(f["field"], r"^[1-4]\. ")


class RegionName(unittest.TestCase):
    def test_summary_shows_sigungu_name_not_code(self):
        r = intake.parse("산청군 사는데 집이 다 탔어요", EV["EV-2025-03-YN-FIRE"]["areas"])
        self.assertEqual(r["slots"]["sigungu_code"]["value"], "48860")
        line = [x for x in r["summary"] if x.startswith("시·군:")][0]
        self.assertIn("산청군", line)
        self.assertNotIn("48860", line)

    def test_geoje_tongyeong_unchanged(self):
        r = intake.parse("통영 광도면 집이 물에 잠겼어요", EV["EV-2026-08-GN-RAIN"]["areas"])
        self.assertTrue(any(x.startswith("시·군: 통영시") for x in r["summary"]))

    def test_front_maps_code_to_name(self):
        self.assertIn("k === '시·군' && /^\\d{5}$/.test(t) ? ((META.areas[t] || {}).sigungu || t)", HTML)

    def test_whole_sigungu_no_empty_emd(self):
        self.assertIn('id="emdNone"', HTML)
        self.assertIn("$('#emd').classList.toggle('hidden', none);", HTML)
        self.assertIn("시·군 전체 단위로 안내해요. 읍·면·동은 고르지 않아도 돼요.", HTML)
        # 목록 없는 곳은 모두 시·군 전역 선포 — 안내 문구가 사실과 맞는지
        for ev in EV.values():
            whole = {s["sigungu_code"] for d in ev["declarations"] for s in d.get("scope", []) if s["emd"] == "*"}
            for code, a in ev["areas"].items():
                if not a.get("emd"):
                    self.assertIn(code, whole, f"{ev['id']} {a['sigungu']}")


class SeeListButton(unittest.TestCase):
    def test_primary_button_next_to_count(self):
        self.assertIn('<button class="btn seebtn" id="seeList">어떤 지원인지 하나씩 보기 ›</button>', HTML)
        self.assertNotIn('class="btn ghost" id="seeList"', HTML)
        i = HTML.index('id="nOkRow"')
        self.assertLess(HTML.index('id="seeList"', i) - i, 200)
        self.assertIn("closest('#seeList, #nOkRow')", HTML)


if __name__ == "__main__":
    unittest.main()
