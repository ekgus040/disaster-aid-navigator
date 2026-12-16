"""11.18. 실사용 테스트 전 점검 — 말로 입력 규칙 보완, 개수·뒤로가기 정리"""
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from match import load_kb  # noqa: E402

from ai import intake  # noqa: E402

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
AREAS = load_kb()[1]["EV-2026-08-GN-RAIN"]["areas"]


def slots(t):
    r = intake.parse(t, AREAS)
    return {k: v["value"] for k, v in r["slots"].items()}, r["emd_choices"]


class IntakeQA(unittest.TestCase):
    def test_dong_without_suffix(self):
        s, _ = slots("우리 집이 반쯤 무너졌어요 거제 장승포 자가에 살아요 네 식구")
        self.assertEqual(s["emd"], "장승포동")
        s, _ = slots("통영 무전 사는데 침수")
        self.assertEqual(s["emd"], "무전동")
        s, _ = slots("고현 사는데 침수")                                  # 두 글자는 '사는' 같은 말이 뒤따를 때만
        self.assertEqual(s["emd"], "고현동")

    def test_two_letter_word_not_a_dong(self):
        s, _ = slots("남부 지방에 비가 와서 집이 침수")                    # 남부면 아님
        self.assertNotIn("emd", s)
        s, _ = slots("거제에 사는데 집이 잠겼어요")                         # 거제 = 거제시(거제면 아님)
        self.assertNotIn("emd", s)
        s, _ = slots("아주 많이 잠겼어요 거제")                             # 아주동 아님
        self.assertNotIn("emd", s)

    def test_split_dong_without_suffix(self):
        s, ch = slots("거제시 옥포 물난리")
        self.assertEqual(ch["choices"], ["옥포1동", "옥포2동"])
        s, ch = slots("옥포에 살아요 침수")
        self.assertEqual(ch["choices"], ["옥포1동", "옥포2동"])

    def test_owner_living_elsewhere(self):
        for t in ["옥포2동 사는데 집주인이고 다른데 살아요 침수", "집주인인데 지금은 안 살아요", "제 집인데 따로 살아요 침수"]:
            s, _ = slots(t)
            self.assertEqual(s["tenure"], "own_away", t)

    def test_tenure_implies_house(self):
        s, _ = slots("옥포1동 자가 반파 2인 가구")
        self.assertEqual((s["target"], s["tenure"]), ("주택", "own_live"))
        s, _ = slots("월세 사는데 물 들어왔어요")
        self.assertEqual((s["target"], s["tenure"]), ("주택", "tenant"))
        s, _ = slots("식당 하는데 가게가 침수")
        self.assertEqual(s["target"], "사업장")


class ScreenQA(unittest.TestCase):
    def test_counts_exclude_report_itself(self):
        self.assertIn("$('#nNeed').textContent = by('추가 확인 필요').filter(r => r.program_id !== 'D01').length;", HTML)

    def test_back_after_reload_goes_to_form(self):
        self.assertIn("history.replaceState({f: 1}, '', location.pathname + location.search); history.pushState({r: 1}, '', h);", HTML)
        # 새로고침·공유 링크로 연 결과(RSTEP=0)는 위치 단계부터 — 11.25. 입력 화면에서 연 결과는 바로 전 단계로(test_external_i_1125)
        self.assertIn("setStep(GOTO || RSTEP || (FSTEP === 1 && !LAST ? 1 : 2)", HTML)



class _LLM:
    """실서버 CLOVA처럼 '집주인'만 보고 실거주로 답하는 가짜 AI"""
    def available(self):
        return True

    def chat(self, system, user, **kw):
        import json
        return json.dumps({"target": {"value": "주택", "evidence": "집주인"},
                           "tenure": {"value": "own_live", "evidence": "집주인"}}, ensure_ascii=False)


