"""평시 기능 — 우리 동네 자연재해위험개선지구 (재난안전데이터공유플랫폼 「행정안전부_지역_재해위험지구」).

API: https://www.safetydata.go.kr/V2/api/DSSP-IF-00058 (serviceKey, pageNo, numOfRows, returnType)
  - 지역 필터 파라미터가 없어 전국 목록을 페이지로 받아 대상 시군구만 남기고 하루 한 번 캐시
  - 하루 호출 한도 1,000건, 허용 IP는 서비스 서버만 등록
키: .env SAFETYDATA_KEY. 없으면 available=False → 화면에 '데이터 연동 대기'로 표시
원칙: 위험지구 정보는 평시 안내용. 지원 대상 판정에는 쓰지 않는다. 해제된 지구는 제외.
"""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ai.clova import env  # noqa: E402
from engine.collectlog import track  # noqa: E402

API = "https://www.safetydata.go.kr/V2/api/DSSP-IF-00058"
CACHE = ROOT / "data" / "riskzones.json"
TARGET = ("48310", "48220")       # 이번 재난 대상 시군구(거제·통영)
ADMIN = json.loads((ROOT / "kb" / "admin_dong.json").read_text(encoding="utf-8"))
AREAS = {e["id"]: e for e in json.loads((ROOT / "kb" / "events.json").read_text(encoding="utf-8"))["events"]}
ADMIN_NAMES = {sig: set(a["emd"]) for ev in AREAS.values() for sig, a in ev["areas"].items()}
SCHEMA = 2  # 2: 법정동코드로 읍면동 분류(10.30.) — 이전 캐시는 같은 날이라도 다시 받음
LEGAL = json.loads((ROOT / "kb" / "legal_code.json").read_text(encoding="utf-8"))["codes"]


def _rows(resp) -> list[dict]:
    """응답 JSON 어디에 있든 재해위험지구 레코드 목록을 찾는다 (V2 응답 래퍼 차이 대응)."""
    if isinstance(resp, list):
        if resp and isinstance(resp[0], dict) and "DST_RSK_DSTRCT_NM" in resp[0]:
            return resp
        out = []
        for x in resp:
            out += _rows(x)
        return out
    if isinstance(resp, dict):
        if "DST_RSK_DSTRCT_NM" in resp:
            return [resp]
        out = []
        for v in resp.values():
            if isinstance(v, (list, dict)):
                out += _rows(v)
        return out
    return []


def _total(resp) -> int | None:
    if isinstance(resp, dict):
        for k, v in resp.items():
            if k.lower() in ("totalcount", "total_count") and str(v).isdigit():
                return int(v)
            if isinstance(v, dict):
                t = _total(v)
                if t is not None:
                    return t
    return None


def _ymd(s) -> str | None:
    s = str(s or "").strip()
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) >= 8 and s[:8].isdigit() else None


def _num(s):
    try:
        f = float(s)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return None


def _admin_emd(sigungu: str, text: str) -> str | None:
    """주소 문자열 속 법정동·읍면 이름 → 행정동(선포 단위). 못 찾으면 None."""
    table = ADMIN.get(sigungu, {}).get("legal_to_admin", {})
    for legal, admin in sorted(table.items(), key=lambda kv: -len(kv[0])):
        if legal in text:
            return admin
    words = text.replace(",", " ").split()
    for word in words:                      # 법정동 이름이 행정동 이름과 같은 경우(예: 거제 고현동)
        if word in ADMIN_NAMES.get(sigungu, set()):
            return word
    for word in words:
        if word.endswith(("읍", "면")) and len(word) >= 2:
            return word
    return None


def _code_emd(code: str) -> tuple[str | None, str | None, list[str]]:
    """법정동코드(10자리) → (행정동, 법정동·리 이름, 후보). 행정동이 갈리는 법정동이면 행정동 None·후보 2개."""
    c = LEGAL.get(code) or LEGAL.get(code[:8] + "00")
    if not c:
        return None, None, []
    return (c["admin"][0] if len(c["admin"]) == 1 else None), c["name"], c["admin"]


def _addr(row: dict) -> str:
    parts = [str(row.get(k) or "").strip() for k in ("DST_RSK_DSTRCT_HONU", "DADDR", "RONA_DADDR")]
    return " ".join(p for p in parts if p and p not in (".", "None") and not p.startswith("[지점번호")).strip()


