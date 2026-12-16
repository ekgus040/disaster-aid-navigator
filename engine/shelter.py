"""피해 직후 기능 — 우리 동네 이재민 임시주거시설.

데이터: 「행정안전부_이재민 임시주거시설」 — 공공데이터포털(15139148, LINK형) → 재난안전데이터공유플랫폼
        https://www.safetydata.go.kr/V2/api/DSSP-IF-10945  (민관협력 지원 플랫폼에서도 사용 승인 2026-10-25)
요청: serviceKey, pageNo, numOfRows, returnType=json, startLot·endLot·startLat·endLat(경위도 범위)
      → 거제·통영을 감싸는 범위만 받아 시군구 코드로 다시 거르고 하루 한 번 캐시
응답: ARCD(지역코드), ACMDFCLTY_SE_CD(시설구분), VT_ACMDFCLTY_NM(시설명), DTL_ADRES·RN_DTL_ADRES(주소),
      VT_ACMD_PSBL_NMPR(수용 가능 인원), FCLTY_AR(면적), BDONG_CD·HDONG_CD, LO(경도)·LA(위도)
키: .env SHELTER_KEY (재난안전데이터공유플랫폼 이 데이터 이용신청 서비스키). 없으면 SAFETYDATA_KEY.
원칙: 임시주거시설은 '머물 곳' 안내용. 지원 대상 판정에는 쓰지 않는다. 실제 개방 여부는 시·군 안내를 따른다.
"""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ai.clova import env  # noqa: E402
from engine.riskzone import _admin_emd, _num  # noqa: E402
from engine.collectlog import track  # noqa: E402

API = "https://www.safetydata.go.kr/V2/api/DSSP-IF-10945"
CACHE = ROOT / "data" / "shelters.json"
TARGET = {"48310": "거제시", "48220": "통영시"}
BBOX = {"startLot": "128.15", "endLot": "128.80", "startLat": "34.55", "endLat": "35.10"}   # 거제·통영 포함 범위
KIND = {"001": "학교", "002": "마을회관", "003": "경로당", "007": "기타시설", "015": "교육·연수 숙박시설",
        "016": "병원급 의료시설", "017": "종교시설", "018": "공공시설", "019": "민간숙박시설"}
SOURCE = "재난안전데이터공유플랫폼 「행정안전부_이재민 임시주거시설」"


def _g(row: dict, *keys):
    for k in keys:
        for kk in (k, k.lower()):
            v = row.get(kk)
            if v not in (None, ""):
                return v
    return None


def _rows(resp) -> list[dict]:
    """응답 어디에 있든 시설 레코드(VT_ACMDFCLTY_NM 포함) 목록을 찾는다 (V2 응답 래퍼 차이 대응)."""
    if isinstance(resp, list):
        out = []
        for x in resp:
            out += _rows(x)
        return out
    if isinstance(resp, dict):
        if "VT_ACMDFCLTY_NM" in resp or "vt_acmdfclty_nm" in resp:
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
            if isinstance(v, (dict, list)):
                t = _total(v)
                if t is not None:
                    return t
    if isinstance(resp, list):
        for x in resp:
            t = _total(x)
            if t is not None:
                return t
    return None


def _xml_to_obj(text: str) -> dict:
    root = ET.fromstring(text)
    items = [{c.tag: (c.text or "").strip() for c in it} for tag in ("row", "item") for it in root.iter(tag)]
    tc = root.find(".//totalCount")
    return {"items": items, "totalCount": int(tc.text) if tc is not None and (tc.text or "").isdigit() else None}


def normalize(row: dict) -> dict | None:
    code = str(_g(row, "ARCD", "BDONG_CD", "HDONG_CD") or "")
    sig = code[:5] if code[:5] in TARGET else None
    if not sig:                                   # 코드가 없으면 시군구명으로
        name = str(_g(row, "SGG_NM") or "")
        sig = next((c for c, n in TARGET.items() if n == name), None)
    if not sig:
        return None
    addr = str(_g(row, "RN_DTL_ADRES", "DTL_ADRES") or "").strip()
    legal = str(_g(row, "DTL_ADRES") or "").strip()
    kind = _g(row, "ACMDFCLTY_SE_NM") or KIND.get(str(_g(row, "ACMDFCLTY_SE_CD") or ""), None)
    return {"name": _g(row, "VT_ACMDFCLTY_NM"), "kind": kind, "sigungu_code": sig,
            "emd": _admin_emd(sig, legal + " " + addr), "address": addr or legal or None,
            "capacity": _num(_g(row, "VT_ACMD_PSBL_NMPR")), "area_m2": _num(_g(row, "FCLTY_AR")),
            "lat": _num(_g(row, "LA", "YCORD")), "lon": _num(_g(row, "LO", "XCORD")),
            "tel": _g(row, "MNGPS_TELNO")}