class IntakeWithAI(unittest.TestCase):
    def test_rule_wins_for_away_owner(self):
        r = intake.parse("옥포2동 사는데 집주인이고 다른데 살아요 침수", AREAS, llm=_LLM())
        self.assertEqual(r["slots"]["tenure"]["value"], "own_away")

    def test_rent_dialect(self):
        s, _ = slots("광도면 사는디 집에 물이 들어왔어 세 살고 우리 식구 셋이여")
        self.assertEqual(s["tenure"], "tenant")
        s, _ = slots("아이가 세 살인데 집이 잠겼어요")                     # 나이는 세입자 아님
        self.assertNotIn("tenure", s)


class ResilienceQA(unittest.TestCase):
    """서버 오류·끊김·잘못된 숫자에도 화면이 멈추지 않고 한국어로 안내(11.18. 2차 점검)"""

    def test_safe_fetch_everywhere(self):
        self.assertIn("async function jfetch(url, opt)", HTML)
        for api in ["/api/analyze", "/api/intake", "/api/address", "/api/explain", "/api/ask", "/api/stt", "/api/photo/intake", "/api/photo/check"]:
            self.assertNotRegex(HTML, r"await fetch\('" + re.escape(api), api)   # 예외로 멈추던 fetch→json 직접 호출 없음
        self.assertIn("'인터넷 연결이 불안정해요. 잠시 뒤 다시 눌러 주세요.'", HTML)
        self.assertIn("nb.textContent = '불러오는 중…'", HTML)          # 결과 보기 두 번 누름 방지

    def test_number_checks(self):
        self.assertIn("function checkNums()", HTML)
        self.assertIn("Math.max(1, Math.round(+$('#area').value))", HTML)   # 84.97㎡
        self.assertIn('<textarea id="nl" maxlength="500"', HTML)

    def test_ask_city_first_and_dynamic_area_text(self):
        self.assertIn("qs.push(['sgg', '어느 시·군인가요?', opts('#sgg')])", HTML)
        self.assertNotIn("이번 재난 대상 지역(거제시·통영시)이 아니에요", HTML)
        self.assertIn("Object.values(META.areas).map(x => x.sigungu).join('·')", HTML)   # areas 항목 이름 키는 sigungu
        self.assertIn("'도로명 주소를 적어 주세요. 예: 통영시 도남로 347'", HTML)


