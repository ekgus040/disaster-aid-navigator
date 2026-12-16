"""11.20. 실서버 점검(실사용 테스트 배포 전) — 기준일 기본값·피해 유형 뜻·질문 답 근거·섬 임시주거시설."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ai import rag  # noqa: E402
from engine import shelter  # noqa: E402

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")


class TestDefaultDate(unittest.TestCase):
    def test_live_event_defaults_to_today(self):
        # 운영 중인 재난은 마지막 프리셋('오늘')이 기본, 시연 재난은 첫 프리셋
        self.assertIn("const live = !META.event.demo, def = live ? META.presets.length - 1 : 0;", HTML)
        self.assertIn("오늘 · 지금 내 상황", HTML)


class TestDamageHint(unittest.TestCase):
    def test_every_house_damage_type_has_hint(self):
        for t in ("침수", "반파", "전파", "유실", "파손"):
            self.assertIn(f"'{t}': '", HTML)
        self.assertIn("공무원 조사로 정해져요", HTML)


class FakeLLM:
    def __init__(self, text):
        self.text = text

    def chat(self, *a, **k):
        return self.text


class TestAsk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app import server
        cls.index = server._rag_index("EV-2026-08-GN-RAIN")

    def test_damage_type_question_finds_definitions(self):
        for q in ("반파랑 전파는 누가 정해요?", "반파가 뭐예요", "전파 기준이 뭐예요"):
            top = self.index.search(q, k=1)[0][0]
            self.assertEqual(top["id"], "G:damage_types", q)

    def test_not_found_answer_has_no_sources(self):
        r = rag.answer("반파랑 전파는 누가 정해요?", self.index, llm=FakeLLM("근거 자료에서 찾지 못했어요. 행정복지센터에 물어보세요."))
        self.assertEqual(r["sources"], [])

    def test_cited_answer_keeps_sources(self):
        r = rag.answer("반파가 뭐예요", self.index, llm=FakeLLM("반파는 기둥·벽체·지붕 등 주요 구조부가 파손되어 수리하지 않고는 주택 사용이 불가능한 경우예요 [1]."))
        self.assertTrue(r["sources"])


class TestShelterIslands(unittest.TestCase):
    D = {"shelters": [
        {"sigungu_code": "48220", "emd": "사량면", "name": "사량중학교", "capacity": 309},
        {"sigungu_code": "48220", "emd": "욕지면", "name": "욕지초", "capacity": 2000},
        {"sigungu_code": "48220", "emd": "무전동", "name": "통영체육관", "capacity": 1202},
    ]}

    def test_mainland_resident_gets_no_island_shelter(self):
        names = [s["name"] for s in shelter.for_area(self.D, "48220", "광도면")["shelters"]]
        self.assertEqual(names, ["통영체육관"])

    def test_island_resident_still_sees_own_island(self):
        names = [s["name"] for s in shelter.for_area(self.D, "48220", "사량면")["shelters"]]
        self.assertEqual(names, ["사량중학교"])


if __name__ == "__main__":
    unittest.main()


class TestResultScreen1121(unittest.TestCase):
    """11.20. 2차 — 기한 지난 지원 분리·'신고했다면'·할 일 순서·입력 편의(기본 피해 유형 없음 등)."""

    def test_expired_items_counted_separately(self):
        self.assertIn("const lateList = d =>", HTML)
        self.assertIn("신청 기한이 지났어요", HTML)
        self.assertIn("기한 지난 ${nl}건 따로", HTML)

    def test_reported_unknown_after_deadline_says_if_reported(self):
        self.assertIn("피해 신고를 했다면</span> 받는 금액이에요", HTML)

    def test_todo_puts_report_before_photo_after_deadline(self):
        self.assertIn("if (!past) items.push(photo);", HTML)
        self.assertIn("if (past) items.push(photo);", HTML)

    def test_no_preselected_damage_type(self):
        self.assertNotIn('<button data-v="침수" class="on">', HTML)
        self.assertIn("dmg: '', asof", HTML)
        self.assertIn("피해 유형(침수·반파·전파 등)을 골라 주세요", HTML)

    def test_pick_flow_skips_voice_step_in_counter(self):
        self.assertIn("SKIP1 = true; openForm(2)", HTML)
        self.assertIn("`${FSTEP - off}/${LASTSTEP() - off}", HTML)

    def test_address_list_hides_legal_admin_jargon(self):
        self.assertNotIn("법정동 ${esc(a.legal_emd)} → 행정동", HTML)
        self.assertIn("담당 주민센터", HTML)


class TestExpiredNotInNowCount(unittest.TestCase):
    """오늘 기준 광도면 침수 세입자: 이재민 의료급여(11.13. 마감)는 '확인 가능'이지만 기한이 지나 따로 셈."""

    def test_engine_marks_medical_aid_expired_today(self):
        from datetime import date
        from engine.match import Profile, match
        rs = {r.program_id: r for r in match(Profile("48220", "광도면", "주택", "침수", {"is_tenant": True, "is_resident": True, "household": 3}),
                                             "EV-2026-08-GN-RAIN", date(2026, 11, 21), mvp_only=False)}
        l04 = rs.get("L04")
        self.assertIsNotNone(l04)
        self.assertTrue(l04.deadline and l04.d_day < 0)


class TestSources1121(unittest.TestCase):
    """11.21. 원문 미확인 2개 중 F01은 법제처 시행령 원문으로 확인, 보도자료 피드 재시도, 수집 현황에 실패 이유·대기 이유."""

    def test_f01_verified_by_decree(self):
        import json
        ps = json.loads((ROOT / "kb" / "programs.json").read_text(encoding="utf-8"))
        ps = ps["programs"] if isinstance(ps, dict) else ps
        f01 = next(p for p in ps if p["id"] == "F01")
        self.assertEqual(f01["verification"]["status"], "verified")
        self.assertTrue(any("law.go.kr" in s["url"] for s in f01["verification"]["sources"]))
        l03 = next(p for p in ps if p["id"] == "L03")
        self.assertTrue(any("ordinInfoP" in s["url"] for s in l03["verification"]["sources"]))

    def test_feed_retries_once_on_network_error(self):
        from unittest import mock
        from app import watch
        calls = []

        class R:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, n): return b"<rss><channel></channel></rss>"

        def fake(req, timeout):
            calls.append(timeout)
            if len(calls) == 1:
                raise TimeoutError("slow")
            return R()
        with mock.patch("urllib.request.urlopen", fake), mock.patch("time.sleep"):
            self.assertTrue(watch.fetch("https://example.com/rss").startswith(b"<rss"))
        self.assertEqual(calls, [30, 30])

    def test_data_status_shows_waiting_and_error(self):
        from fastapi.testclient import TestClient
        from app.server import app
        d = TestClient(app).get("/api/data-status").json()
        crisis = next(s for s in d["sources"] if s["name"] == "위기 데이터 API")
        self.assertIn("waiting", crisis)   # 테스트 환경엔 키가 없음
        feed = next(s for s in d["sources"] if s["name"] == "정부 보도자료 피드")
        self.assertIn("last_error", feed["stat"])
