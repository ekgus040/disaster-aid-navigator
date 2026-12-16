"""AI(공고 추출·근거 설명)와 플랫폼 연동(저장·알림) 테스트 — 외부 API 없이 고정 샘플·가짜 모델로."""
import json
import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))
from ai import explain as ex  # noqa: E402
from ai import notice  # noqa: E402
from ai.clova import Sens  # noqa: E402
from match import Profile, load_kb, match  # noqa: E402

LINES = json.loads((ROOT / "tests" / "fixtures" / "ocr_busan_nts.json").read_text(encoding="utf-8"))["lines"]


class FakeLLM:
    def __init__(self, answer):
        self.answer = answer

    def available(self):
        return True

    def chat(self, system, user, **kw):
        return self.answer


class NoticeExtraction(unittest.TestCase):
    def test_extract_busan_nts_notice(self):
        f = notice.extract(LINES)
        self.assertEqual(f["issuer"], "부산지방국세청")
        self.assertEqual(f["regions"], ["통영시", "거제시"])
        self.assertIn("종합소득세", f["item"])
        self.assertEqual((f["original"], f["new"]), ("2026-08-31", "2026-11-02"))
        self.assertTrue(all(f["verified_fields"].values()))

    def test_already_reflected(self):
        c = notice.compare(notice.extract(LINES))
        self.assertEqual(c["status"], "이미 반영")
        self.assertEqual(c["deadline_id"], "DL-NTS-INCOMETAX-2025")

    def test_change_candidate_and_approve(self):
        lines = [l.replace("2026년 11월 02일", "2026년 11월 30일") for l in LINES]
        c = notice.compare(notice.extract(lines))
        self.assertEqual((c["status"], c["to"]), ("변경 후보", "2026-11-30"))
        tmp = Path(tempfile.mkdtemp()) / "events.json"
        shutil.copy(ROOT / "kb" / "events.json", tmp)
        dl = notice.approve(c, None, "운영자", events_path=tmp, source_title="세정지원 안내 이미지")
        self.assertEqual(dl["date"], "2026-11-30")
        self.assertEqual(dl["history"][0]["date"], "2026-11-02")      # 이전 값 보존
        self.assertEqual(dl["verification"]["approved_by"], "운영자")

    def test_unverifiable_llm_value_blocked(self):
        """라벨이 없는 공고 → LLM 추출. 원문에 없는 날짜를 지어내면 반영 불가"""
        lines = ["부산지방국세청 안내", "통영시 거제시 종합소득세 납부기한을 2026년 8월 31일에서 연장합니다"]
        llm = FakeLLM('{"issuer":"부산지방국세청","regions":["통영시","거제시"],"item":"종합소득세",'
                      '"original_text":"2026년 8월 31일","new_text":"2026년 12월 31일"}')
        c = notice.compare(notice.extract(lines, llm=llm))
        self.assertEqual(c["status"], "검증 실패")


