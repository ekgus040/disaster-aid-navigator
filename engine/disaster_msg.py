"""긴급재난문자 수집(11.21.) — 재난안전데이터공유플랫폼 「행정안전부_긴급재난문자」(DSSP-IF-00247).

왜: 시·군은 피해 신고 접수 기간, 임시주거시설 개방, 지원금 신청 안내를 재난문자로 먼저 보낸다.
    보도자료·게시판보다 빠른 신호라 운영자가 '피해 신고 시작'·'기한 안내'를 놓치지 않게 함께 모은다.
API: https://www.safetydata.go.kr/V2/api/DSSP-IF-00247 (serviceKey, pageNo, numOfRows, returnType, crtDt=조회 시작일 YYYYMMDD, rgnNm=지역명)
  - 응답 필드: SN(번호), CRT_DT(생성 일시), MSG_CN(내용), RCPTN_RGN_NM(수신 지역), EMRG_STEP_NM(단계), DST_SE_NM(재해 구분)
  - 응답 래퍼가 바뀌어도 MSG_CN이 있는 레코드를 어디서든 찾음
키: .env DISASTER_MSG_KEY(공유플랫폼에서 이 데이터 활용신청 후 받은 키). 없으면 available=False → 수집 현황에 '연결 예정'
원칙: 문자 내용은 공공 발송문(개인정보 없음). 판정에는 쓰지 않고 운영자 확인·안내용. 하루 호출 한도 안에서 1시간마다.
"""
from __future__ import annotations

import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ai.clova import env  # noqa: E402
from engine.collectlog import track  # noqa: E402

API = "https://www.safetydata.go.kr/V2/api/DSSP-IF-00247"
CACHE = ROOT / "data" / "disaster_msgs.json"
KST = timezone(timedelta(hours=9))
REGIONS = {"48310": "거제시", "48220": "통영시"}          # 운영 중인 재난 대상 시·군
KEEP_DAYS = 120
# 지원·신고에 관한 문자 — 운영자 화면에서 먼저 보여 줌
SUPPORT_WORDS = re.compile(r"피해\s?신고|피해\s?접수|신고\s?기간|지원금|재난지원|복구\s?지원|임시주거|대피소|이재민|감면|납부\s?기한|특별재난")


def _rows(resp) -> list[dict]:
    if isinstance(resp, list):
        out = []
        for x in resp:
            out += _rows(x)
        return out
    if isinstance(resp, dict):
        if "MSG_CN" in resp:
            return [resp]
        out = []
        for v in resp.values():
            if isinstance(v, (list, dict)):
                out += _rows(v)
        return out
    return []


def _dt(s) -> str | None:
    """'2026/08/16 07:12:00'·'20260816071200' 등 → ISO(초 단위)."""
    d = re.sub(r"\D", "", str(s or ""))
    if len(d) < 8:
        return None
    d = (d + "000000")[:14]
    try:
        return datetime(int(d[:4]), int(d[4:6]), int(d[6:8]), int(d[8:10]), int(d[10:12]), int(d[12:14])).isoformat()
    except ValueError:
        return None


def normalize(r: dict) -> dict | None:
    msg = (r.get("MSG_CN") or "").strip()
    rgn = (r.get("RCPTN_RGN_NM") or "").strip()
    codes = [c for c, name in REGIONS.items() if name in rgn or name in msg[:20]]
    if "경상남도 전체" in rgn or rgn.strip() in ("경상남도", "경남 전체"):
        codes = list(REGIONS)
    if not msg or not codes:
        return None
    return {"sn": str(r.get("SN") or r.get("MD101_SN") or ""), "at": _dt(r.get("CRT_DT") or r.get("REG_YMD")),
            "region": rgn, "sigungu_codes": codes, "step": r.get("EMRG_STEP_NM"), "kind": r.get("DST_SE_NM"),
            "text": msg[:400], "support": bool(SUPPORT_WORDS.search(msg))}


class DisasterMsgClient:
    def __init__(self, key: str | None = None):
        self.key = key if key is not None else env("DISASTER_MSG_KEY")

    def available(self) -> bool:
        return bool(self.key)

    @track("긴급재난문자 API", len)
    def fetch(self, since: date) -> list[dict]:
        out, page = [], 1
        while page <= 5:   # 경남 하루 수십 건 — 5쪽×1,000건이면 충분, 호출 한도 보호
            q = urllib.parse.urlencode({"serviceKey": self.key, "pageNo": page, "numOfRows": 1000, "returnType": "json",
                                        "crtDt": since.strftime("%Y%m%d"), "rgnNm": "경상남도"})
            with urllib.request.urlopen(f"{API}?{q}", timeout=30) as r:   # noqa: S310 — 고정 공공 API
                rows = _rows(json.loads(r.read().decode("utf-8")))
            out += rows
            if len(rows) < 1000:
                break
            page += 1
        return out


def load(now: datetime | None = None, client: DisasterMsgClient | None = None, min_gap_min: int = 55) -> dict:
    """최근 재난문자(거제·통영). 1시간에 한 번만 새로 받고, 실패하면 저장해 둔 것을 그대로."""
    now = now or datetime.now(KST)
    cached = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else None
    if cached and cached.get("fetched_at"):
        try:
            if now - datetime.fromisoformat(cached["fetched_at"]) < timedelta(minutes=min_gap_min):
                return cached
        except ValueError:
            pass
    client = client or DisasterMsgClient()
    if not client.available():
        return {"available": False, "messages": [], "message": "연결 예정 — 재난안전데이터공유플랫폼 「긴급재난문자」 이용 승인 뒤 수집"}
    try:
        rows = client.fetch((now - timedelta(days=7)).date())
    except Exception as e:  # noqa: BLE001
        return {**(cached or {"available": False, "messages": []}), "stale": True, "message": f"재난문자를 받지 못했어요 ({type(e).__name__})"}
    keep_from = (now - timedelta(days=KEEP_DAYS)).replace(tzinfo=None).isoformat()
    old = {m["sn"] or m["text"]: m for m in (cached or {}).get("messages", []) if (m.get("at") or "") >= keep_from}
    for r in rows:
        m = normalize(r)
        if m:
            old[m["sn"] or m["text"]] = m
    msgs = sorted(old.values(), key=lambda m: m.get("at") or "", reverse=True)
    c = {"available": True, "fetched_at": now.isoformat(timespec="seconds"), "messages": msgs,
         "source": "재난안전데이터공유플랫폼 「행정안전부_긴급재난문자」(DSSP-IF-00247)"}
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
    return c


def recent(data: dict, sigungu: str | None = None, support_only: bool = False, limit: int = 20) -> list[dict]:
    ms = [m for m in data.get("messages", []) if (not sigungu or sigungu in m["sigungu_codes"]) and (m["support"] or not support_only)]
    return ms[:limit]
