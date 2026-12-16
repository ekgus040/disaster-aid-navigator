"""민관협력 지원 플랫폼 위기 데이터 — NIA 「위기 관련(침수 위험지역) 시공간 데이터」 연동.

데이터: 홍수경보 발령·해제(fldfct), 댐 방류(dam) 이벤트 + 지점 좌표 + 영향범위(Polygon) + 시작·종료 시각.
쓰임: ① 사진 점검 — 촬영 지점·시각이 홍수경보 영향범위·기간 안인지 교차 확인
     ② 운영자 화면 — 재난 기간 중 대상 시·군의 홍수경보·댐 방류 이력
원칙: 위기 데이터는 '보조 확인'이다. 지원 대상 판정에는 쓰지 않는다.
접속: .env CRISIS_API_URL, CRISIS_API_KEY (플랫폼 사용 신청 승인 2026-10-21, 서비스 키·허용 IP는 사무국 발급)
응답 형식은 플랫폼 데이터 상세 페이지의 출력결과(Response Element) 명세를 따른다.
"""
from __future__ import annotations

import json
import re
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.collectlog import track  # noqa: E402 — 데이터 수집 기록(11.18.)

CLSF = {"fldfct": "홍수경보", "dam": "댐 방류"}
INFO = {"fldwrnisu": "홍수경보 발령", "fldwrnrmv": "홍수경보 해제", "damflow": "댐방류 경보"}


@dataclass
class CrisisEvent:
    event_id: str
    kind: str                 # 홍수경보 / 댐 방류
    info: str                 # 발령 / 해제 / 댐방류 경보
    name: str                 # 하천지점명·댐 이름
    point: tuple | None       # (위도, 경도)
    area: list = field(default_factory=list)   # [(위도, 경도), ...] 영향범위
    start: datetime | None = None
    end: datetime | None = None


def _dt(s) -> datetime | None:
    s = re.sub(r"\D", "", str(s or ""))
    return datetime.strptime(s[:12], "%Y%m%d%H%M") if len(s) >= 12 else None


def _pairs(s) -> list[tuple]:
    """'위도,경도' 또는 '경도 위도' 등 어떤 표기든 숫자쌍을 (위도, 경도)로. 한국 범위로 순서를 판별."""
    nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", str(s or ""))]
    out = []
    for a, b in zip(nums[0::2], nums[1::2]):
        if 33 <= a <= 39 and 124 <= b <= 132:
            out.append((a, b))
        elif 33 <= b <= 39 and 124 <= a <= 132:
            out.append((b, a))
    return out


def parse(resp: dict) -> list[CrisisEvent]:
    if str(resp.get("code")) not in ("000", "0", "SUCCESS"):
        raise RuntimeError(f"위기 데이터 응답 오류: {resp.get('code')} {resp.get('message')}")
    out = []
    for d in resp.get("data") or []:
        contents = d.get("content") or []
        contents = contents if isinstance(contents, list) else [contents]
        for c in contents:
            p = _pairs(c.get("coodinate") or c.get("coordinate"))
            out.append(CrisisEvent(
                event_id=str(d.get("eventId")), kind=CLSF.get(d.get("dataClsf"), str(d.get("dataClsf"))),
                info=INFO.get(c.get("contentInfo"), str(c.get("contentInfo"))), name=str(c.get("contentName") or ""),
                point=p[0] if p else None, area=_pairs(c.get("affectArea")),
                start=_dt(c.get("contentStartDt")), end=_dt(c.get("contentEndDt"))))
    return out


def _in_poly(pt: tuple, poly: list[tuple]) -> bool:
    if len(poly) < 3:
        return False
    y, x = pt
    inside = False
    for (y1, x1), (y2, x2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def in_bbox(pt: tuple, bbox: tuple) -> bool:
    return bbox[0] <= pt[0] <= bbox[1] and bbox[2] <= pt[1] <= bbox[3]


def events_for(events: list[CrisisEvent], bbox: tuple, start: datetime, end: datetime) -> list[CrisisEvent]:
    """시·군 범위·기간에 걸친 이벤트 (운영자 화면)."""
    def overlaps(e):
        s, t = e.start or e.end, e.end or e.start
        return s is not None and s <= end and t >= start
    def touches(e):
        pts = ([e.point] if e.point else []) + e.area
        return any(in_bbox(p, bbox) for p in pts)
    return [e for e in events if overlaps(e) and touches(e)]


def photo_match(events: list[CrisisEvent], pt: tuple, taken: datetime, slack_hours: int = 72) -> list[CrisisEvent]:
    """촬영 지점이 영향범위 안이고, 촬영 시각이 경보 시작 이후(해제 후 slack 이내)인 이벤트."""
    hits = []
    for e in events:
        if e.info == "홍수경보 해제" or not e.area or not _in_poly(pt, e.area):
            continue
        if e.start and taken >= e.start and (e.end is None or (taken - e.end).total_seconds() <= slack_hours * 3600):
            hits.append(e)
    return hits


class CrisisClient:
    """플랫폼 위기 데이터 API. 서비스 키·허용 IP는 사무국 발급 — 없으면 available() False."""

    def __init__(self):
        from ai.clova import env
        self.url, self.key = env("CRISIS_API_URL"), env("CRISIS_API_KEY")

    def available(self) -> bool:
        return bool(self.url and self.key)

    @track("위기 데이터 API(민관협력 플랫폼)", len)
    def fetch(self, **params) -> list[CrisisEvent]:
        q = urllib.parse.urlencode({"serviceKey": self.key, **params})
        with urllib.request.urlopen(f"{self.url}?{q}", timeout=20) as r:
            return parse(json.loads(r.read().decode("utf-8")))