class Explanation(unittest.TestCase):
    def setUp(self):
        programs, _ = load_kb()
        r = {x.program_id: x for x in match(Profile("48310", "고현동", "주택", "침수", {"is_resident": True}),
                                            "EV-2026-08-GN-RAIN", date(2026, 8, 22))}["D01"]
        self.result = {"status": r.status, "reasons": r.reasons, "deadline": r.deadline}
        self.program = programs["D01"]

    def test_template_without_key(self):
        e = ex.explain(self.result, self.program)
        self.assertEqual(e["by"], "template")
        self.assertIn("2026-08-28", e["text"])

    def test_llm_answer_with_invented_number_rejected(self):
        e = ex.explain(self.result, self.program, llm=FakeLLM("피해 신고 후 300만 원을 받을 수 있어요."))
        self.assertTrue(e["by"].startswith("template"))
        self.assertIn("rejected", e)

    def test_llm_answer_using_only_facts_accepted(self):
        e = ex.explain(self.result, self.program, llm=FakeLLM("재난이 끝난 뒤 10일 이내, 2026-08-28까지 신고하면 돼요."))
        self.assertEqual(e["by"], "CLOVA Studio")


    def test_real_hcx_answer_contradicting_method_rejected(self):
        """2026-10-21 실제 HCX-005 답: 따로 신청해야 하는 지원을 '신청하지 않아도 된다'고 하고, 사실에 없는 '나이' 언급"""
        programs, _ = load_kb()
        r = {x.program_id: x for x in match(Profile("48310", "고현동", "주택", "침수", {"is_resident": True}),
                                            "EV-2026-08-GN-RAIN", date(2026, 8, 22))}["D02"]
        res = {"status": r.status, "reasons": r.reasons, "deadline": r.deadline}
        bad = ("주택이 물에 잠겨 고치지 않으면 살 수 없을 때, 집 주인이나 살고 있는 사람에게 돈을 줄 수 있습니다. "
               "시청이나 군청, 구청에서 도와줄 수 있고, 따로 신청하지 않아도 됩니다. 나이가 많아도 쉽게 받을 수 있으니 걱정 마세요.")
        e = ex.explain(res, programs["D02"], llm=FakeLLM(bad))
        self.assertTrue(e["by"].startswith("template"))
        # 신청 방법은 AI가 아니라 규칙 문장 — 침수 지원금은 피해 신고 뒤 조사로 지급(via_report, 12.12. 결과 카드와 맞춤)
        self.assertIn("따로 신청 안 해요", e["text"])
        self.assertNotIn("따로 신청해요", e["text"])

    def test_real_hcx_answer_softened_and_accepted(self):
        """2026-10-21 실제 HCX-005 답(신청 언급 없음) — 단정 표현만 낮춰서 통과"""
        programs, _ = load_kb()
        r = {x.program_id: x for x in match(Profile("48310", "고현동", "주택", "침수", {"is_resident": True}),
                                            "EV-2026-08-GN-RAIN", date(2026, 8, 22))}["D02"]
        good = ("주택 침수 재난지원금은 집이 물에 잠겨 고치지 않으면 살 수 없게 된 경우에 받을 수 있습니다. "
                "집 주인이나 그 집에 사는 세입자가 대상이 됩니다.")
        e = ex.explain({"status": r.status, "reasons": r.reasons, "deadline": r.deadline}, programs["D02"], llm=FakeLLM(good))
        self.assertEqual(e["by"], "CLOVA Studio")
        self.assertNotIn("받을 수 있습니다", e["text"])
        self.assertIn("해당할 수 있어요", e["text"])
        self.assertIn("따로 신청 안 해요", e["text"])


