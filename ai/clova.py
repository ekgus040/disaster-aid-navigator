"""네이버클라우드(민관협력 지원 플랫폼 제공) AI·메시지 API 어댑터.

키는 .env 또는 환경변수로만 받는다. 키가 없으면 available()이 False — 호출부는 규칙 기반 대체 경로를 쓴다.
  CLOVA_OCR_URL, CLOVA_OCR_SECRET          — CLOVA OCR General (APIGW invoke URL, Secret Key)
  CLOVA_STUDIO_KEY, CLOVA_STUDIO_MODEL     — CLOVA Studio Chat Completions v3 (기본 HCX-005)
  SENS_ACCESS_KEY, SENS_SECRET_KEY, SENS_SERVICE_ID, SENS_FROM — SENS SMS v2
명세: CLOVA OCR General(V2), CLOVA Studio /v3/chat-completions/{model} — 네이버클라우드 API 문서(2026-10-21 확인)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.request
import uuid
from pathlib import Path

try:
    from engine.collectlog import track  # 데이터 수집 기록(11.18.)
except ImportError:  # pragma: no cover
    def track(*a, **k):
        return lambda f: f

ROOT = Path(__file__).resolve().parent.parent


def env(name: str, default: str | None = None) -> str | None:
    if os.environ.get(name):
        return os.environ[name]
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.startswith(name + "="):
                v = line.split("=", 1)[1].strip()
                return v or default
    return default


def _post(url: str, body: dict, headers: dict, timeout: int = 30) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json", **headers}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class ClovaOCR:
    def __init__(self):
        self.url, self.secret = env("CLOVA_OCR_URL"), env("CLOVA_OCR_SECRET")

    def available(self) -> bool:
        return bool(self.url and self.secret)

    @track("CLOVA OCR", len)
    def read_lines(self, image_path: str | Path) -> list[str]:
        """이미지 → 줄 단위 텍스트 (lineBreak 기준으로 inferText 결합)."""
        p = Path(image_path)
        body = {"version": "V2", "requestId": str(uuid.uuid4()), "timestamp": int(time.time() * 1000), "lang": "ko",
                "images": [{"format": p.suffix.lstrip(".").lower(), "name": p.stem,
                            "data": base64.b64encode(p.read_bytes()).decode()}]}
        res = _post(self.url, body, {"X-OCR-SECRET": self.secret})
        img = res["images"][0]
        if img.get("inferResult") != "SUCCESS":
            raise RuntimeError(f"OCR 실패: {img.get('message')}")
        lines, cur = [], []
        for f in img.get("fields", []):
            cur.append(f["inferText"])
            if f.get("lineBreak"):
                lines.append(" ".join(cur))
                cur = []
        if cur:
            lines.append(" ".join(cur))
        return lines


class ClovaStudio:
    HOST = "https://clovastudio.stream.ntruss.com"

    def __init__(self):
        self.key, self.model = env("CLOVA_STUDIO_KEY"), env("CLOVA_STUDIO_MODEL", "HCX-005")

    def available(self) -> bool:
        return bool(self.key)

    @track("CLOVA Studio(HyperCLOVA X)")
    def chat(self, system: str, user: str, max_tokens: int = 400, temperature: float = 0.2,
             model: str | None = None, image_b64: str | None = None) -> str:
        """model: 작업별 모델 지정(분류는 HCX-DASH-002 등). image_b64가 있으면 HCX-005 이미지 입력."""
        content = user
        if image_b64:
            model = "HCX-005"
            # 서버 실호출 점검(10.30.): 접두어 없는 base64는 40001(Invalid parameter) — data URI 형식이어야 함
            if not image_b64.startswith("data:"):
                image_b64 = "data:image/jpeg;base64," + image_b64
            content = [{"type": "image_url", "dataUri": {"data": image_b64}}, {"type": "text", "text": user}]
        body = {"messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
                "maxTokens": max_tokens, "temperature": temperature, "topP": 0.8, "repetitionPenalty": 1.1}
        res = _post(f"{self.HOST}/v3/chat-completions/{model or self.model}", body,
                    {"Authorization": f"Bearer {self.key}", "X-NCP-CLOVASTUDIO-REQUEST-ID": str(uuid.uuid4())})
        if res.get("status", {}).get("code") not in ("20000", 20000):
            raise RuntimeError(f"CLOVA Studio 오류: {res.get('status')}")
        return res["result"]["message"]["content"]

    @track("CLOVA Studio 임베딩")
    def embed(self, text: str) -> list[float]:
        """임베딩 v2(bge-m3, 1024차원, 코사인 유사도) — AI ⑦ 근거 검색(11.17.). 명세: /v1/api-tools/embedding/v2"""
        res = _post(f"{self.HOST}/v1/api-tools/embedding/v2", {"text": text[:6000]},
                    {"Authorization": f"Bearer {self.key}", "X-NCP-CLOVASTUDIO-REQUEST-ID": str(uuid.uuid4())}, timeout=20)
        if res.get("status", {}).get("code") not in ("20000", 20000):
            raise RuntimeError(f"CLOVA Studio 임베딩 오류: {res.get('status')}")
        return res["result"]["embedding"]


class ClovaSpeech:
    """음성 → 글(11.17. 녹음 입력). 60초 이내·16kHz 이상 WAV.
    - CLOVA Speech Recognition(CSR): CLOVA_CSR_ID·CLOVA_CSR_SECRET (콘솔 AI·NAVER API Application, x-ncp-apigw 헤더)
    - 또는 CLOVA Speech 단문 인식: CLOVA_SPEECH_SECRET (+ CLOVA_SPEECH_URL, 기본 clovaspeech-gw)
    명세: api.ncloud-docs.com ai-naver-clovaspeechrecognition-stt / ai-application-service-clovaspeech-shortsentence"""
    CSR_URL = "https://naveropenapi.apigw.ntruss.com/recog/v1/stt?lang=Kor"
    SPEECH_URL = "https://clovaspeech-gw.ncloud.com/recog/v1/stt?lang=Kor"

    def __init__(self):
        self.csr_id, self.csr_secret = env("CLOVA_CSR_ID"), env("CLOVA_CSR_SECRET")
        self.speech_secret = env("CLOVA_SPEECH_SECRET")
        self.speech_url = env("CLOVA_SPEECH_URL", self.SPEECH_URL)

    def available(self) -> bool:
        return bool(self.speech_secret or (self.csr_id and self.csr_secret))

    def name(self) -> str:
        return "CLOVA Speech" if self.speech_secret else "CLOVA Speech Recognition(CSR)"

    @track("CLOVA Speech(음성 인식)")
    def stt(self, audio: bytes) -> str:
        if self.speech_secret:
            url, hd = self.speech_url, {"X-CLOVASPEECH-API-KEY": self.speech_secret}
        else:
            url, hd = self.CSR_URL, {"X-NCP-APIGW-API-KEY-ID": self.csr_id, "X-NCP-APIGW-API-KEY": self.csr_secret}
        req = urllib.request.Request(url, data=audio, headers={"Content-Type": "application/octet-stream", **hd}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.loads(r.read().decode("utf-8"))
        if "text" not in res:
            raise RuntimeError(f"음성 인식 오류: {res}")
        return res["text"].strip()


class Sens:
    """SENS SMS v2. dry_run(기본)이면 실제 발송 없이 요청 본문만 돌려준다.
    서명: HMAC-SHA256(secret, "POST {uri}\\n{timestamp}\\n{accessKey}") → base64 (NCP API Gateway 서명 v2)."""
    HOST = "https://sens.apigw.ntruss.com"

    def __init__(self, dry_run: bool = True):
        self.ak, self.sk = env("SENS_ACCESS_KEY"), env("SENS_SECRET_KEY")
        self.sid, self.sender = env("SENS_SERVICE_ID"), env("SENS_FROM")
        self.dry_run = dry_run or not all([self.ak, self.sk, self.sid, self.sender])

    @staticmethod
    def kind(text: str) -> str:
        return "SMS" if len(text.encode("euc-kr", errors="replace")) <= 90 else "LMS"

    def send(self, to: str, text: str, subject: str = "재난지원 내비게이터") -> dict:
        t = self.kind(text)
        body = {"type": t, "contentType": "COMM", "countryCode": "82", "from": self.sender or "(발신번호 미등록)",
                "content": text, "messages": [{"to": to.replace("-", "")}]}
        if t == "LMS":
            body["subject"] = subject
        if self.dry_run:
            return {"dry_run": True, "type": t, "body": body}
        uri = f"/sms/v2/services/{self.sid}/messages"
        ts = str(int(time.time() * 1000))
        sig = base64.b64encode(hmac.new(self.sk.encode(), f"POST {uri}\n{ts}\n{self.ak}".encode(), hashlib.sha256).digest()).decode()
        res = _post(self.HOST + uri, body, {"x-ncp-apigw-timestamp": ts, "x-ncp-iam-access-key": self.ak,
                                            "x-ncp-apigw-signature-v2": sig})
        return {"dry_run": False, "type": t, "response": res}