class ScriptSyntax(unittest.TestCase):
    """화면 스크립트 문법 검사 — 한 줄짜리 블록에 주석을 넣어 뒤 코드가 주석이 되며 화면 전체가 멈춘 일(11.18.) 재발 방지"""

    def test_scripts_parse(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        for page in ["index.html", "admin.html", "data.html", "gov.html", "partner.html"]:
            html = (ROOT / "web" / page).read_text(encoding="utf-8")
            for i, js in enumerate(re.findall(r"<script>([\s\S]*?)</script>", html)):
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
                    f.write(js)
                r = subprocess.run([node, "--check", f.name], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{page} 스크립트 {i}: {r.stderr[-300:]}")

    def test_no_code_after_line_comment(self):
        """'코드; // 설명 코드;'처럼 주석 뒤에 이어 쓴 코드는 실행되지 않음 — 문법 검사로는 못 잡아서 따로(11.18. #nRe가 안 바뀌던 문제)"""
        for page in ["index.html", "admin.html"]:
            for i, line in enumerate((ROOT / "web" / page).read_text(encoding="utf-8").splitlines(), 1):
                m = re.search(r";\s+//(.*)$", line)
                if m and "'" not in line[:m.start()].split("//")[-1]:
                    self.assertNotRegex(m.group(1), r"\$\('#[\w-]+'\)\.\w+(?:\.\w+)*\s*=|\bconst \w+ =|\bif \(", f"{page}:{i}")


class Round3(unittest.TestCase):
    def test_no_internal_ids_in_text(self):
        """주민 화면에 'D01'·'G03' 같은 내부 코드가 보이던 문제(서류·관계 설명)"""
        progs, _ = load_kb()
        for pid, p in progs.items():
            for doc in p["application"].get("documents") or []:
                self.assertNotRegex(doc, r"\([A-Z]{1,2}\d{2}[A-Z]?\)", pid)
            for rel in p.get("relations") or []:
                self.assertNotRegex(rel.get("note", ""), r"\([A-Z]{1,2}\d{2}[A-Z]?\)", pid)

    def test_ics_folding_and_gzip(self):
        self.assertIn("const fold = l =>", HTML)
        from app import server
        from fastapi.testclient import TestClient
        r = TestClient(server.app).get("/", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(r.headers.get("content-encoding"), "gzip")

    def test_rate_limits_allow_group_testing(self):
        from app import server
        self.assertGreaterEqual(server.RATE_GROUPS["/api/intake"][1], 80)
        self.assertGreaterEqual(server.RATE_GROUPS["/api/ask"][1], 80)


if __name__ == "__main__":
    unittest.main()


class LiveCheck1118(unittest.TestCase):
    """운영 서버(#48) 점검에서 나온 것(11.18.)."""

    def test_rag_blocks_reassurance(self):
        from ai import rag
        ans = "사진이 없어도 담당 공무원이 현장을 확인하기 때문에 괜찮습니다. [1]"
        self.assertIn("괜찮", rag.why_blocked(ans, "피해 사진은 복구 전에 찍어 두세요.", "사진이 없으면요?", 2) or "")
        self.assertIsNone(rag.why_blocked("복구 전에 사진을 찍어 두세요. [1]", "복구 전에 사진", "사진", 2))

    def test_soften_target(self):
        from ai import explain
        self.assertNotIn("대상입니다", explain.soften("주택 침수 재난지원금 대상입니다."))

    def test_ask_shows_only_cited_sources(self):
        self.assertIn("cited.has(s.n)", HTML)

    def test_photo_empty_result_has_note(self):
        self.assertIn("const found = d.why.length || d.items.length", HTML)

    def test_test_link_needs_consent_choice(self):
        self.assertIn("UT.ok !== null || !e.target.closest('#ldStart, #ldVoice, #ldPick, #ldSample')", HTML)

    def test_data_refresh_thread(self):
        src = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
        self.assertIn("def _start_data_refresh", src)
        self.assertIn("_start_data_refresh()", src)
        data = (ROOT / "web" / "data.html").read_text(encoding="utf-8")
        self.assertNotIn("아직 호출 기록 없음", data)

    def test_list_badge_matches_hero(self):
        self.assertIn("$('#bnN').textContent = okList(d).length", HTML)


class Recovery1118(unittest.TestCase):
    """재난 이후 회복 — 위기가족 긴급지원(G25, 가족센터)을 기본 화면에(11.18.)."""

    def test_g25_visible_with_official_source(self):
        programs, _ = load_kb()
        p = programs["G25"]; self.assertNotIn("N02", programs)
        self.assertTrue(p["mvp"])
        self.assertIn("1577-9337", p["agency"])
        self.assertTrue(any(s.get("official") and "mogef.go.kr" in s.get("url", "") for s in p["verification"]["sources"]))

    def test_g25_matched_for_flood_household(self):
        from datetime import date
        from match import Profile, match
        rs = {r.program_id: r for r in match(Profile("48220", "광도면", "주택", "침수", {}), "EV-2026-08-GN-RAIN", date(2026, 9, 5))}
        self.assertIn("G25", rs)
        self.assertTrue(rs["G25"].verified)


class FormMatch1118(unittest.TestCase):
    """공식 서식(별지 제1호서식, 2025.11.27. 개정)과 안내 문구 맞춤 — '3. 간접 지원'은 7가지 예·아니오 칸,
    공공요금 감면은 신고 + 개인정보 제3자 제공 동의로 처리(11.18.)."""

    def test_no_check_all_indirect(self):
        for bad in ("간접지원 칸</b>에 체크하면", "'간접지원' 칸</b> 모두 체크", "빠짐없이 체크", "신고서 간접지원 칸에 체크'"):
            self.assertNotIn(bad, HTML)
        g = (ROOT / "kb" / "proof_guide.json").read_text(encoding="utf-8")
        self.assertNotIn("간접지원 칸을 빠짐없이 체크", g)
        self.assertIn("제3자 제공", g)


class Privacy1118(unittest.TestCase):
    """개인정보는 건드리지 않음 — 상세 주소가 URL·접속 기록에 남지 않게(11.18.)."""

    def test_address_not_in_url(self):
        self.assertNotIn("/api/address?q=", HTML)
        src = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
        self.assertIn('@app.post("/api/address")', src)
        self.assertNotIn('@app.get("/api/address")', src)

    def test_address_api_post(self):
        from fastapi.testclient import TestClient
        from app.server import app
        c = TestClient(app)
        self.assertEqual(c.get("/api/address", params={"q": "통영시 도남로 347"}).status_code, 405)
        self.assertEqual(c.post("/api/address", json={"q": "가"}).status_code, 422)


class InputText1118(unittest.TestCase):
    """글자가 합쳐지거나 갈라진 입력(11.18.) — NFD 자모 분리, 음성 인식이 띄운 읍·면·동, '세입자 3명'."""

    AREAS = {"48220": {"sigungu": "통영시", "emd": ["광도면", "무전동", "봉평동"]}, "48310": {"sigungu": "거제시", "emd": ["장평동", "고현동"]}}

    def v(self, text):
        return {k: x["value"] for k, x in intake.parse(text, self.AREAS)["slots"].items()}

    def test_nfd_text(self):
        import unicodedata
        s = self.v(unicodedata.normalize("NFD", "통영시 광도면 세입자 3명 침수"))
        self.assertEqual((s.get("emd"), s.get("tenure"), s.get("damage_type")), ("광도면", "tenant", "침수"))

    def test_spaced_emd(self):
        self.assertEqual(self.v("통영 광 도 면 세입자 침수").get("emd"), "광도면")
        self.assertEqual(self.v("거제 장 평 동 가게 침수").get("emd"), "장평동")
        self.assertEqual(self.v("광도면 아니고 무 전 동이에요 침수").get("emd"), "무전동")

    def test_household_after_tenure(self):
        self.assertEqual(self.v("통영시광도면 세입자 3명 집이 잠겼어요").get("household_size"), 3)


class Android1118(unittest.TestCase):
    """안드로이드 점검(11.18.) — 강제 다크 모드에서 선택 창·글자가 안 보이는 것 방지, 제목줄 겹침, 국민안전24 안내."""

    def test_light_only(self):
        self.assertIn('<meta name="color-scheme" content="light only">', HTML)
        self.assertIn(":root{color-scheme:light only;", HTML)

    def test_appbar_title_ellipsis(self):
        self.assertIn(".appbar b{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}", HTML)

    def test_online_report_folded(self):
        fn = HTML[HTML.index("function onlineReport()"):HTML.index("function todoBoxEmp(d)")]
        self.assertIn('<details class="lrow"', fn)                  # 접어 둠 — 화면이 늘지 않게
        self.assertIn("https://www.safekorea.go.kr", fn)
        self.assertIn("META.event.crisis !== '자연재난' || META.event.demo", fn)
        self.assertIn("지번주소", fn)

    def test_touch_targets(self):
        self.assertIn("summary{cursor:pointer;font-size:14px;color:var(--sub);padding:9px 0}", HTML)
        self.assertIn(".fdots button{flex:1;border:0;background:none;padding:8px 0;margin:-8px 0;", HTML)
        self.assertIn("@media (max-width:340px){.appbar .ab-save span{display:none}", HTML)
