"""재난 대응 시작 신호 — 기상청 기상특보 조회서비스 (민관협력 지원 플랫폼 승인 2026-11-01, 공공데이터포털 15000415).

API: http://apis.data.go.kr/1360000/WthrWrnInfoService/getWthrWrnMsg (기상특보 통보문)
  - serviceKey(공공데이터포털 일반 인증키, Decoding), dataType=JSON, stnId(발표 관서), fromTmFc·toTmFc(YYYYMMDD)
  - 조회 범위는 오늘 기준 최근 6일까지 — 8월 호우 같은 과거 이력 대조에는 쓸 수 없음(11.1. 실호출로 확인)
쓰임: 거제·통영에 호우특보가 발효 중이면 운영자 화면에 표시하고, 운영자가 승인하면 해당 시·군 구독 주민에게
      '복구 전 촬영' 안내 문자를 먼저 보냄(기본은 미리보기).
원칙: 특보는 안내 시작 신호일 뿐 지원 대상 판정에는 쓰지 않는다. 키: .env KMA_KEY. 없으면 available False.
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ai.clova import env  # noqa: E402
from engine.collectlog import track  # noqa: E402

API = "http://apis.data.go.kr/1360000/WthrWrnInfoService/getWthrWrnMsg"
STATIONS = ("159",)                 # 부산지방기상청 — 부산·울산·경남 특보 발표 관서
TARGET = {"48310": "거제", "48220": "통영"}
KINDS = ("호우경보", "호우주의보", "태풍경보", "태풍주의보")   # 침수 피해로 이어지는 특보만
KST = timezone(timedelta(hours=9))
TTL = 600                           # 10분 캐시 — 하루 호출 한도(개발계정 10,000건) 안에서 충분
_CACHE: dict = {"at": 0.0, "data": None}


def _items(resp) -> list[dict]:
    """응답 래퍼(response.body.items.item) 어디에 있든 통보문 목록을 찾는다."""
    if isinstance(resp, list):
        out = []
        for x in resp:
            out += _items(x)
        return out
    if isinstance(resp, dict):
        if "tmFc" in resp and ("t1" in resp or "t6" in resp or "title" in resp):
            return [resp]
        out = []
        for v in resp.values():
            if isinstance(v, (list, dict)):
                out += _items(v)
        return out
    return []


def _result_code(resp) -> str | None:
    try:
        return str(resp["response"]["header"]["resultCode"])
    except (KeyError, TypeError):
        return None


def _tm(v) -> datetime | None:
    s = re.sub(r"\D", "", str(v or ""))
    return datetime.strptime(s[:12], "%Y%m%d%H%M") if len(s) >= 12 else None


def active_from_status(text: str) -> list[dict]:
    """특보발효현황(t6) 문장 → 대상 시·군에 발효 중인 침수 관련 특보.

    예: 'o 호우주의보 : 경상남도(거제, 통영, 고성), 부산' → [{'sigungu':'48310','kind':'호우주의보'}, …]
    한 줄에 특보 종류와 구역이 함께 있고, 구역은 괄호 안에 시·군 이름으로 나열된다."""
    out = []
    for line in re.split(r"[\r\n]+|(?=\so\s)", text or ""):
        m = re.search(r"(" + "|".join(KINDS) + r")\s*:\s*(.+)", line)
        if not m:
            continue
        kind, area = m.group(1), m.group(2)
        for code, name in TARGET.items():
            # '경상남도(…거제…)' 처럼 경남 괄호 안에 있거나, 시·군 이름이 단독으로 나올 때
            in_gn = any(name in grp for grp in re.findall(r"경상남도\s*\(([^)]*)\)", area))
            alone = re.search(rf"(?<![가-힣]){name}(?:시)?(?![가-힣])", re.sub(r"\([^)]*\)", "", area))
            if in_gn or alone:
                out.append({"sigungu": code, "name": name, "kind": kind})
    seen, uniq = set(), []
    for a in out:
        k = (a["sigungu"], a["kind"])
        if k not in seen:
            seen.add(k)
            uniq.append(a)
    return uniq


def summarize(items: list[dict]) -> dict:
    """통보문 목록 → 최신 발효 현황 + 대상 시·군 관련 발표 이력."""
    items = sorted(items, key=lambda x: str(x.get("tmFc", "")))
    latest = items[-1] if items else None
    active = active_from_status(str(latest.get("t6") or "")) if latest else []
    history = []
    for it in items:
        title, zone = str(it.get("t1") or it.get("title") or ""), str(it.get("t2") or "")
        if not any(k[:2] in title for k in KINDS):
            continue
        hit = [n for n in TARGET.values() if n in zone or n in title]
        if hit:
            t = _tm(it.get("tmFc"))
            history.append({"at": t.isoformat(timespec="minutes") if t else None, "title": title.strip()[:120], "areas": hit})
    t = _tm(latest.get("tmFc")) if latest else None
    return {"active": active, "latest_at": t.isoformat(timespec="minutes") if t else None,
            "history": history[-10:], "count": len(items)}


class KmaClient:
    def __init__(self, key: str | None = None):
        # 빈 문자열("")은 '키 없음' — 환경설정 키로 대체하지 않음(테스트에서 외부 호출 방지)
        self.key = key if key is not None else env("KMA_KEY")

    def available(self) -> bool:
        return bool(self.key)

    @track("기상특보 API", len)
    def messages(self, stn: str, start: date, end: date) -> list[dict]:
        q = urllib.parse.urlencode({"serviceKey": self.key, "pageNo": 1, "numOfRows": 100, "dataType": "JSON",
                                    "stnId": stn, "fromTmFc": start.strftime("%Y%m%d"), "toTmFc": end.strftime("%Y%m%d")})
        with urllib.request.urlopen(f"{API}?{q}", timeout=15) as r:
            resp = json.loads(r.read().decode("utf-8"))
        code = _result_code(resp)
        if code not in (None, "00", "03"):     # 03: 데이터 없음(특보가 없던 기간)
            raise RuntimeError(f"기상특보 응답 오류: {code}")
        return _items(resp)


def load(client: KmaClient | None = None, today: date | None = None, force: bool = False) -> dict:
    """최근 3일 통보문으로 현재 발효 특보를 판단 → {available, active, history, …}. 10분 캐시."""
    client = client or KmaClient()
    if not client.available():
        return {"available": False, "active": [], "history": [],
                "message": "기상특보 연동 대기 — 공공데이터포털 인증키(KMA_KEY) 설정 후 표시돼요"}
    if not force and _CACHE["data"] and time.time() - _CACHE["at"] < TTL:
        return _CACHE["data"]
    today = today or datetime.now(KST).date()
    try:
        items = []
        for stn in STATIONS:
            items += client.messages(stn, today - timedelta(days=2), today)
    except Exception as e:  # noqa: BLE001
        if _CACHE["data"]:
            return {**_CACHE["data"], "stale": True}
        return {"available": False, "active": [], "history": [], "message": f"기상특보를 불러오지 못했어요 ({type(e).__name__})"}
    data = {"available": True, "source": "기상청 기상특보 조회서비스(민관협력 지원 플랫폼 승인)",
            "checked_at": datetime.now(KST).isoformat(timespec="minutes"), **summarize(items)}
    _CACHE.update(at=time.time(), data=data)
    return data


def prealert_text(names: list[str]) -> str:
    """호우특보 발효 시 먼저 보내는 '복구 전 촬영' 안내 — 지원 금액·대상은 말하지 않음(판정은 피해 신고 후)."""
    where = "·".join(names) or "우리 지역"
    return (f"[재난지원 내비게이터] {where}에 호우특보가 발효 중이에요. 피해가 생기면 치우기 전에 "
            "수위선·파손 부위·가재도구 사진부터 찍어 두세요(피해 신고 증빙). 안전이 먼저예요.")


if __name__ == "__main__":
    d = load(force=True)
    print(json.dumps(d, ensure_ascii=False, indent=1)[:2000])