def normalize(row: dict) -> dict | None:
    """API 레코드 → 화면용. 대상 시군구가 아니거나 해제된 지구면 None.

    실데이터(10.30.)는 주소 칸이 대부분 비어 있어 법정동코드(STDG_CD)를 먼저 쓰고, 주소는 보조로만 쓴다."""
    code = str(row.get("STDG_CD") or row.get("DST_RSK_DSTRCT_RGN_CD") or "")
    sig = code[:5]
    if sig not in TARGET:
        return None
    if _ymd(row.get("RMV_YMD")):
        return None
    addr = _addr(row)
    emd, legal, cands = _code_emd(code)
    if not emd and len(cands) < 2:
        emd = _admin_emd(sig, addr)
    return {"id": row.get("DST_RSK_DSTRCT_MNG_NO") or row.get("DST_RSK_DSTRCTCD"),
            "name": row.get("DST_RSK_DSTRCT_NM"), "sigungu_code": sig, "code": code or None,
            "emd": emd, "legal": legal, "emd_candidates": cands if len(cands) > 1 else [],
            "address": addr or None,
            "grade": row.get("DST_RSK_DSTRCT_GRD_CD"), "type": row.get("DST_RSK_DSTRCT_TYPE_CD"),
            "designated": _ymd(row.get("DSGN_YMD")), "reason": (row.get("DSGN_RSN") or "").strip()[:300] or None,
            "risk": (row.get("RSK_FACTR_CN") or "").strip()[:300] or None,
            "rain_day_mm": _num(row.get("DAM_DAY_RNFL")), "households": _num(row.get("HAB_NOHO")),
            "residents": _num(row.get("HAB_NOPE_CNT"))}


class RiskZoneClient:
    def __init__(self, key: str | None = None):
        # 빈 문자열("")을 넘기면 '키 없음'으로 취급 — 환경설정 키로 대체하지 않음(테스트·키 회수 시 외부 호출 방지)
        self.key = key if key is not None else env("SAFETYDATA_KEY")

    def available(self) -> bool:
        return bool(self.key)

    def page(self, no: int, size: int = 1000) -> dict:
        q = urllib.parse.urlencode({"serviceKey": self.key, "pageNo": no, "numOfRows": size, "returnType": "json"})
        with urllib.request.urlopen(f"{API}?{q}", timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    @track("재해위험지구 API", len)
    def fetch_all(self, max_pages: int = 30) -> list[dict]:
        out, no, total = [], 1, None
        while no <= max_pages:
            resp = self.page(no)
            rows = _rows(resp)
            total = total or _total(resp)
            out += [z for z in (normalize(r) for r in rows) if z]
            if not rows or (total and no * 1000 >= total):
                break
            no += 1
        return out


def load(today: date | None = None, client: RiskZoneClient | None = None) -> dict:
    """캐시(하루 1회 갱신) → {available, updated, zones}. 키 없으면 available False."""
    today = today or datetime.now(timezone(timedelta(hours=9))).date()   # 한국 날짜로 하루 1회 갱신
    if CACHE.exists():
        c = json.loads(CACHE.read_text(encoding="utf-8"))
        if c.get("updated") == today.isoformat() and c.get("schema") == SCHEMA:
            return c
    client = client or RiskZoneClient()
    if not client.available():
        return {"available": False, "updated": None, "zones": [],
                "message": "데이터 연동 대기 — 재난안전데이터공유플랫폼 이용 승인 후 표시돼요"}
    try:
        zones = client.fetch_all()
    except Exception as e:  # noqa: BLE001
        if CACHE.exists():
            return {**json.loads(CACHE.read_text(encoding="utf-8")), "stale": True}
        return {"available": False, "updated": None, "zones": [], "message": f"재해위험지구 데이터를 불러오지 못했어요 ({type(e).__name__})"}
    if not zones:  # 키 미등록·IP 불허 같은 오류 응답도 0건으로 오므로 캐시하지 않고 '불러오지 못함'으로 표시
        if CACHE.exists():
            return {**json.loads(CACHE.read_text(encoding="utf-8")), "stale": True}
        return {"available": False, "updated": None, "zones": [], "message": "재해위험지구 데이터를 받지 못했어요 (응답 0건 — 서비스키·이용 승인 확인)"}
    c = {"available": True, "schema": SCHEMA, "updated": today.isoformat(), "fetched_at": datetime.now().isoformat(timespec="seconds"),
         "source": "재난안전데이터공유플랫폼 「행정안전부_지역_재해위험지구」", "zones": zones}
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
    return c


def for_area(data: dict, sigungu: str, emd: str | None = None) -> dict:
    zs = [z for z in data.get("zones", []) if z["sigungu_code"] == sigungu]
    mine = [z for z in zs if emd and (z["emd"] == emd or emd in z.get("emd_candidates", []))]
    return {"available": data.get("available", False), "updated": data.get("updated"),
            "message": data.get("message"), "source": data.get("source"),
            "in_emd": mine, "in_sigungu": len(zs), "unassigned": sum(1 for z in zs if not z["emd"] and not z.get("emd_candidates")),
            "by_emd": {e: sum(1 for z in zs if z["emd"] == e) for e in sorted({z["emd"] for z in zs if z["emd"]})}}


if __name__ == "__main__":
    d = load()
    print(d.get("message") or f"{len(d['zones'])}곳 (갱신 {d['updated']})")
    for sig in TARGET:
        a = for_area(d, sig)
        print(sig, a["in_sigungu"], a["by_emd"])