class ShelterClient:
    def __init__(self, key: str | None = None, url: str | None = None):
        self.key = key if key is not None else (env("SHELTER_KEY") or env("SAFETYDATA_KEY"))
        self.url = url or env("SHELTER_API_URL") or API

    def available(self) -> bool:
        return bool(self.key)

    def page(self, no: int, size: int = 1000):
        q = urllib.parse.urlencode({"serviceKey": self.key, "pageNo": no, "numOfRows": size, "returnType": "json", **BBOX}, safe="%")
        with urllib.request.urlopen(f"{self.url}?{q}", timeout=30) as r:
            text = r.read().decode("utf-8")
        return json.loads(text) if text.lstrip().startswith(("{", "[")) else _xml_to_obj(text)

    @track("임시주거시설 API", len)
    def fetch_all(self, max_pages: int = 20) -> list[dict]:
        out, no, total = [], 1, None
        while no <= max_pages:
            resp = self.page(no)
            rows = _rows(resp)
            total = total or _total(resp)
            out += [s for s in (normalize(r) for r in rows) if s]
            if not rows or (total and no * 1000 >= total):
                break
            no += 1
        return out


def load(today: date | None = None, client: ShelterClient | None = None) -> dict:
    today = today or datetime.now(timezone(timedelta(hours=9))).date()   # 한국 날짜로 하루 1회 갱신
    if CACHE.exists():
        c = json.loads(CACHE.read_text(encoding="utf-8"))
        if c.get("updated") == today.isoformat():
            return c
    client = client or ShelterClient()
    if not client.available():
        return {"available": False, "updated": None, "shelters": [],
                "message": "데이터 연동 대기 — 서비스키 등록 후 표시돼요"}
    try:
        shelters = client.fetch_all()
    except Exception as e:  # noqa: BLE001
        if CACHE.exists():
            return {**json.loads(CACHE.read_text(encoding="utf-8")), "stale": True}
        return {"available": False, "updated": None, "shelters": [], "message": f"임시주거시설 정보를 불러오지 못했어요 ({type(e).__name__})"}
    if not shelters:  # 키 미등록·IP 불허 같은 오류 응답도 0건으로 오므로 캐시하지 않고 '불러오지 못함'으로 표시
        if CACHE.exists():
            return {**json.loads(CACHE.read_text(encoding="utf-8")), "stale": True}
        return {"available": False, "updated": None, "shelters": [], "message": "임시주거시설 데이터를 받지 못했어요 (응답 0건 — 서비스키·이용 승인 확인)"}
    c = {"available": True, "updated": today.isoformat(), "fetched_at": datetime.now().isoformat(timespec="seconds"),
         "source": SOURCE, "shelters": shelters}
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
    return c


# 배로만 갈 수 있는 섬 읍·면 — 육지 주민에게 시 전체 목록을 보여 줄 때는 빼고, 그 섬 주민에게만 보여 줌
# (11.20. 실서버 점검: 광도면 주민에게 사량중학교가 나오던 문제)
ISLAND_EMD = {"48220": {"욕지면", "한산면", "사량면"}}
# 11.26. 실서버 재확인: 실제 응답은 주소가 비어 emd가 None → 위 이름 목록만으로는 섬 시설이 걸러지지 않음.
# 주소가 없을 때는 좌표로 섬 면을 정한다 (위도 최소·최대, 경도 최소·최대 — 육지·미륵도(산양읍)와 겹치지 않게 잡음).
ISLAND_BOX = {"48220": {"사량면": (34.80, 34.90, 128.15, 128.27),
                        "욕지면": (34.55, 34.68, 128.18, 128.36),
                        "한산면": (34.68, 34.81, 128.445, 128.60)}}


def _emd_of(s: dict) -> str | None:
    """시설의 읍·면·동 — 주소로 못 정했으면 섬 좌표 범위로(섬만)."""
    if s.get("emd"):
        return s["emd"]
    lat, lon = s.get("lat"), s.get("lon")
    if lat is None or lon is None:
        return None
    for emd, (a, b, c, d) in ISLAND_BOX.get(s.get("sigungu_code"), {}).items():
        if a <= lat <= b and c <= lon <= d:
            return emd
    return None


def for_area(data: dict, sigungu: str, emd: str | None = None, limit: int = 5) -> dict:
    """같은 읍면동 시설 우선(주거능력 큰 순), 없으면 시 전체에서 주거능력 큰 순(육지 주민에게는 섬 시설 제외)."""
    ss = [s for s in data.get("shelters", []) if s["sigungu_code"] == sigungu]
    cap = lambda s: -(s.get("capacity") or 0)  # noqa: E731
    mine = sorted([s for s in ss if emd and _emd_of(s) == emd], key=cap)
    islands = ISLAND_EMD.get(sigungu, set())
    reach = [s for s in ss if _emd_of(s) not in islands] if emd not in islands else ss
    pick = mine[:limit] if mine else sorted(reach, key=cap)[:limit]
    return {"available": data.get("available", False), "updated": data.get("updated"), "message": data.get("message"),
            "source": data.get("source"), "in_emd": len(mine), "in_sigungu": len(ss),
            "capacity_sigungu": sum(s.get("capacity") or 0 for s in ss), "scope": "emd" if mine else "sigungu",
            "shelters": pick}


if __name__ == "__main__":
    d = load()
    print(d.get("message") or f"{len(d['shelters'])}곳 (갱신 {d['updated']})")
    for sig, name in TARGET.items():
        a = for_area(d, sig)
        print(name, a["in_sigungu"], "곳, 주거능력", a["capacity_sigungu"], "명")
