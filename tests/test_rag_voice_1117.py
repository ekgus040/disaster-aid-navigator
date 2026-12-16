"""AI ⑦ 근거 찾아 답하기(RAG)·녹음 입력(11.17.)"""
import io
import os
import sys
import unittest
import wave
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from fastapi.testclient import TestClient  # noqa: E402

from ai import rag  # noqa: E402
from ai.clova import ClovaSpeech  # noqa: E402
from app import server  # noqa: E402
from match import load_kb  # noqa: E402

HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
EV = "EV-2026-08-GN-RAIN"
CTX = {"event_id": EV, "sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수",
       "extra": {"is_owner": False, "is_tenant": True, "is_resident": True, "household_size": 3}, "as_of": "2026-09-05"}


def wav(seconds=1.0, rate=16000):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return b.getvalue()


class FakeLLM:
    def __init__(self, reply):
        self.reply, self.seen = reply, None

    def available(self):
        return True

    def chat(self, system, user, **kw):
        self.seen = user
        return self.reply


class RagTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        programs, events = load_kb()
        cls.chunks = rag.build_chunks(programs, events, EV)
        cls.ix = rag.Index(cls.chunks)

    def test_corpus(self):
        ids = {c["id"] for c in self.chunks}
        self.assertTrue({"P:D01", "P:D02", "G:S1", "F:layout", "PH:common", "D:4"} <= ids)
        self.assertTrue(any(i.startswith("E:EV-2026-08-GN-RAIN:DEC-") for i in ids))
        self.assertTrue(all(c["sources"] is not None for c in self.chunks))

    def test_retrieval_accuracy(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import rag_eval
        r = rag_eval.run(self.ix)
        self.assertGreaterEqual(r["hit3"] / r["n"], 0.9, r["miss"])

    def test_other_area_deadline_filtered(self):
        ids = [c["id"] for c, _ in self.ix.search("신고 기한 연장됐나요", k=5, sigungu="48220")]
        self.assertFalse(any("GEOJE" in i for i in ids))   # 통영 주민에게 거제 연장 기한을 보이지 않음

    def test_llm_answer_with_citation_passes_and_gets_verdict(self):
        llm = FakeLLM("주택 침수 재난지원금은 실제로 사는 소유자나 세입자에게 지원돼요 [1].")
        v = {"D02": {"name": "주택 침수 재난지원금", "status": "현재 확인 가능", "reasons": [], "deadline": None}}
        out = rag.answer("세입자도 재난지원금 받나요?", self.ix, llm=llm, verdicts=v)
        self.assertIn("CLOVA Studio", out["by"])
        self.assertIn("[판정]", llm.seen)   # 판정 엔진 결과를 근거와 함께 넘김
        self.assertEqual(out["sources"][0]["verdict"], "현재 확인 가능")

    def test_guard_blocks_invented_number(self):
        out = rag.answer("세입자도 재난지원금 받나요?", self.ix, llm=FakeLLM("세입자는 1,234만 원을 받아요 [1]."))
        self.assertIn("가드 차단", out["by"])
        self.assertIn("숫자", out["blocked"])

    def test_guard_blocks_no_citation_and_confirmation(self):
        self.assertIn("가드 차단", rag.answer("전기세 감면되나요", self.ix, llm=FakeLLM("감면돼요."))["by"])
        out = rag.answer("전기세 감면되나요", self.ix, llm=FakeLLM("누구나 감면돼요 [1]."))
        self.assertIn("확정 표현", out["blocked"])

    def test_off_topic_no_llm_call(self):
        llm = FakeLLM("x [1]")
        out = rag.answer("오늘 날씨 어때요", self.ix, llm=llm)
        self.assertIsNone(llm.seen)
        self.assertEqual(out["sources"], [])

    def test_api_ask_without_key_uses_evidence_sentences(self):
        c = TestClient(server.app)
        with mock.patch.object(server, "_llm_or_none", return_value=None):
            d = c.post("/api/ask", json={"question": "전기세도 감면되나요?", "ctx": CTX}).json()
        self.assertEqual(d["sources"][0]["title"], "전기요금 감면")
        self.assertEqual(d["sources"][0]["verdict"], "현재 확인 가능")
        self.assertIn("[1]", d["answer"])
        self.assertIn("근거 문장", d["by"])


class SttTest(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(server.app)

    def test_no_key_503(self):
        with mock.patch.dict(os.environ, {"CLOVA_CSR_ID": "", "CLOVA_CSR_SECRET": "", "CLOVA_SPEECH_SECRET": ""}):
            self.assertEqual(self.c.post("/api/stt", content=wav()).status_code, 503)
            self.assertFalse(self.c.get("/api/meta").json()["stt"])

    def test_validation_and_success(self):
        with mock.patch.dict(os.environ, {"CLOVA_SPEECH_SECRET": "k"}), \
                mock.patch.object(ClovaSpeech, "stt", return_value="1층 거실까지 물이 찼어요"):
            self.assertEqual(self.c.post("/api/stt", content=b"not wav").status_code, 400)
            self.assertEqual(self.c.post("/api/stt", content=wav(1, 8000)).status_code, 400)    # 16kHz 미만
            self.assertEqual(self.c.post("/api/stt", content=wav(0.1)).status_code, 400)        # 너무 짧음
            self.assertEqual(self.c.post("/api/stt", content=b"x" * (server.STT_MAX + 1)).status_code, 413)
            d = self.c.post("/api/stt", content=wav(2)).json()
            self.assertEqual(d["text"], "1층 거실까지 물이 찼어요")
            self.assertEqual(d["by"], "CLOVA Speech")

    def test_csr_headers(self):
        with mock.patch.dict(os.environ, {"CLOVA_SPEECH_SECRET": "", "CLOVA_CSR_ID": "id", "CLOVA_CSR_SECRET": "sec"}):
            sp = ClovaSpeech()
            self.assertTrue(sp.available())
            with mock.patch("urllib.request.urlopen") as uo:
                uo.return_value.__enter__.return_value.read.return_value = b'{"text": " hi "}'
                self.assertEqual(sp.stt(wav()), "hi")
                req = uo.call_args[0][0]
                self.assertTrue(req.full_url.startswith("https://naveropenapi.apigw.ntruss.com/recog/v1/stt?lang=Kor"))
                self.assertEqual(req.headers["X-ncp-apigw-api-key-id"], "id")

    def test_screen(self):
        self.assertIn('data-mic="nl"', HTML)
        self.assertIn('data-mic="askQ"', HTML)
        self.assertIn("toWav(buf, rate)", HTML)            # 16kHz WAV로 바꿔 보냄
        self.assertIn("window.SpeechRecognition || window.webkitSpeechRecognition", HTML)   # 키 없으면 브라우저 음성 인식
        self.assertIn('id="askBox"', HTML)
        self.assertIn("질문은 저장하지 않아요", HTML)


if __name__ == "__main__":
    unittest.main()