class StoreAndNotify(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT / "app"))
        import store
        self.store = store
        self.db = Path(tempfile.mkdtemp()) / "t.db"

    def test_declaration_expansion_notifies_only_affected(self):
        s = self.store
        p_gwangdo = {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수", "extra": {"is_resident": True}}
        p_geoje = {"sigungu_code": "48310", "emd": "고현동", "target": "주택", "damage_type": "침수", "extra": {"is_resident": True}}
        s.subscribe("010-1234-5678", p_gwangdo, date(2026, 8, 22), path=self.db)
        s.subscribe("010-2222-3333", p_geoje, date(2026, 8, 22), path=self.db)
        out = {o["phone"]: o for o in s.run_update(date(2026, 9, 5), path=self.db)}
        ty, gj = out["010****5678"], out["010****3333"]
        self.assertTrue(ty["dry_run"])
        self.assertIn("새로 해당되는 지원 5건", ty["text"])        # 통영 전역 확대
        self.assertNotIn("새로 해당", gj["text"])                 # 거제는 8/21부터 선포 지역
        self.assertIn("기한 08/28→09/04", gj["text"])             # 대신 신고 기한 연장(8/25 공고) 알림
        # 미리보기는 기록하지 않음 → 다시 미리보기해도 같은 결과(10.28. 리뷰: 미리보기 뒤 실제 발송이 비던 문제)
        self.assertEqual(len(s.run_update(date(2026, 9, 5), path=self.db)), 2)
        sent = s.run_update(date(2026, 9, 5), dry_run=False, path=self.db)   # 실행했지만 문자 키가 없음
        self.assertEqual(len(sent), 2)
        self.assertTrue(all(o.get("error") for o in sent))                    # 보내지 않았다고 표시
        # 키 없이 '실행'한 변화는 보낸 것으로 치지 않음 — 키를 넣은 뒤 다시 보낼 수 있어야 함(10.31. 점검: 알림이 사라지던 문제)
        self.assertEqual(len(s.run_update(date(2026, 9, 6), path=self.db)), 2)
        sms = s.Sens(dry_run=True)
        orig = s.Sens
        s.Sens = lambda dry_run=True: type("Live", (), {"send": lambda self, to, text: {**sms.send(to, text), "dry_run": False}})() \
            if not dry_run else orig(dry_run=True)
        try:
            self.assertEqual(len(s.run_update(date(2026, 9, 5), dry_run=False, path=self.db)), 2)  # 실제 발송(모의)
        finally:
            s.Sens = orig
        self.assertEqual(s.run_update(date(2026, 9, 6), path=self.db), [])   # 실제로 보낸 변화는 다시 안 보냄
        self.assertEqual(s.run_update(date(2026, 8, 30), dry_run=False, path=self.db), [])   # 과거 기준으로 거꾸로 비교 안 함

    def test_resubscribe_same_conditions_upserts(self):
        s = self.store
        p = {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수", "extra": {"is_resident": True}}
        a = s.subscribe("010-1234-5678", p, date(2026, 8, 22), path=self.db)
        b = s.subscribe("010-1234-5678", dict(reversed(list(p.items()))), date(2026, 8, 22), path=self.db)
        self.assertEqual(a, b)
        self.assertNotEqual(a, s.subscribe("010-1234-5678", {**p, "damage_type": "반파"}, date(2026, 8, 22), path=self.db))

    def test_retention_and_delete(self):
        s = self.store
        sid = s.subscribe("01000000000", {"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수"},
                          date(2026, 8, 22), path=self.db)
        self.assertGreater(s.retention_date(), date(2026, 12, 28))        # 마지막 기한 + 90일
        self.assertEqual(s.purge_expired(date(2026, 10, 21), path=self.db), 0)
        self.assertTrue(s.unsubscribe(sid, path=self.db))

    def test_sms_or_lms_by_length(self):
        self.assertEqual(Sens.kind("짧은 문자"), "SMS")
        self.assertEqual(Sens.kind("가" * 60), "LMS")


if __name__ == "__main__":
    unittest.main()


class ClovaRealCallFixes(unittest.TestCase):
    """서버 실호출 점검(10.30.)에서 찾은 문제 — 회귀 방지"""

    def test_image_sent_as_data_uri(self):
        from unittest import mock
        from ai import clova
        sent = {}

        def fake_post(url, body, headers, timeout=30):
            sent["body"] = body
            return {"status": {"code": "20000"}, "result": {"message": {"content": "{}"}}}
        with mock.patch.object(clova, "_post", fake_post), mock.patch.dict("os.environ", {"CLOVA_STUDIO_KEY": "x"}):
            clova.ClovaStudio().chat("s", "u", image_b64="QUJD")
        part = sent["body"]["messages"][1]["content"][0]
        self.assertEqual(part["dataUri"]["data"], "data:image/jpeg;base64,QUJD")

    def test_llm_failure_falls_back_to_rules(self):
        class Broken:
            def chat(self, *a, **k):
                raise RuntimeError("down")
        f = notice.extract(["부산지방국세청 알림", "통영시, 거제시 납세자 납부기한을 2026년 08월 31일에서 2026년 11월 02일로 연장"], llm=Broken())
        self.assertEqual(f["method"], "rule (llm 실패)")
        self.assertEqual((f["original"], f["new"]), ("2026-08-31", "2026-11-02"))


class NoticeSnap(unittest.TestCase):
    def test_llm_value_snapped_to_source(self):
        class Fake:
            def chat(self, *a, **k):
                return '{"item": "호우피해 납세자의 종합소득세 확정신고 무납부 고지분 납부기한 연장"}'
        lines = ["부산지방국세청 알림", "경상남도 통영시, 거제시 호우피해 납세자의 종합소득세 확정신고 무납부 고지분",
                 "납부기한을 2026년 08월 31일에서 2026년 11월 02일로 연장합니다."]
        f = notice.extract(lines, llm=Fake())
        self.assertTrue(f["verified_fields"]["item"])
        self.assertTrue(f["item"].startswith("호우피해 납세자의 종합소득세"))
