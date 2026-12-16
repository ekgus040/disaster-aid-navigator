"""재난지원 내비게이터 — API 서버 + 모바일 웹 (MVP 시연용)

실행:  pip install -r requirements.txt
       uvicorn app.server:app --reload      (mvp 폴더에서)
       → http://localhost:8000

판정은 engine/(규칙 엔진)만 사용한다. 이 서버는 입력을 받아 엔진 결과를 묶어 돌려줄 뿐이다.
"""
from __future__ import annotations

import json
from collections import Counter
import os
import sys
import time
import unicodedata
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))
import address  # noqa: E402
from guide import guide  # noqa: E402
from match import Profile, changes, compare, deadline, limits_for, load_kb, match, plan, timeline, today_kst, zone_info, crisis_of, zone_words  # noqa: E402

sys.path.insert(0, str(ROOT))
import base64  # noqa: E402
import tempfile  # noqa: E402

from fastapi import Header  # noqa: E402

from ai import explain as ai_explain  # noqa: E402
from ai import intake as ai_intake  # noqa: E402
from ai import notice as ai_notice  # noqa: E402
from ai import declaration as ai_declaration  # noqa: E402
from ai import photo as ai_photo  # noqa: E402
from ai import rag as ai_rag  # noqa: E402
from ai import photo_intake as ai_photo_intake  # noqa: E402
from ai import hwpx as ai_hwpx  # noqa: E402
from engine import collectlog  # noqa: E402
from ai.clova import ClovaOCR, ClovaSpeech, ClovaStudio, Sens, env  # noqa: E402
from app import insight, layer2, push, reports, store, usertest, watch  # noqa: E402
from engine.crisis import CrisisClient  # noqa: E402
from engine import riskzone  # noqa: E402
from engine import shelter  # noqa: E402
from engine import weather_alert  # noqa: E402
from engine import disaster_msg  # noqa: E402 — 긴급재난문자(11.21.)
from engine import opendata  # noqa: E402 — 공공서비스·이재민 통계·침수흔적도·재해구호 상황보고(11.21.)

_CRISIS = {"events": None, "at": 0.0}
CRISIS_TTL = 3600  # 홍수경보·댐 방류 데이터는 1시간마다 다시 받음


def crisis_events():
    """플랫폼 위기 데이터(홍수경보·댐 방류). 키 없거나 오류면 None → 사진 점검에서 교차 확인 생략."""
    c = CrisisClient()
    if not c.available():
        return None
    if _CRISIS["events"] is None or time.time() - _CRISIS["at"] > CRISIS_TTL:
        try:
            _CRISIS["events"], _CRISIS["at"] = c.fetch(), time.time()
        except Exception:  # noqa: BLE001
            return None
    return _CRISIS["events"]

EVENT = "EV-2026-08-GN-RAIN"
ADMIN_DONG = json.loads((ROOT / "kb" / "admin_dong.json").read_text(encoding="utf-8"))
app = FastAPI(title="재난지원 내비게이터 API", version="0.3")
# 11.18. 주민 화면(index.html 약 190KB)을 압축해 보냄 — 오래된 휴대폰·약한 데이터에서 첫 화면이 늦게 뜨던 것(약 4분의 1로)
from fastapi.middleware.gzip import GZipMiddleware  # noqa: E402
app.add_middleware(GZipMiddleware, minimum_size=1024)


# ── 요청 수 제한(11.13.) — 유료 AI(CLOVA)를 부르는 API·DB에 쓰는 공개 API를 IP별로 제한(자동 요청·통계 왜곡 방지)
# 판정 API(/api/analyze, /api/v1/eligibility)와 화면은 제한하지 않음. 서버 재시작 시 초기화(메모리).
import threading as _th
import time as _time
from collections import deque as _deque

from fastapi import Request
from fastapi.responses import JSONResponse

RATE_GROUPS = {   # 경로 → (묶음, 허용 횟수, 초)
    # 11.18. 실사용 테스트: 같은 와이파이(같은 IP)에서 여러 명이 동시에 쓰면 AI 20회/10분이 금방 차서 모두 막힘 → 넉넉히
    "/api/explain": ("ai", 80, 600), "/api/intake": ("ai", 80, 600), "/api/photo/check": ("ai", 80, 600),
    "/api/ask": ("ask", 80, 600), "/api/stt": ("ai", 80, 600), "/api/photo/intake": ("ai", 80, 600),
    "/api/feedback": ("write", 10, 600), "/api/subscribe": ("write", 10, 600), "/api/report": ("write", 10, 600),
    "/api/push/subscribe": ("write", 10, 600),
    "/api/ut/event": ("ut", 2000, 600),   # 실사용 테스트 기록 — 같은 와이파이 여러 명 기준으로 넉넉히(11.18.)
    "/mcp": ("mcp", 300, 600),   # AI 에이전트 연계(MCP) — 에이전트 한 번 대화에 여러 번 부름(11.18.)
}
_RATE: dict = {}
_RATE_LOCK = _th.Lock()


def _client_ip(request: Request) -> str:
    ip = request.client.host if request.client else "?"
    xff = request.headers.get("x-forwarded-for", "")
    return xff.split(",")[0].strip() if ip in ("127.0.0.1", "::1") and xff else ip   # Caddy 뒤


def rate_reset():
    with _RATE_LOCK:
        _RATE.clear()


@app.middleware("http")
async def _rate_limit(request: Request, call_next):
    g = RATE_GROUPS.get(request.url.path) if request.method == "POST" else None
    ip = _client_ip(request)
    if g and (ip != "testclient" or env("RATE_LIMIT_TEST") == "1"):   # 테스트 클라이언트는 제한 시험 때만
        name, limit, window = g
        now = _time.monotonic()
        with _RATE_LOCK:
            q = _RATE.setdefault((ip, name), _deque())
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                wait = int(window - (now - q[0])) + 1
                return JSONResponse({"detail": "요청이 너무 많아요. 잠시 뒤 다시 시도해 주세요"}, status_code=429,
                                    headers={"Retry-After": str(wait)})
            q.append(now)
            if len(_RATE) > 20000:   # 메모리 보호
                _RATE.clear()
    return await call_next(request)


def _purge():
    """보관 기한(마지막 신청 기한 + 90일)이 지난 구독자 정보 삭제 — 서버 시작·알림 신청·운영 작업 때마다 실행."""
    try:
        return store.purge_expired(today_kst())
    except Exception:  # noqa: BLE001
        return 0


def _llm_or_none():
    llm = ClovaStudio()
    return llm if llm.available() else None


def _kb_names() -> list[str]:
    return [p.get("name") for p in load_kb()[0].values()]


def _start_data_refresh(log=print):
    """공공 API를 주민 조회와 관계없이 주기적으로 받아 둠(11.18.) — 데이터 수집 현황(/data)에 '아직 호출 기록 없음'이 남던 문제,
    '하루 1회 갱신'이 실제로는 주민이 결과를 열 때만 일어나던 문제. 재해위험지구·임시주거시설은 하루 1회(캐시), 기상특보 10분, 위기 데이터 1시간.
    DATA_REFRESH_MIN(기본 10, 0이면 끔)."""
    try:
        mins = int(env("DATA_REFRESH_MIN") or 10)
    except ValueError:
        mins = 10
    if mins <= 0:
        return None

    def loop():
        time.sleep(30)   # 서버가 다 뜬 뒤
        while True:
            for name, fn in (("재해위험지구", riskzone.load), ("임시주거시설", shelter.load),
                             ("기상특보", weather_alert.load), ("위기 데이터", crisis_events),
                             ("긴급재난문자", disaster_msg.load),   # 11.21. 1시간에 한 번만 실제 호출(캐시)
                             ("공공서비스 후보", lambda: opendata.gov24_candidates(_kb_names())),   # 아래 넷은 캐시가 하루~한 달
                             ("이재민 통계", opendata.victims_stats), ("침수흔적도", opendata.flood_traces),
                             ("재해구호 상황보고", opendata.relief_reports)):
                try:
                    fn()
                except Exception as e:  # noqa: BLE001
                    log(f"[데이터 갱신] {name} 실패: {e}")
            time.sleep(mins * 60)

    t = _th.Thread(target=loop, name="data-refresh", daemon=True)
    t.start()
    return t


@app.on_event("startup")
def _startup():
    _purge()
    try:
        with store._conn() as c:
            usertest.purge(c)   # 실사용 테스트 기록 90일 보관
    except Exception:  # noqa: BLE001
        pass
    watch.start_background(lambda: load_kb()[1], _llm_or_none)   # 선포 자동 감지(11.12.) — DECL_WATCH_MIN 분마다
    _start_data_refresh()
    if _llm_or_none():   # AI ⑦ 근거 검색: 색인 조각 임베딩을 미리(캐시 data/rag_emb.json) — 끝나기 전에는 키워드 검색
        _th.Thread(target=lambda: [_rag_index(e).emb.warm(_rag_index(e).texts) for e in load_kb()[1]], daemon=True).start()


INT_EXTRA = {"household_size": (1, 30), "high_schoolers": (0, 10), "floor_area_m2": (1, 10000)}


# 하시는 일(11.25. 실사용 60대 의견) — 화면이 고른 하나만 true로 보냄. 공무원·교직원·군인 키는 지식베이스(only_if_true)가 읽고,
# 나머지는 결과 화면 안내(다시 보기 버튼)와 저장한 링크를 다시 열 때 고른 값을 되살리는 데 씀
JOB_KEYS = ("job_employee", "job_farm", "job_self", "is_civil_servant", "is_private_school_or_military", "job_none", "job_other")


def known_extra_keys() -> set[str]:
    """엔진이 읽는 정밀 조건 키 — 지식베이스 조건 + 금액·신고 관련 키."""
    programs, _ = load_kb()
    keys = set(INT_EXTRA) | {"reported", "hs_tuition_charged", "is_owner", "is_tenant", "is_resident", "is_business",
                             "is_sme", "is_sme_corp", "has_high_schooler"} | set(JOB_KEYS)
    for p in programs.values():
        el = p["eligibility"]
        keys |= set(el.get("requires", {})) | set(el.get("exclude_if_false", [])) | set(el.get("only_if_true", []))
        keys |= {r["or_extra"] for r in p.get("relations", []) if r.get("or_extra")}
    return keys


def check_extra(v: dict) -> dict:
    """정밀 조건 검증 — 정수 항목은 범위 안의 정수, 나머지는 true/false만 (문자열 'false'가 '예'로 처리되던 문제 방지).
    모르는 키는 거부 — 'is_resdent': false처럼 오타가 난 조건이 조용히 '미입력'으로 처리되던 문제(10.31. 정리)."""
    unknown = sorted(set(v) - known_extra_keys())
    if unknown:
        raise ValueError(f"알 수 없는 조건 {unknown} — /api/v1/programs의 조건 키를 확인하세요")
    for k, x in v.items():
        if k in INT_EXTRA:
            lo, hi = INT_EXTRA[k]
            if isinstance(x, bool) or not isinstance(x, int) or not lo <= x <= hi:
                raise ValueError(f"{k}는 {lo}~{hi} 사이 정수여야 해요")
        elif not isinstance(x, bool):
            raise ValueError(f"{k}는 true 또는 false여야 해요")
    return v


AS_OF_MIN, AS_OF_MAX = date(2020, 1, 1), date(2027, 12, 31)   # 지난 재난(2020 태풍·2025 호우)은 확장성 시연용(11.10.) — 재난별 시작일은 _event()에서 확인


def check_as_of(v: date) -> date:
    """기준일은 재난 시작일~2027년 말 — 1990·2099처럼 엉뚱한 기준일로 'D-13388 현재 확인 가능'이 나오거나
    알림 기준일이 어긋나던 문제(10.31. 점검)."""
    if not AS_OF_MIN <= v <= AS_OF_MAX:
        raise ValueError(f"기준일은 {AS_OF_MIN}~{AS_OF_MAX} 사이여야 해요")
    return v


class Analyze(BaseModel):
    sigungu_code: str
    emd: str | None = None
    target: str = Field(pattern="^(주택|사업장|농어업|근로자|구직자|사업주)$")    # 농어업은 피해 유형 '해당없음'(11.11.)
    damage_type: str = Field(pattern="^(침수|반파|전파|유실|파손|해당없음)$")
    extra: dict = {}
    as_of: date
    mvp_only: bool = True
    event_id: str = EVENT   # 재난 선택(11.10. 확장성 시연) — 기본은 2026년 8월 거제·통영 호우

    @field_validator("extra")
    @classmethod
    def _check_extra(cls, v: dict) -> dict:
        return check_extra(v)

    @field_validator("as_of")
    @classmethod
    def _check_as_of(cls, v: date) -> date:
        return check_as_of(v)


def _event(event_id: str = EVENT, as_of: date | None = None) -> dict:
    """재난 선택 — Layer 2(kb/events.json)에 있는 재난이면 같은 엔진·같은 제도 지식베이스(Layer 1)로 판정한다."""
    _, events = load_kb()
    ev = events.get(event_id)
    if not ev:
        raise HTTPException(404, f"등록되지 않은 재난이에요: {event_id}")
    if as_of and as_of < date.fromisoformat(ev["period"]["start"]):
        raise HTTPException(422, f"기준일이 재난 시작일({ev['period']['start']})보다 빨라요")
    return ev


def norm_emd(sigungu: str, emd: str | None, event_id: str = EVENT) -> str:
    """읍·면·동 이름 확인 — 행정동이면 그대로, 법정동(예: 도남동)이면 행정동으로 바꾸고, 모르는 이름은 422.
    (모르는 이름이 조용히 '선포 범위 밖'으로 판정되던 문제 방지)"""
    if not emd:
        return ""
    area = _event(event_id)["areas"].get(sigungu)
    if not area or emd in area["emd"]:
        return emd
    if not area["emd"]:   # 시·군 전역 선포라 읍·면·동 목록이 없는 지역(지난 재난 시연의 진주·산불 지역 등) — 주소 검색 결과의 동 이름은 버리고 시·군으로(11.21.)
        return ""
    adm = ADMIN_DONG.get(sigungu, {}).get("legal_to_admin", {}).get(emd)
    if adm:
        return adm
    if emd in ADMIN_DONG.get(sigungu, {}).get("split_by_lot", {}):
        raise HTTPException(422, f"'{emd}'은 번지에 따라 행정동이 달라요 — 주소 검색으로 골라 주세요")
    raise HTTPException(422, f"'{emd}'은 {area['sigungu']}의 읍·면·동 이름이 아니에요 — 이름을 확인해 주세요")


WHO = {"is_resident": "피해 주택에 실제 사는 세대(소유자·세입자 모두)", "is_owner": "주택 소유자", "is_tenant": "세입자",
       "is_business": "사업자", "is_sme": "중소기업", "is_sme_corp": "중소기업(법인)", "has_high_schooler": "고등학생 자녀가 있는 세대",
       "needs_housing": "집에 머물 수 없는 세대", "tongyeong_resident_0415": "2026.4.15 기준 통영시 주소가 있는 주민",
       "low_income_75": "기준 중위소득 75% 이하 가구", "area_link": "이 지역 사업장 근로자·이 지역 거주자",
       "left_job_in_window": "지정 기간 전후 이 지역 사업장에서 퇴직한 실업자", "wage_arrears": "임금 체불 근로자",
       "in_training": "직업훈련 참여자", "main_earner_lost_job": "주소득자가 실직·휴업·폐업한 가구",
       "keeps_jobs": "휴업·휴직으로 고용을 유지하는 사업주", "relocating_business": "이 지역으로 이전·신설·증설하는 사업주",
       "trains_staff": "직원 훈련을 하는 사업주"}


def _who(p: dict) -> str | None:
    """지원 카드의 '대상' 한 줄 — 페르소나 평가(10.28.)에서 '세입자도 받나' 혼란 대응."""
    el = p["eligibility"]
    req = [WHO[k] for k in el.get("requires", {}) if k in WHO]
    if req:
        return " · ".join(req)
    if "is_resident" in el.get("exclude_if_false", []):
        return ("피해 주택에 사는 세대(소유자·세입자 모두)" if el.get("targets") == ["주택"]
                else "피해 주택에 사는 세대(소유자·세입자 모두)·피해 사업장")
    return None


DOCS_KB = json.loads((ROOT / "kb" / "documents.json").read_text(encoding="utf-8"))
_DOC_BY = {n: d for d in DOCS_KB["documents"] for n in [d["key"], *d.get("aliases", [])]}


def _doc_info(names: list) -> list:
    """서류 이름 → 발급처·온라인 발급 여부(11.27. 소상공인시장진흥공단 통영센터 현장 실무자 의견)."""
    out = []
    for n in names:
        d = _DOC_BY.get(n)
        out.append({"name": n} if not d else
                   {"name": n, "key": d["key"], "issuer": d["issuer"], "short": d["short"],
                    "online": bool(d.get("online")), "url": d.get("url")})
    return out


def doc_quest(items: list) -> list:
    """서류를 갖출 때마다 열리는 지원 — 단계(order)별로, 지원은 '마지막으로 필요한 서류' 단계에서 열림.
    미리 받아 둘 서류(사업자등록증·소상공인 확인서)는 열리는 지원이 없어도 필요하면 단계로 보여 줌.
    피해 신고만으로 처리되는 지원(신고 연계·원스톱)은 1단계에서 열림. 서류가 사전에 없는 지원은 뺌."""
    docs = sorted(DOCS_KB["documents"], key=lambda d: d["order"])
    order = {d["key"]: d["order"] for d in docs}
    unlock: dict[int, list] = {d["order"]: [] for d in docs}
    needed: set = set()
    for it in items:
        pid, p = it["program_id"], it["program"]
        if pid == "D01":
            continue
        need = {_DOC_BY[n]["key"] for n in p["documents"] if n in _DOC_BY}
        need |= {d["key"] for d in docs if pid in d.get("extra_programs", [])}
        if p["method"] == "원스톱" or p.get("via_report"):
            need.add("피해 신고")
        if not need:
            continue
        needed |= need
        step = max(order[k] for k in need)
        unlock[step].append({"id": pid, "name": it["name"], "status": it["status"],
                             "needs": sorted(need, key=order.get),
                             "note": DOCS_KB["unlock_notes"].get(pid, {}).get("text")})
    out = []
    for d in docs:
        if d["key"] not in needed:
            continue
        out.append({k: d.get(k) for k in ("key", "issuer", "short", "online", "url", "how", "sources")}
                   | {"label": d.get("label") or d["key"], "programs": unlock[d["order"]]})
    return out if len(out) > 1 else []


def _program_view(p: dict, sigungu: str = "") -> dict:
    v = p["verification"]
    return {"id": p["id"], "name": p["name"], "category": p["category"], "agency": p["agency"],
            "criteria": p["criteria"], "method": p["application"]["method"], "who": _who(p),
            "via_report": bool(p["application"].get("via_report")),   # 피해 신고 후 조사해 지급(따로 신청 안 함)
            "documents": p["application"]["documents"], "issuer": p.get("issuer", "중앙"),
            "doc_info": _doc_info(p["application"]["documents"]),
            "limits": limits_for(p, sigungu), "verified": v["status"] == "verified",
            "sources": [{"title": s.get("title"), "url": s.get("url") if str(s.get("url", "")).startswith("http") else None}
                        for s in v.get("sources", [])][:2],
            "contacts": _contacts(p, sigungu), "local_office": p.get("local_office")}


def _contacts(p: dict, sigungu: str = "") -> list:
    """따로 신청하는 지원의 공식 전화·안내 주소(11.24.) — 시·도 한정 창구는 주소가 맞을 때만."""
    out = []
    for c in p.get("contacts", []):
        if c.get("sido") and not str(sigungu or "").startswith(c["sido"]):
            continue
        if c.get("sigungu") and str(sigungu or "") != c["sigungu"]:   # 시청 담당 부서(11.26. 거제시 회신)는 그 시 주소에서만
            continue
        out.append({"name": c["name"], "tel": c.get("tel"), "url": c.get("url"), "ask": bool(c.get("ask")),
                    "source": (c.get("source") or {}).get("title")})
    return out


@app.get("/api/meta")
def meta(event: str = EVENT):
    _, events = load_kb()
    ev = _event(event)
    label, verb = zone_words(ev)
    return {"event": {"id": ev["id"], "name": ev["name"], "period": ev["period"], "demo": bool(ev.get("demo")),
                      "demo_note": ev.get("demo_note"), "demo_line": ev.get("demo_line"),
                      "changes_from": _changes_from(ev), "presets_hint": ev.get("presets_hint"),
                      "crisis": crisis_of(ev), "zone_label": label, "zone_verb": verb,   # 위기 유형별 화면 문구(11.11.)
                      "targets": ev.get("targets"), "questions": _questions(ev), "contact": ev.get("contact"),
                      "damage_types": ev.get("damage_types"),   # 재난별 피해 유형(예: 산불은 전파·반파)
                      "extra_targets": ev.get("extra_targets"),   # 재난별 추가 피해 대상(예: 산불은 농업)
                      "zone_required": bool(ev.get("zone_required")),   # 사회재난: 선포돼야 지원 시작
                      # 지난 재난 개요(12.12.) — 첫 화면 재난 카드에 피해 규모·그때 바뀐 지원
                      "brief": ({"lines": ev["brief"]["lines"], "sources": ev["brief"]["verification"].get("sources", [])[:2],
                                 "verified": ev["brief"]["verification"]["status"] == "verified"} if ev.get("brief") else None),
                      "declarations": [{"date": d["date"], "type": d["type"], "until": d.get("until")} for d in ev["declarations"]]},
            "events": [{"id": e["id"], "name": e["name"], "demo": bool(e.get("demo"))} for e in events.values()],
            "samples": ev.get("samples") or [],   # 시연 추천 예시(11.21.) — 정답셋에서 확인한 조건을 주소·피해·기준일까지 한 번에
            "areas": {code: a for code, a in ev["areas"].items()},
            "presets": (ev.get("presets") or _auto_presets(ev)) + [{"date": today_kst().isoformat(), "label": "오늘"}],
            "clarity_id": env("CLARITY_PROJECT_ID") or None,   # 실사용 테스트 화면 녹화(동의한 테스트 링크에서만, 11.17.)
            "stt": ClovaSpeech().available(), "vision": ClovaStudio().available(),
            "personal": _personal_ok()}   # 개인정보 받는 기능(문자·사전 접수) — 기본 꺼짐(11.18.)   # 녹음 입력(11.17.) — 키가 없으면 화면이 브라우저 음성 인식으로


def _auto_presets(ev: dict) -> list:
    """운영자 화면에서 만든 재난처럼 기준일 버튼이 없으면 선포(지정) 날짜로 만든다 — 선포 전날·선포 다음 날(11.11.)"""
    decs = sorted(ev.get("declarations", []), key=lambda d: d["date"])
    if not decs:
        return []
    md = lambda d: f"{d.month}/{d.day}"
    first = date.fromisoformat(decs[0]["date"]) - timedelta(days=1)
    verb = zone_words(ev)[1]
    out = [{"date": first.isoformat(), "label": f"{md(first)} · {verb} 전"}]
    for d in decs:
        x = date.fromisoformat(d["date"]) + timedelta(days=1)
        if x.isoformat() not in {o["date"] for o in out}:
            out.append({"date": x.isoformat(), "label": f"{md(x)} · {verb} 후" if len(decs) == 1 else f"{md(x)} · {d['date'][5:].replace('-', '/').lstrip('0')} {verb} 후"})
    return out


def _questions(ev: dict) -> list[dict] | None:
    """자연재난이 아닌 위기의 '내 상황' 질문 — 그 위기 유형 제도의 정밀 조건(requires)을 대상별로 모음(11.11.).
    자연재난은 기존 화면(주거 형태·가족 수 등)을 그대로 씀."""
    if crisis_of(ev) == "자연재난" or not ev.get("targets"):   # 재난형(자연·사회재난)은 기존 피해 입력 화면
        return None
    programs, _ = load_kb()
    qs: dict[str, dict] = {}
    for p in programs.values():
        if crisis_of(ev) not in p.get("crisis", ["자연재난"]) or not p.get("mvp"):
            continue
        tg = p["eligibility"]["targets"]
        for k, lab in p["eligibility"].get("requires", {}).items():
            q = qs.setdefault(k, {"key": k, "label": lab, "targets": [], "n": 0})
            q["targets"] = sorted(set(q["targets"]) | set(tg if tg != "*" else [t["v"] for t in ev.get("targets") or []]))
            q["n"] += 1
    return sorted(qs.values(), key=lambda q: -q["n"])   # 여러 지원에 걸린 질문부터


def _changes_from(ev: dict) -> str:
    """'바뀐 점' 비교 기준일 — 첫 선포 다음 날(거제·통영은 8/22)."""
    if ev.get("changes_from"):
        return ev["changes_from"]
    first = min(date.fromisoformat(d["date"]) for d in ev["declarations"])
    return (first + timedelta(days=1)).isoformat()


@app.get("/api/area")
def area(sigungu_code: str, as_of: date, emd: str = "", event: str = EVENT):
    """지원 판정 없이 지역 정보만 — 안내 범위 밖 피해(농업·차량 등)에도 선포 여부와 피해 신고 기한은 보여 준다."""
    ev = _event(event, as_of)
    if sigungu_code not in ev["areas"]:
        raise HTTPException(404, f"이번 재난({ev['name']}) 대상 지역이 아니에요")
    dl = deadline(ev, "D01", sigungu_code, as_of)
    return {"zone": zone_info(ev, sigungu_code, norm_emd(sigungu_code, emd, event), as_of),
            "report_deadline": {"date": dl["date"], "d_day": (date.fromisoformat(dl["date"]) - as_of).days,
                                "verified": dl["verification"]["status"] == "verified", "note": dl.get("note")} if dl else None}


class AddressReq(BaseModel):
    q: str = Field(min_length=2, max_length=100)


# 주소는 개인정보 — 주소 문자열이 URL(접속 기록·프록시 기록)에 남지 않게 POST 본문으로만 받고, 저장하지 않음(11.18.)
@app.post("/api/address")
def find_address(body: AddressReq):
    q = body.q
    # 11.25. 독립 채점 '주소 API 성공률' — 검색어 문제는 실패로 세지 않고, API가 안 되거나 결과가 없으면 적은 글에서 시·군·읍·면·동을 찾아 후보로
    try:
        rows = address.search(q, count=5)
    except address.InputError:
        return address.guess(q)
    except RuntimeError as e:
        return address.guess(q) or _addr_down(str(e))
    except OSError:
        return address.guess(q) or _addr_down("주소 API에 연결할 수 없어요 — 아래에서 읍·면·동을 직접 고르세요")
    return [address.resolve(r) for r in rows] or address.guess(q)


def _addr_down(msg: str):
    raise HTTPException(503, msg)


@app.post("/api/analyze")
def analyze(body: Analyze):
    programs, _ = load_kb()
    ev = _event(body.event_id, body.as_of)
    E = ev["id"]
    prof = Profile(body.sigungu_code, norm_emd(body.sigungu_code, body.emd, E), body.target, body.damage_type, body.extra)
    res = match(prof, E, body.as_of, mvp_only=body.mvp_only)
    if not res:
        raise HTTPException(404, f"이번 재난({ev['name']}) 대상 지역이 아니에요")
    if E == EVENT:
        try:  # 지자체 현황판용 익명 집계 — 개인 식별 정보 없음. 실패해도 조회는 계속(시연용 재난은 집계 안 함)
            with store._conn() as c:
                insight.log_query(c, prof, min(body.as_of, today_kst()), res)
        except Exception:  # noqa: BLE001
            pass
    items = []
    for r in res:
        d = asdict(r)
        d["program"] = _program_view(programs[r.program_id], prof.sigungu_code)
        items.append(d)
    out = {"results": items,
           "plan": plan(prof, E, body.as_of, body.mvp_only),
           # 피해 입증 가이드(피해 신고·사진)는 자연재난만 — 고용위기 등은 신청 기한·창구만 안내(11.11.)
           "guide": guide(prof, E, body.as_of, body.mvp_only) if crisis_of(ev) == "자연재난" else None,
           "compare": compare(prof, E, body.as_of, body.mvp_only),
           "doc_quest": doc_quest(items),   # 서류별 발급처 + 서류를 갖출수록 열리는 지원(11.27.)
           "changes": [], "event_id": E,
           "timeline": timeline(prof, E, body.mvp_only),   # 선포 단계별 비교(11.10.)
           # 결과 상단 배너: 내 동네의 특별재난지역 해당 여부(페르소나 평가 10.28. — 화면에서 직접 확인 못 하는 문제)
           "zone": zone_info(ev, prof.sigungu_code, prof.emd, body.as_of)}
    first = date.fromisoformat(_changes_from(ev))
    if body.as_of > first:
        out["changes"] = changes(prof, E, first, body.as_of, mvp_only=body.mvp_only)
    return json.loads(json.dumps(out, ensure_ascii=False, default=str))


class ExplainReq(Analyze):
    program_id: str


class FeedbackReq(BaseModel):
    event_id: str = EVENT
    sigungu_code: str
    target: str = Field(pattern="^(주택|사업장|농어업|근로자|구직자|사업주)$")
    helpful: bool
    reason: str | None = Field(default=None, pattern="^(no_match|hard_words|wrong_info|how_to_apply)$")
    ui: str = Field(default="A", pattern="^(A|B|C)$")   # A/B 화면(11.15.) — A 기본, B 글 줄인 화면(?ui=simple)


@app.post("/api/feedback", tags=["도움이 됐나요"])
def feedback(body: FeedbackReq):
    """결과 화면 '도움이 됐나요' — 익명(재난·시군구·대상·예/아니요·고른 이유만). 지자체 현황판·운영자 화면에 집계(11.11.)."""
    ev = _event(body.event_id)
    if body.sigungu_code not in ev["areas"]:
        raise HTTPException(404, "이 재난 대상 지역이 아니에요")
    with store._conn() as c:
        insight.log_feedback(c, ev["id"], body.sigungu_code, body.target, body.helpful,
                             None if body.helpful else body.reason, today_kst(), body.ui)
    return {"ok": True}


class UtEventReq(BaseModel):
    tester: str = Field(pattern=r"^[A-Za-z0-9_-]{1,20}$")
    sid: str = Field(pattern=r"^[a-z0-9]{8,24}$")
    ui: str = Field(default="B", pattern="^(A|B|C)$")
    ev: str = Field(max_length=20)
    step: int | None = Field(default=None, ge=0, le=9)
    val: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_:,.=+\-]{0,40}$")
    ms: int | None = Field(default=None, ge=0, le=86_400_000)


@app.post("/api/ut/event", tags=["실사용 테스트 기록"])
def ut_event(body: UtEventReq):
    """테스트 링크(?t=)로 들어와 동의한 사람의 '누른 순서·걸린 시간'만 — 적은 글·주소·사진은 받지 않음(11.17.)"""
    if body.ev not in usertest.EVENTS:
        raise HTTPException(422, "알 수 없는 기록이에요")
    with store._conn() as c:
        usertest.log(c, body.tester, body.sid, body.ui, body.ev, body.step, body.val, body.ms)
    return {"ok": True}


@app.get("/api/admin/ut", tags=["실사용 테스트 기록"])
def admin_ut(x_admin_token: str | None = Header(None)):
    _admin(x_admin_token)
    with store._conn() as c:
        rows = usertest.sessions(c)
    return {"totals": usertest.totals(rows), "sessions": rows[:200]}


@app.get("/api/admin/ut.csv", tags=["실사용 테스트 기록"])
def admin_ut_csv(kind: str = "sessions", x_admin_token: str | None = Header(None)):
    """엑셀로 여는 사용 기록 시트 — kind=sessions(한 사람 한 줄) | events(누른 순서 전체)"""
    _admin(x_admin_token)
    from fastapi.responses import Response
    with store._conn() as c:
        rows = usertest.events(c) if kind == "events" else usertest.sessions(c)
    name = f"usertest_{kind}_{today_kst().isoformat()}.csv"
    return Response(usertest.to_csv(rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename={name}", "Cache-Control": "no-store"})


@app.post("/api/explain")
def explain(body: ExplainReq):
    """AI ② 근거 설명 — CLOVA Studio(키 있을 때) + 숫자 가드, 없으면 규칙 템플릿."""
    programs, _ = load_kb()
    E = _event(body.event_id, body.as_of)["id"]
    prof = Profile(body.sigungu_code, norm_emd(body.sigungu_code, body.emd, E), body.target, body.damage_type, body.extra)
    r = next((x for x in match(prof, E, body.as_of, mvp_only=False) if x.program_id == body.program_id), None)
    if not r:
        raise HTTPException(404, "해당 지원이 결과에 없어요")
    llm = ClovaStudio()
    out = ai_explain.explain(asdict(r), programs[body.program_id], llm=llm if llm.available() else None)
    return {"text": out["text"], "by": out["by"]}


# ── AI ⑦ 근거 찾아 답하기(RAG, 11.17.) ──
_RAG: dict = {}
_RAG_EMB = None


def _rag_index(event_id: str):
    """재난별 색인(지원 제도·입증 가이드는 공통, 선포·기한은 그 재난만). 지식베이스가 바뀌면(운영자 반영) 다시 만듦."""
    global _RAG_EMB
    programs, events = load_kb()
    sig = (event_id, id(programs), id(events), json.dumps(events.get(event_id, {}).get("declarations", []), ensure_ascii=False, default=str)[:4000],
           len(events.get(event_id, {}).get("deadlines", []) or []))
    if event_id not in _RAG or _RAG[event_id][0] != sig:
        llm = ClovaStudio()
        if llm.available() and _RAG_EMB is None:
            _RAG_EMB = ai_rag.Embedder(llm)
        _RAG[event_id] = (sig, ai_rag.Index(ai_rag.build_chunks(programs, events, event_id), _RAG_EMB if llm.available() else None))
    return _RAG[event_id][1]


class AskReq(BaseModel):
    question: str = Field(min_length=2, max_length=200)
    event_id: str = Field(EVENT, max_length=60)
    ctx: Analyze | None = None   # 결과 화면에서 물으면 그 조회 조건 — 판정 엔진 결과를 근거와 함께 붙임(개인정보 저장 없음)


@app.post("/api/ask", tags=["근거 찾아 답하기(RAG)"])
def ask(body: AskReq):
    """AI ⑦ 주민 질문 → 근거 원문 검색(키워드 + CLOVA 임베딩) → CLOVA Studio가 찾은 근거만 보고 답 → 가드.
    지원 여부는 판정 엔진 결과를 그대로 전하고, 질문·답은 저장하지 않는다."""
    E = _event(body.ctx.event_id if body.ctx else body.event_id)["id"]
    verdicts, sgg, summary = {}, None, None
    if body.ctx:
        c = body.ctx
        prof = Profile(c.sigungu_code, norm_emd(c.sigungu_code, c.emd, E), c.target, c.damage_type, c.extra)
        # 기준 금액은 결과 화면(plan)과 같은 값 — 지난 재난은 당시 기준(12.12.: '얼마예요?'에 '지원 100%'라고 답하던 문제)
        pl = plan(prof, E, c.as_of, c.mvp_only)
        amt = {i["id"]: i for i in pl["cash"] + pl["other"]}
        verdicts = {r.program_id: {"name": r.name, "status": r.status, "reasons": r.reasons, "deadline": r.deadline,
                                   "amount": amt.get(r.program_id, {}).get("amount"),
                                   "amount_basis": amt.get(r.program_id, {}).get("amount_basis")}
                    for r in match(prof, E, c.as_of, mvp_only=False)}
        summary = {"confirmed": pl["cash_total_confirmed"], "if_eligible": pl["cash_total_if_eligible"],
                   "items": [(i["name"], i["amount"]) for i in pl["cash"] if not i["expired"]]}
        sgg = c.sigungu_code
    q = unicodedata.normalize("NFC", body.question).strip()   # 자모가 분리된 글(NFD)도 같은 글자로(11.18.)
    return ai_rag.answer(q, _rag_index(E), llm=_llm_or_none(), verdicts=verdicts, sigungu=sgg, summary=summary,
                         event=load_kb()[1].get(E))


# ── 녹음 입력(11.17.) — WAV → CLOVA Speech → 글. 녹음은 저장하지 않음 ──
STT_MAX = 2_200_000   # 16kHz·16bit·모노 60초 ≈ 1.92MB


@app.post("/api/stt", tags=["녹음 입력"])
async def stt(request: Request):
    import io
    import wave
    sp = ClovaSpeech()
    if not sp.available():
        raise HTTPException(503, "음성 인식 키가 설정되지 않았어요")
    audio = await request.body()
    if len(audio) > STT_MAX:
        raise HTTPException(413, "녹음이 너무 길어요(60초 이내)")
    try:
        with wave.open(io.BytesIO(audio)) as w:
            rate, secs = w.getframerate(), w.getnframes() / max(w.getframerate(), 1)
    except (wave.Error, EOFError):
        raise HTTPException(400, "녹음 형식을 읽지 못했어요")
    if rate < 16000 or secs > 60 or secs < 0.3:
        raise HTTPException(400, "16kHz 이상, 60초 이내 녹음만 받아요")
    try:
        text = sp.stt(audio)
    except Exception:  # noqa: BLE001
        raise HTTPException(502, "음성 인식에 실패했어요. 다시 말씀해 주시거나 글로 적어 주세요")
    return {"text": text, "by": sp.name(), "seconds": round(secs, 1)}


# ── 데이터 수집 현황(11.18., 2차 교류회 '무엇을 API로 모으는지·잘 모으고 있는지') — 공개, 개인정보 없음 ──
DATA_SOURCES = [
    {"name": "도로명주소 검색 API", "by": "행정안전부", "how": "API 자동", "log": "도로명주소 API",
     "what": "주소 → 시·군·법정동(행정동으로 변환)", "when": "주민이 주소를 검색할 때마다"},
    {"name": "국가법령정보 공동활용 API", "by": "법제처", "how": "API 조회 → 사람 대조", "log": None,
     "what": "자연재난 구호·복구 비용 부담기준 규정·별표, 부처 고시 원문", "when": "지식베이스 구축 때(2026.10.7.) — 개정 시 재조회"},
    {"name": "지역 재해위험지구 API", "by": "재난안전데이터공유플랫폼", "how": "API 자동", "log": "재해위험지구 API",
     "what": "읍·면·동별 재해위험지구", "when": "하루 1회 갱신(캐시)"},
    {"name": "이재민 임시주거시설 API", "by": "재난안전데이터공유플랫폼", "how": "API 자동", "log": "임시주거시설 API",
     "what": "읍·면·동별 임시주거시설·수용 인원", "when": "하루 1회 갱신(캐시)"},
    {"name": "기상특보 통보문 API", "by": "기상청", "how": "API 자동", "log": "기상특보 API",
     "what": "거제·통영 호우특보 발효·해제", "when": "10분마다(조회 시)"},
    {"name": "긴급재난문자 API", "by": "재난안전데이터공유플랫폼(행정안전부)", "how": "API 자동 → 운영자 확인", "log": "긴급재난문자 API",
     "what": "거제·통영 재난문자 — 피해 신고 접수·임시주거시설·지원금 안내를 먼저 골라 운영자에게", "when": "1시간마다"},
    {"name": "지자체 고시·공고·새소식 게시판", "by": "거제시·통영시 누리집", "how": "자동 확인 → 운영자 확인 → AI ② 읽기 → 사람 승인", "log": "지자체 고시·공고 게시판",
     "what": "재난·감면·납부기한·지원금 관련 새 글만 골라 '확인할 지자체 공고'로", "when": "30분마다(선포 감지와 함께)"},
    {"name": "공공서비스(혜택) API", "by": "행정안전부 정부24(공공데이터포털)", "how": "API 자동 → 운영자 검토 → 원문 대조 → 승인", "log": "공공서비스(혜택) API",
     "what": "중앙·거제·통영·경남 재난 관련 혜택 — 지식베이스에 없는 것은 '새 지원 후보'로", "when": "1주"},
    {"name": "이재민 발생 통계 API", "by": "행정안전부 통계연보(재해연보, 공공데이터포털)", "how": "API 자동", "log": "이재민 발생 통계 API",
     "what": "연도별 이재민 세대·인원(전국·경남) — 예상 사용자 수 근거", "when": "1달"},
    {"name": "침수흔적도 API", "by": "재난안전데이터공유플랫폼(행정안전부)", "how": "API 자동", "log": "침수흔적도 API",
     "what": "거제·통영 과거 침수 기록(연도·재해명·침수심) — 현황판 현장 조사 참고", "when": "1주"},
    {"name": "재해구호 상황보고 API", "by": "재난안전데이터공유플랫폼(행정안전부)", "how": "API 자동", "log": "재해구호 상황보고 API",
     "what": "거제·통영 재해구호 상황보고(피해 일시·원인·대피자·이재민) — 현황판", "when": "하루 1회"},
    {"name": "위기 데이터 API", "by": "민관협력 지원 플랫폼(NIA 침수 위험지역)", "how": "대체 — 재해위험지구 API", "log": "위기 데이터 API(민관협력 플랫폼)",
     "what": "침수 위험지역 — 플랫폼 제공분이 비어 있어 같은 목적의 재해위험지구 API로 대체", "when": "제공 재개 시 1시간마다(코드 연결돼 있음)"},
    {"name": "정부 보도자료 피드", "by": "대한민국 정책브리핑", "how": "API 자동 → AI ⑥ 읽기 → 사람 승인", "log": "정책브리핑 보도자료 피드",
     "what": "특별재난지역 선포 보도자료 → 선포일·지역 초안", "when": "30분마다"},
    {"name": "지자체·국세청 공고(이미지·hwpx)", "by": "거제시·통영시·국세청 등", "how": "AI ② 읽기 → 원문 대조 → 사람 승인", "log": "hwpx 공고 읽기",
     "what": "납부기한 연장·지방세 감면·자체 지원", "when": "운영자가 공고를 올릴 때"},
    {"name": "지자체 공문·회신", "by": "거제시 세무과·재난대응과, 통영시", "how": "사람 확인", "log": None,
     "what": "지방세 감면 조건·절차, 피해신고 실무", "when": "메일·공문 회신 때"},
]
AI_LOGS = ["CLOVA Studio(HyperCLOVA X)", "CLOVA Studio 임베딩", "CLOVA OCR", "CLOVA Speech(음성 인식)"]


@app.get("/api/data-status", tags=["데이터 수집 현황"])
def data_status():
    log = collectlog.load()
    programs, events = load_kb()
    st = [p.get("verification", {}).get("status") for p in programs.values()]
    sizes = {}
    try:
        sizes["재해위험지구 API"] = len(riskzone.load().get("zones", []))
    except Exception:  # noqa: BLE001
        pass
    try:
        sizes["임시주거시설 API"] = len(shelter.load().get("shelters", []))
    except Exception:  # noqa: BLE001
        pass
    try:   # 캐시만 읽음(여기서 API를 부르지 않게)
        c = json.loads(disaster_msg.CACHE.read_text(encoding="utf-8")) if disaster_msg.CACHE.exists() else {}
        if c.get("messages") is not None:
            sizes["긴급재난문자 API"] = len(c["messages"])
    except (OSError, ValueError):
        pass
    for k, f, n in (("공공서비스(혜택) API", "gov24_candidates_v2.json", lambda c: len(c.get("items", []))),
                    ("이재민 발생 통계 API", "victims_stats_v2.json", lambda c: len(c.get("years", []))),
                    ("침수흔적도 API", "flood_traces.json", lambda c: sum(v["records"] for v in (c.get("by_sigungu") or {}).values())),
                    ("재해구호 상황보고 API", "relief_reports.json", lambda c: sum(len(v) for v in (c.get("by_sigungu") or {}).values()))):
        try:   # 캐시만 읽음
            p = opendata.DATA / f
            if p.exists():
                sizes[k] = n(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError):
            pass
    def stat(k):
        x = log.get(k) or {}
        return {"calls": x.get("calls", 0), "ok": x.get("ok", 0), "fail": x.get("fail", 0), "last_ok": x.get("last_ok"),
                "last_fail": x.get("last_fail"), "last_error": x.get("last_error"),   # 오류 종류만(예: TimeoutError) — 11.21.
                "last_n": x.get("last_n"), "held": sizes.get(k),
                "rate": round(x["ok"] / x["calls"], 3) if x.get("calls") else None}
    # 한 번도 부르지 않은 출처는 '0회'가 아니라 이유를 보여 줌(11.21. — 위기 데이터가 1차 이후 계속 0회로 보이던 것)
    # 11.21. 정정: 키 대기가 아니라 플랫폼 제공 데이터 자체가 비어 있음(사무국 10.21. 회신 — 재난안전데이터공유플랫폼 재해위험지구 API로 대체 안내)
    waiting = {} if disaster_msg.DisasterMsgClient().available() else {
        "긴급재난문자 API": "연결 예정 — 재난안전데이터공유플랫폼 「긴급재난문자」 이용 승인 뒤 1시간마다 수집"}
    for k, ok, how in (("공공서비스(혜택) API", opendata.data_go_kr_key(), "공공데이터포털 「행정안전부_대한민국 공공서비스(혜택) 정보」 활용신청(자동승인) — 기상특보와 같은 키"),
                       ("이재민 발생 통계 API", opendata.data_go_kr_key(), "공공데이터포털 「행정안전부_통계연보_지역별 이재민 발생」 활용신청(자동승인) — 기상특보와 같은 키"),
                       ("침수흔적도 API", env("FLOOD_TRACE_KEY"), "재난안전데이터공유플랫폼 「행정안전부_침수흔적도」 이용 승인 뒤 수집"),
                       ("재해구호 상황보고 API", env("RELIEF_REPORT_KEY"), "재난안전데이터공유플랫폼 「재해구호상황보고정보」 이용 승인 뒤 수집")):
        if not ok:
            waiting[k] = "연결 예정 — " + how   # 서버 설정 이름은 공개 화면에 내보내지 않음(12.15., 이름은 .env.example)
    waiting |= {} if CrisisClient().available() else {"위기 데이터 API(민관협력 플랫폼)": "플랫폼 제공 데이터가 비어 있음(사무국 10.21. 확인) — 안내대로 재해위험지구 API로 대체해 하루 1회 수집 중"}
    return {"sources": [{**d, "stat": stat(d["log"]) if d["log"] else None, **({"waiting": waiting[d["log"]]} if d["log"] in waiting else {})}
                        for d in DATA_SOURCES],
            "ai": [{"name": k, "stat": stat(k)} for k in AI_LOGS],
            "kb": {"programs": len(programs), "verified": st.count("verified"), "press_only": st.count("press_only"),
                   "events": len(events)},
            "note": "출처 이름·성공 여부·건수·시각만 기록해요. 주민 입력·개인정보는 기록하지 않아요."}


@app.get("/data", include_in_schema=False)
def data_page():
    return FileResponse(ROOT / "web" / "data.html", headers=_NO_CACHE)


@app.get("/api/admin/rag/eval", tags=["근거 찾아 답하기(RAG)"])
def admin_rag_eval(x_admin_token: str | None = Header(None)):
    """근거 검색 정확도(tools/rag_eval.py) — 서버 키로 '뜻+키워드' 검색까지 측정. 발표·증빙용."""
    _admin(x_admin_token)
    import importlib.util
    spec = importlib.util.spec_from_file_location("rag_eval", ROOT / "tools" / "rag_eval.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    programs, events = load_kb()
    chunks = ai_rag.build_chunks(programs, events, m.EV)
    out = {"keyword": m.run(ai_rag.Index(chunks)), "holdout_keyword": m.run(ai_rag.Index(chunks), m.HOLDOUT)}
    ix = _rag_index(m.EV)
    if ix.emb:
        ix.emb.warm(ix.texts)
        if ix.emb.ready(ix.texts):
            hy = ai_rag.Index(chunks, ix.emb)
            out["hybrid"], out["holdout_hybrid"] = m.run(hy), m.run(hy, m.HOLDOUT)
    return {k: {"n": v["n"], "hit1": v["hit1"], "hit3": v["hit3"], "mode": v["mode"], "miss": [q for q, _ in v["miss"]]} for k, v in out.items()}


class IntakeReq(BaseModel):
    text: str = Field(min_length=2, max_length=500)
    event: str | None = Field(default=None, max_length=60)   # 화면에서 고른 재난 — 그 재난 지역에서 시·군을 찾음


@app.post("/api/intake")
def intake(body: IntakeReq):
    """AI ③ 자연어 피해 입력 → 조건 슬롯(근거 구절 포함). 화면에 미리 채우기만 하고 조회는 사용자가 실행."""
    llm = ClovaStudio()
    return ai_intake.parse(body.text, _event(body.event or EVENT)["areas"], llm=llm if llm.available() else None)


class PhotoReq(BaseModel):
    image_base64: str
    sigungu_code: str
    damage_type: str = Field("침수", pattern="^(침수|반파|전파|유실|파손)$")
    event_id: str = Field(EVENT, max_length=60)   # 11.13. 지난 재난(산불 등)에서 사진 점검이 '대상 지역 아님'으로 막히던 문제


@app.post("/api/photo/check")
def photo_check(body: PhotoReq):
    """AI ⑤ 피해 사진 기록 보조 — 해시·촬영 시각·위치 범위·해상도 확인 + (키 있으면) 빠진 촬영 안내. 사진은 저장하지 않음."""
    ev = _event(body.event_id)
    if body.sigungu_code not in ev["areas"]:
        raise HTTPException(404, f"이번 재난({ev['name']}) 대상 지역이 아니에요")
    raw = body.image_base64.split(",")[-1]
    if len(raw) > 15 * 1024 * 1024 * 4 // 3 + 4:   # 디코딩 전에 크기부터 — 큰 요청이 메모리를 먼저 쓰지 않게
        raise HTTPException(413, "15MB 이하 사진만 올릴 수 있어요")
    try:
        data = base64.b64decode(raw)
    except ValueError:
        raise HTTPException(400, "이미지를 읽을 수 없어요")
    if len(data) > 15 * 1024 * 1024:
        raise HTTPException(413, "15MB 이하 사진만 올릴 수 있어요")
    llm = ClovaStudio()
    guide_kb = json.loads((ROOT / "kb" / "proof_guide.json").read_text(encoding="utf-8"))
    try:
        return ai_photo.check(data, body.sigungu_code, ev, body.damage_type, guide_kb,
                              llm=llm if llm.available() else None, crisis_events=crisis_events())
    except OSError:
        raise HTTPException(400, "사진 파일 형식을 확인해 주세요 (JPG·PNG)")


# ── 개인정보 최소화(11.18., 2차 교류회) ──
# 휴대전화 번호(문자 알림)·주소·연락처(시·군 사전 접수)는 기본으로 받지 않음. 알림은 번호 없는 웹 푸시,
# 피해 기록은 주민 휴대폰에서 만드는 피해 기록지(서버로 안 보냄). 지자체와 협약 뒤 켤 때만 COLLECT_PERSONAL=1
PII_OFF_MSG = {"subscribe": "문자 알림은 쓰지 않아요(개인정보 최소화). '이 휴대폰 알림으로 받기'를 써 주세요 — 번호가 필요 없어요.",
               "report": "시·군에 보내는 기능은 쓰지 않아요(개인정보 최소화). '피해 기록지'를 만들어 행정복지센터에 보여 주세요."}


def _personal_ok() -> bool:
    return env("COLLECT_PERSONAL") == "1"


class PhotoIntakeReq(BaseModel):
    images: list[str] = Field(min_length=1, max_length=5)   # base64(또는 data URI), 5장까지
    event_id: str = Field(EVENT, max_length=60)


@app.post("/api/photo/intake", tags=["사진으로 입력"])
def photo_intake(body: PhotoIntakeReq):
    """AI ⑤-2 피해 사진 여러 장 → 피해 대상·유형 후보, 침수 높이, 망가진 물건 목록, 관련 지원. 사진은 저장하지 않음."""
    datas = []
    for b in body.images:
        raw = b.split(",")[-1]
        if len(raw) > 15 * 1024 * 1024 * 4 // 3 + 4:
            raise HTTPException(413, "사진 한 장은 15MB 이하만 올릴 수 있어요")
        try:
            datas.append(base64.b64decode(raw))
        except ValueError:
            raise HTTPException(400, "이미지를 읽을 수 없어요")
    try:
        return ai_photo_intake.intake(datas, load_kb()[0], llm=_llm_or_none())
    except OSError:
        raise HTTPException(400, "사진 파일 형식을 확인해 주세요 (JPG·PNG)")


class SubscribeReq(Analyze):
    phone: str = Field(pattern=r"^01[0-9]-?\d{3,4}-?\d{4}$")
    consent: bool


@app.post("/api/subscribe")
def subscribe(body: SubscribeReq):
    if not _personal_ok():
        raise HTTPException(410, PII_OFF_MSG["subscribe"])
    if not body.consent:
        raise HTTPException(400, "개인정보 수집·이용 동의가 필요해요")
    if body.event_id != EVENT:
        raise HTTPException(422, "알림 신청은 현재 운영 중인 재난에서만 할 수 있어요(지난 재난은 시연용)")
    if body.sigungu_code not in _event()["areas"]:   # 11.13. 대상 밖 시·군도 저장되던 문제(알림이 영영 안 감)
        raise HTTPException(404, "이번 재난 대상 지역이 아니에요")
    prof = {"sigungu_code": body.sigungu_code, "emd": norm_emd(body.sigungu_code, body.emd), "target": body.target,
            "damage_type": body.damage_type, "extra": body.extra}
    _purge()
    sid = store.subscribe(body.phone, prof, body.as_of)  # 같은 번호·같은 조건이면 기존 신청을 갱신
    return {"id": sid, "delete_after": store.retention_date().isoformat()}


class PhotoSummary(BaseModel):
    """사진 점검 결과 요약 — 원본·좌표는 보내지 않음"""
    sha256: str = Field(pattern="^[0-9a-f]{64}$")
    time_ok: bool | None = None
    place_ok: bool | None = None
    flood_hit: bool | None = None


class ReportReq(Analyze):
    addr: str = Field(min_length=4, max_length=120)
    phone: str = Field(pattern=r"^01[0-9]-?\d{3,4}-?\d{4}$")
    can_stay: bool | None = None
    needs_help: bool | None = None
    photos: list[PhotoSummary] = Field(default_factory=list, max_length=10)
    consent: bool


def _tenure(x: dict) -> str:
    """시·군에 보내는 주거 형태 — 고르지 않았으면 비움(11.13. 이전엔 '모름'이 '세입'으로 보내졌음)."""
    if x.get("is_tenant") is True:
        return "세입"
    if x.get("is_owner") is True:
        return {True: "소유(거주)", False: "소유(비거주)"}.get(x.get("is_resident"), "소유")
    return ""


@app.post("/api/report", tags=["피해 기록 사전 접수"])
def report(body: ReportReq):
    """주민 동의 → 피해 기록 요약을 시·군 담당 부서에 미리 보냄(공식 피해 신고를 대신하지 않음). 11.18.부터 기본 꺼짐."""
    if not _personal_ok():
        raise HTTPException(410, PII_OFF_MSG["report"])
    if not body.consent:
        raise HTTPException(400, "개인정보 수집·이용·제공 동의가 필요해요")
    if body.event_id != EVENT:
        raise HTTPException(422, "피해 기록 보내기는 현재 운영 중인 재난에서만 할 수 있어요")
    if body.sigungu_code not in _event()["areas"]:
        raise HTTPException(404, "이번 재난 대상 지역이 아니에요")
    x = body.extra
    rec = {"sigungu_code": body.sigungu_code, "emd": norm_emd(body.sigungu_code, body.emd), "addr": body.addr.strip(),
           "target": body.target, "damage_type": body.damage_type,
           "tenure": _tenure(x) if body.target == "주택" else "사업장",
           "can_stay": body.can_stay, "needs_help": body.needs_help, "phone": body.phone,
           "photos": [p.model_dump() for p in body.photos]}
    _purge()
    with store._conn() as c:
        rid = reports.submit(c, rec, today_kst(), store.retention_date())
    return {"id": rid, "delete_after": store.retention_date().isoformat(),
            "note": "시·군 담당 부서가 방문 순서를 정할 때 참고해요. 공식 피해 신고는 행정복지센터나 국민재난안전포털로 따로 해야 해요."}


@app.delete("/api/report/{rid}", tags=["피해 기록 사전 접수"])
def report_delete(rid: str):
    with store._conn() as c:
        return {"deleted": reports.delete(c, rid)}


@app.get("/api/gov/reports", tags=["지자체 현황판"])
def gov_reports(sigungu: str = "48220", as_of: date = date(2026, 9, 5), x_admin_token: str | None = Header(None),
                x_admin_view: str | None = Header(None)):
    """사전 접수된 피해 기록 → 현장 조사 순서(먼저 방문 / 자료 확인 필요 / 일반 / 자료 갖춤). 판정 아님."""
    full = _admin_view(x_admin_token, x_admin_view)
    if sigungu not in _event()["areas"]:
        raise HTTPException(404, "이번 재난 대상 시군구가 아니에요")
    with store._conn() as c:
        out = reports.board(c, sigungu, as_of)
    if not full:   # 보기 전용: 시연 데이터만(실제 접수 기록의 주소·연락처는 토큰이 있어야)
        rows = [r for r in out["rows"] if r["demo"]]
        for i, r in enumerate(rows, 1):
            r["rank"] = i
        tiers = Counter(r["tier"] for r in rows)
        out.update(rows=rows, total=len(rows), by_tier={k: tiers.get(k, 0) for k in out["by_tier"]},
                   by_emd=Counter(r["emd"] for r in rows).most_common(), view_only=True)
    return out


class PushSubReq(Analyze):
    subscription: dict
    consent: bool


@app.get("/api/push/key", tags=["웹 푸시 알림"])
def push_key():
    """브라우저가 알림 구독에 쓰는 공개키 — 문자 발신번호 등록 전에도 알림이 실제로 가도록(11.11.)."""
    if not push.available():
        raise HTTPException(503, "웹 푸시를 아직 쓸 수 없어요")
    return {"public_key": push.public_key()}


@app.post("/api/push/subscribe", tags=["웹 푸시 알림"])
def push_subscribe(body: PushSubReq):
    """휴대전화 번호 없이 이 기기로 알림 받기. 신청 직후 확인 알림 1건을 보냄(본인이 누른 경우만)."""
    if not body.consent:
        raise HTTPException(400, "피해 조건 저장 동의가 필요해요")
    if body.event_id != EVENT:
        raise HTTPException(422, "알림 신청은 현재 운영 중인 재난에서만 할 수 있어요(지난 재난은 시연용)")
    if body.sigungu_code not in _event()["areas"]:   # 11.13. 대상 밖 시·군도 저장되던 문제(알림이 영영 안 감)
        raise HTTPException(404, "이번 재난 대상 지역이 아니에요")
    if not push.valid_subscription(body.subscription):
        raise HTTPException(422, "알림 주소가 올바르지 않아요 — 브라우저 알림을 다시 켜 주세요")
    prof = {"sigungu_code": body.sigungu_code, "emd": norm_emd(body.sigungu_code, body.emd), "target": body.target,
            "damage_type": body.damage_type, "extra": body.extra}
    _purge()
    sid = store.push_subscribe(body.subscription, prof, body.as_of)
    res = push.send(body.subscription, "알림이 켜졌어요",
                    "특별재난지역 확대·기한 연장처럼 내 조건에 해당하는 변화가 생길 때만 이 기기로 알려 드려요.", "/")
    return {"id": sid, "delete_after": store.retention_date().isoformat(), "test_sent": not res["dry_run"] and not res.get("error"),
            "error": res.get("error")}


@app.delete("/api/push/subscribe/{sid}", tags=["웹 푸시 알림"])
def push_unsubscribe(sid: str):
    return {"deleted": store.push_unsubscribe(sid)}


@app.delete("/api/subscribe/{sid}")
def unsubscribe(sid: str):
    return {"deleted": store.unsubscribe(sid)}


# ── 운영자(관리) — 공고 반영·알림 실행 ─────────────────────────────
def _admin(token: str | None):
    need = env("ADMIN_TOKEN")
    if not need:
        # 토큰 미설정 서버에서 운영 기능(공고 반영·문자 발송·현황판)이 열리지 않도록 막음. 로컬 시연만 명시적으로 허용.
        if env("ALLOW_OPEN_ADMIN") == "1":
            return
        raise HTTPException(503, "운영자 토큰(ADMIN_TOKEN)이 설정되지 않았어요 — .env에 설정해 주세요")
    if not hmac.compare_digest((token or "").encode(), need.encode()):   # 시간차로 토큰을 추측하지 못하게
        raise HTTPException(401, "운영자 토큰이 필요해요")


def _admin_view(token: str | None, view: str | None) -> bool:
    """보기 전용 시연(11.28.) — 발표 QR로 운영자 화면·지자체 현황판을 토큰 없이 둘러보게.
    읽기(현황·재난 설정·선포 감지·현황판·미리보기)만 열고, 반영·승인·발송·AI 호출·실사용 기록은 계속 토큰이 있어야 함.
    서버 .env에 ADMIN_PUBLIC_VIEW=0이면 끔. 토큰으로 들어왔으면 True(전체 보기), 보기 전용이면 False."""
    if token and env("ADMIN_TOKEN") and hmac.compare_digest(token.encode(), env("ADMIN_TOKEN").encode()):
        return True
    if view == "1" and env("ADMIN_PUBLIC_VIEW") != "0":
        return False
    _admin(token)
    return True


@app.get("/api/admin/status")
def admin_status(x_admin_token: str | None = Header(None), x_admin_view: str | None = Header(None)):
    _admin_view(x_admin_token, x_admin_view)
    with store._conn() as c:
        n = c.execute("SELECT COUNT(*) FROM subscribers").fetchone()[0]
        n_push = c.execute("SELECT COUNT(*) FROM push_subs").fetchone()[0]
        fb = insight.feedback_summary(c)
        fb["by_ui"] = insight.feedback_by_ui(c)
    return {"clova_ocr": ClovaOCR().available(), "clova_studio": ClovaStudio().available(),
            "sens_live": not Sens(dry_run=False).dry_run, "crisis": CrisisClient().available(),
            "riskzone": riskzone.RiskZoneClient().available(),
            "shelter": shelter.ShelterClient().available(), "weather": weather_alert.KmaClient().available(),
            "clova_speech": ClovaSpeech().available(),
            "rag": {"chunks": len(_rag_index(EVENT).chunks), "retrieval": _rag_index(EVENT).mode()},
            "subscribers": n, "push": push.available(), "push_subscribers": n_push, "feedback": fb,
            "watch": {k: v for k, v in watch.inbox(load_kb()[1]).items() if k != "items"}}


class NoticeReq(BaseModel):
    image_base64: str | None = None
    filename: str | None = None
    sample: bool = False


@app.post("/api/admin/notice")
def admin_notice(body: NoticeReq, x_admin_token: str | None = Header(None)):
    """AI ② 공고 이미지(OCR)·hwpx(표 구조 읽기) → 항목 추출 → 원문 일치 검증 → 지식베이스 대조."""
    _admin(x_admin_token)
    ocr = ClovaOCR()
    ext = Path(body.filename or "").suffix.lower()
    if ext == ".hwp":
        raise HTTPException(415, "옛 hwp는 읽지 않아요 — 한글에서 hwpx(개방형)나 PDF로 저장해 올려 주세요")
    if ext == ".hwpx" and body.image_base64:   # 11.18. 표·병합 셀·체크박스를 구조대로 읽음(OCR 불필요)
        try:
            lines = ai_hwpx.to_lines(base64.b64decode(body.image_base64.split(",")[-1]))
        except (ValueError, KeyError) as e:
            raise HTTPException(400, str(e))
        collectlog.record("hwpx 공고 읽기", True, len(lines))
        source = f"hwpx 구조 읽기 — {body.filename}"
    elif body.sample or not body.image_base64:
        lines = json.loads((ROOT / "tests" / "fixtures" / "ocr_busan_nts.json").read_text(encoding="utf-8"))["lines"]
        source = "샘플 OCR 결과(부산지방국세청 세정지원 안내)"
    elif ocr.available():
        suffix = Path(body.filename or "notice.png").suffix or ".png"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as t:
            t.write(base64.b64decode(body.image_base64.split(",")[-1]))
        try:
            lines = ocr.read_lines(t.name)
        finally:
            os.unlink(t.name)
        source = f"CLOVA OCR — {body.filename}"
    else:
        raise HTTPException(503, "CLOVA OCR 키가 없어요 — .env에 CLOVA_OCR_URL, CLOVA_OCR_SECRET 설정 (샘플로 시연 가능)")
    llm = ClovaStudio()
    fields = ai_notice.extract(lines, llm=llm if llm.available() else None)
    return {"source": source, "lines": lines, "candidate": ai_notice.compare(fields)}


@app.get("/api/admin/board")
def admin_board(x_admin_token: str | None = Header(None)):
    """AI ① 게시판 공고 분류 — 시연용 게시글 예시를 분류해 재난지원 관련 글만 후보로 표시."""
    _admin(x_admin_token)
    posts = json.loads((ROOT / "tests" / "fixtures" / "board_posts.json").read_text(encoding="utf-8"))["posts"]
    llm = ClovaStudio()
    return [{"source": p["source"], "body": p["body"], **ai_notice.classify(p["title"], p["body"], llm=llm if llm.available() else None)}
            for p in posts]


class ApproveReq(BaseModel):
    candidate: dict
    program_id: str | None = None
    approver: str


@app.post("/api/admin/notice/approve")
def admin_approve(body: ApproveReq, x_admin_token: str | None = Header(None)):
    _admin(x_admin_token)
    try:
        return {"applied": ai_notice.approve(body.candidate, body.program_id, body.approver)}
    except ValueError as e:
        raise HTTPException(400, str(e))


class UpdateReq(BaseModel):
    as_of: date
    live: bool = False

    @field_validator("as_of")
    @classmethod
    def _check_as_of(cls, v: date) -> date:
        return check_as_of(v)


@app.post("/api/admin/update")
def admin_update(body: UpdateReq, x_admin_token: str | None = Header(None)):
    """선포 확대·공고 반영 후 실행 → 구독자 재매칭 → 바뀐 사람에게만 문자(기본은 미리보기)."""
    _admin(x_admin_token)
    purged = _purge()
    return {"notifications": store.run_update(body.as_of, dry_run=not body.live)
            + store.run_push_update(body.as_of, dry_run=not body.live), "purged": purged}


class Layer2Req(BaseModel):
    kind: str = Field(pattern="^(declaration|deadline|event)$")
    event_id: str = ""
    data: dict
    approver: str = ""


@app.get("/api/admin/layer2", tags=["재난 설정(Layer 2)"])
def admin_layer2(x_admin_token: str | None = Header(None), x_admin_view: str | None = Header(None)):
    """재난별 선포·기한 현황과 운영자 화면에서 반영한 변경 기록."""
    _admin_view(x_admin_token, x_admin_view)
    return layer2.summary()


@app.post("/api/admin/layer2/preview", tags=["재난 설정(Layer 2)"])
def admin_layer2_preview(body: Layer2Req, x_admin_token: str | None = Header(None), x_admin_view: str | None = Header(None)):
    """반영 전 미리보기 — 새로 범위에 들어오는 읍·면·동, 예시 주민 지원 변화, 영향받는 구독자 수(저장하지 않음)."""
    _admin_view(x_admin_token, x_admin_view)
    try:
        with store._conn() as c:
            return layer2.preview(body.kind, body.event_id, body.data, conn=c)
    except ValueError as e:
        raise HTTPException(422, str(e))


class DraftReq(BaseModel):
    event_id: str
    text: str = Field(min_length=10, max_length=8000)
    title: str = ""
    url: str = ""


@app.post("/api/admin/layer2/draft", tags=["재난 설정(Layer 2)"])
def admin_layer2_draft(body: DraftReq, x_admin_token: str | None = Header(None)):
    """AI ⑥ 선포 보도자료 → '선포 추가' 초안 + 바로 미리보기. 반영은 하지 않음 — 운영자가 확인하고 승인해야 반영(11.11.)."""
    _admin(x_admin_token)
    _, events = load_kb()
    ev = events.get(body.event_id)
    if not ev:
        raise HTTPException(404, f"등록되지 않은 재난이에요: {body.event_id}")
    llm = ClovaStudio()
    try:
        d = ai_declaration.draft(body.text, ev, body.title, body.url, llm=llm if llm.available() else None)
    except ValueError as e:
        raise HTTPException(422, str(e))
    d["preview"] = None
    # 이미 같은 날짜·같은 범위로 반영된 선포면 알려 줌(AI 초안이 기존 원문 대조 데이터와 일치하는지 확인하는 용도로도 씀)
    d["same_as"] = watch.same_as(ev, d["data"])
    if not d["missing"]:
        try:
            with store._conn() as c:
                d["preview"] = layer2.preview("declaration", body.event_id, d["data"], conn=c)
        except ValueError as e:   # 예: 선포일이 재난 시작 전 — 운영자가 칸에서 고치면 됨
            d["preview_error"] = str(e)
    return d


@app.get("/api/admin/watch", tags=["선포 자동 감지"])
def admin_watch(x_admin_token: str | None = Header(None), x_admin_view: str | None = Header(None)):
    """정부 보도자료 피드에서 찾은 '특별재난지역 선포' 글과 AI ⑥ 초안 — 승인 대기함(반영은 운영자가)."""
    _admin_view(x_admin_token, x_admin_view)
    return watch.inbox(load_kb()[1])


@app.post("/api/admin/watch/run", tags=["선포 자동 감지"])
def admin_watch_run(x_admin_token: str | None = Header(None)):
    """지금 피드 확인(평소에는 DECL_WATCH_MIN 분마다 자동)."""
    _admin(x_admin_token)
    r = watch.run(load_kb()[1], _llm_or_none())
    return {**r, **watch.inbox(load_kb()[1])}


class WatchDismissReq(BaseModel):
    id: str = Field(pattern=r"^W\d{4,}$")
    approver: str = ""


@app.post("/api/admin/watch/dismiss", tags=["선포 자동 감지"])
def admin_watch_dismiss(body: WatchDismissReq, x_admin_token: str | None = Header(None)):
    _admin(x_admin_token)
    try:
        return watch.dismiss(body.id, body.approver)
    except ValueError as e:
        raise HTTPException(404, str(e))


@app.post("/api/admin/layer2/apply", tags=["재난 설정(Layer 2)"])
def admin_layer2_apply(body: Layer2Req, x_admin_token: str | None = Header(None)):
    """승인자 이름과 함께 반영 — data/layer2_edits.json에 기록(배포해도 유지). 판정 로직은 그대로."""
    _admin(x_admin_token)
    try:
        return layer2.apply(body.kind, body.event_id, body.data, body.approver)
    except ValueError as e:
        raise HTTPException(422, str(e))


class UndoReq(BaseModel):
    seq: int
    approver: str = ""


@app.post("/api/admin/layer2/undo", tags=["재난 설정(Layer 2)"])
def admin_layer2_undo(body: UndoReq, x_admin_token: str | None = Header(None)):
    _admin(x_admin_token)
    try:
        return layer2.undo(body.seq, body.approver)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/weather", tags=["재난 대응 시작 신호"])
def weather():
    """기상청 기상특보(최근 3일 통보문) → 거제·통영에 발효 중인 호우·태풍 특보. 판정에는 쓰지 않음."""
    return weather_alert.load()


class PrealertReq(BaseModel):
    sigungu: list[str] = Field(default_factory=list)   # 비우면 지금 특보가 발효 중인 대상 시·군
    live: bool = False


@app.post("/api/admin/prealert", tags=["재난 대응 시작 신호"])
def admin_prealert(body: PrealertReq, x_admin_token: str | None = Header(None)):
    """호우특보 발효 → 운영자 승인 → 해당 시·군 구독자에게 '복구 전 촬영' 안내(기본은 미리보기)."""
    _admin(x_admin_token)
    w = weather_alert.load()
    codes = [c for c in (body.sigungu or [a["sigungu"] for a in w.get("active", [])]) if c in weather_alert.TARGET]
    if not codes:
        return {"weather": w, "sent": [], "message": "거제·통영에 발효 중인 호우·태풍 특보가 없어요 — 시·군을 직접 고르면 미리보기할 수 있어요"}
    active = {a["sigungu"] for a in w.get("active", [])}
    live = body.live and set(codes) <= active   # 특보가 실제로 발효 중인 시·군에만 실제 발송(수동 선택은 미리보기만)
    text = weather_alert.prealert_text([weather_alert.TARGET[c] for c in codes])
    note = None if live or not body.live else "특보가 발효 중이지 않은 시·군이라 미리보기로만 처리했어요"
    return {"weather": w, "text": text, "message": note,
            "sent": store.prealert(codes, text, dry_run=not live) + store.push_prealert(codes, text, dry_run=not live)}


# ── 지자체 현황판 (유료 상품: 담당 부서용) ──────────────────────────
@app.get("/api/gov/dashboard", tags=["지자체 현황판"])
def gov_dashboard(sigungu: str = "48220", as_of: date = date(2026, 8, 26), x_admin_token: str | None = Header(None),
                  x_admin_view: str | None = Header(None)):
    """읍면동·피해 유형별 조회, 선포 범위 밖 조회 집중 지역, 기한 임박 인원, 확인 못 한 조건 — 익명 집계."""
    _admin_view(x_admin_token, x_admin_view)
    _, events = load_kb()
    if sigungu not in events[EVENT]["areas"]:
        raise HTTPException(404, "이번 재난 대상 시군구가 아니에요")
    with store._conn() as c:
        out = insight.dashboard(c, sigungu, as_of)
    rz = riskzone.for_area(riskzone.load(), sigungu)
    out["riskzones"] = {"available": rz["available"], "total": rz["in_sigungu"], "message": rz["message"]}
    for r in out["emd"]:
        r["risk_zones"] = rz["by_emd"].get(r["emd"], 0)
    return out


@app.get("/api/riskzones", tags=["평시 기능"])
def riskzones(sigungu: str, emd: str | None = None):
    """우리 동네 자연재해위험개선지구 — 재난안전데이터공유플랫폼. 키 없으면 available=false."""
    return riskzone.for_area(riskzone.load(), sigungu, emd)


@app.get("/api/shelters", tags=["피해 직후 안내"])
def shelters(sigungu: str, emd: str | None = None):
    """우리 동네 이재민 임시주거시설 — 민관협력 지원 플랫폼 「행정안전부_이재민임시주거시설정보」. 키 없으면 available=false."""
    return shelter.for_area(shelter.load(), sigungu, emd)


@app.get("/api/disaster-msgs", tags=["피해 직후 안내"])
def disaster_msgs(sigungu: str | None = None, support_only: bool = False):
    """거제·통영 최근 긴급재난문자(공공 발송문) — 피해 신고·임시주거·지원 안내 문자는 support=true. 판정에는 쓰지 않음(11.21.)."""
    d = disaster_msg.load()
    return {"available": d.get("available", False), "fetched_at": d.get("fetched_at"), "message": d.get("message"),
            "source": d.get("source"), "messages": disaster_msg.recent(d, sigungu, support_only)}


@app.get("/api/stats/victims", tags=["공공 통계"])
def stats_victims(raw: bool = False):
    """연도별 이재민 세대·인원(전국·경남) — 행정안전부 통계연보(재해연보) 지역별 이재민 발생. 예상 사용자 수 근거(11.21.).
    raw=true면 API 원 행까지(재해연보 원문 대조용)."""
    d = opendata.victims_stats()
    return d if raw else {k: v for k, v in d.items() if k != "rows"}


@app.get("/api/opendata/gov24-candidates", tags=["공공 통계"])
def opendata_gov24():
    """정부24 공공서비스 중 재난 관련 혜택 목록(공개 데이터, 읽기 전용) — 지식베이스에 없는 것은 in_kb=false(11.21.)."""
    return opendata.gov24_candidates(_kb_names())


@app.get("/api/area/flood-traces", tags=["지자체 현황판"])
def area_flood(sigungu: str):
    """시·군 과거 침수 흔적(행정안전부 침수흔적도) — 연도·재해명·건수. 현장 조사 참고용, 판정에는 쓰지 않음(11.21.)."""
    d = opendata.flood_traces()
    return {"available": d.get("available", False), "message": d.get("message"), "source": d.get("source"),
            "fetched_at": d.get("fetched_at"), "area": (d.get("by_sigungu") or {}).get(sigungu)}


@app.get("/api/area/relief-reports", tags=["지자체 현황판"])
def area_relief(sigungu: str):
    """시·군 재해구호 상황보고(행정안전부, 하루 1회 갱신) — 피해 일시·원인·대피자·이재민(11.21.)."""
    d = opendata.relief_reports()
    return {"available": d.get("available", False), "message": d.get("message"), "source": d.get("source"),
            "fetched_at": d.get("fetched_at"), "reports": (d.get("by_sigungu") or {}).get(sigungu, [])}


@app.get("/api/admin/gov24-candidates", tags=["운영자"])
def admin_gov24(x_admin_token: str | None = Header(None)):
    """정부24 공공서비스 중 재난 관련인데 지식베이스에 없는 '새 지원 후보'(11.21.) — 원문 대조·승인 뒤 추가."""
    _admin(x_admin_token)
    return opendata.gov24_candidates(_kb_names())


@app.post("/api/admin/demo/seed", tags=["지자체 현황판"])
def demo_seed(x_admin_token: str | None = Header(None)):
    """시연용 모의 조회 데이터 생성(source=demo로 표시, 시연용 번호는 문자 발송 안 함)."""
    _admin(x_admin_token)
    with store._conn() as c:
        out = insight.seed_demo(c)
        reports.clear_demo(c)
        n = reports.seed_demo(c)
    return {**out, "reports": n} if isinstance(out, dict) else out


@app.delete("/api/admin/demo", tags=["지자체 현황판"])
def demo_clear(x_admin_token: str | None = Header(None)):
    _admin(x_admin_token)
    with store._conn() as c:
        return {"deleted_queries": insight.clear_demo(c), "deleted_reports": reports.clear_demo(c)}


# ── 판정 API (기관 연동: 보험사·통신사·광역 콜센터·복지 상담 기관) ─────────
import hashlib  # noqa: E402
import hmac  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from collections import defaultdict, deque  # noqa: E402

DEMO_KEY = "demo-key-2026"
_RATE: dict[str, deque] = defaultdict(deque)
RATE_PER_MIN = 60


def _partners() -> dict[str, str]:
    """PARTNER_KEYS=이름:키,이름:키 (.env). 없으면 시연 키만 허용."""
    raw = env("PARTNER_KEYS") or ""
    pairs = {k.strip(): n.strip() for n, k in (x.split(":", 1) for x in raw.split(",") if ":" in x) if k.strip()}   # 공백 섞인 설정도
    return pairs or {DEMO_KEY: "시연"}


def _partner(key: str | None) -> str:
    name = _partners().get(key or "")
    if not name:
        raise HTTPException(401, "API 키가 필요해요 (헤더 X-Api-Key)")
    q, now = _RATE[name], time.time()
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_PER_MIN:
        raise HTTPException(429, f"분당 {RATE_PER_MIN}회까지 호출할 수 있어요")
    q.append(now)
    return name


def _kb_version() -> str:
    h = hashlib.sha256()
    for f in ("programs.json", "events.json"):
        h.update((ROOT / "kb" / f).read_bytes())
    return h.hexdigest()[:12]


class EligibilityReq(BaseModel):
    sigungu_code: str = Field(examples=["48220"], description="시군구 코드 (거제 48310, 통영 48220)")
    emd: str | None = Field(None, examples=["광도면"])
    target: str = Field(pattern="^(주택|사업장)$", examples=["주택"])
    damage_type: str = Field(pattern="^(침수|반파|전파|유실|파손)$", examples=["침수"])
    extra: dict = Field({}, examples=[{"is_tenant": True, "household_size": 3}],
                        description="정밀 조건(선택). 모르면 비워 두면 '추가 확인 필요'로 표시. 정수: household_size·high_schoolers·floor_area_m2, 나머지 true/false")
    as_of: date = Field(examples=["2026-09-05"])
    mvp_only: bool = False

    @field_validator("extra")
    @classmethod
    def _check_extra(cls, v: dict) -> dict:
        return check_extra(v)

    @field_validator("as_of")
    @classmethod
    def _check_as_of(cls, v: date) -> date:
        return check_as_of(v)


@app.post("/api/v1/eligibility", tags=["판정 API"])
def v1_eligibility(body: EligibilityReq, x_api_key: str | None = Header(None)):
    """피해 조건만 받아 지원 판정 결과를 돌려준다. 요청 내용은 저장하지 않고 호출 횟수만 센다(과금 근거)."""
    partner = _partner(x_api_key)
    programs, events = load_kb()
    prof = Profile(body.sigungu_code, norm_emd(body.sigungu_code, body.emd), body.target, body.damage_type, body.extra)
    res = match(prof, EVENT, body.as_of, mvp_only=body.mvp_only)
    if not res:
        raise HTTPException(404, "이번 재난 대상 지역이 아니에요")
    pl = plan(prof, EVENT, body.as_of, body.mvp_only)
    amounts = {i["id"]: (i["amount"], i["amount_basis"]) for i in pl["cash"]}
    plan_items = {i["id"]: i for i in pl["cash"] + pl["other"]}
    with store._conn() as c:
        insight.count_usage(c, partner, today_kst())
    items = []
    for r in res:
        p = programs[r.program_id]
        amt, basis = amounts.get(r.program_id, (None, ""))
        pi = plan_items.get(r.program_id, {})
        items.append({"program_id": r.program_id, "name": r.name, "status": r.status, "reasons": r.reasons,
                      "deadline": r.deadline, "d_day": r.d_day, "deadline_verified": r.deadline_verified,
                      "deadline_note": r.deadline_note,
                      "counted_in_total": amt is not None and not pi.get("expired"),
                      "report_note": pi.get("report_note"),
                      "deadline_passed": r.d_day is not None and r.d_day < 0, "verified": r.verified, "issuer": r.issuer,
                      "category": p["category"], "agency": p["agency"], "how": p["application"]["method"],
                      "via_report": bool(p["application"].get("via_report")),
                      "documents": p["application"]["documents"], "base_amount": amt, "amount_basis": basis or None,
                      "sources": [s.get("url") for s in p["verification"].get("sources", [])
                                  if str(s.get("url", "")).startswith("http")][:2]})
    ev = events[EVENT]
    return {"request_id": uuid.uuid4().hex[:12], "partner": partner, "stored": False,
            "kb_version": _kb_version(), "event": {"id": ev["id"], "name": ev["name"]}, "as_of": body.as_of.isoformat(),
            "summary": {"available": sum(1 for r in res if r.status == "현재 확인 가능"),
                        "need_info": sum(1 for r in res if r.status == "추가 확인 필요"),
                        "recheck": sum(1 for r in res if r.status == "조건 변경 시 재확인"),
                        "base_amount_confirmed": pl["cash_total_confirmed"],
                        "base_amount_if_eligible": pl["cash_total_if_eligible"]},
            "results": items,
            "notice": "규정·고시 기준 안내이며 지급 결정이 아님. 최종 지급액은 시·군·구 조사로 확정. 결과 화면에 출처(sources)를 함께 표시해 주세요."}


@app.get("/api/v1/programs", tags=["판정 API"])
def v1_programs(x_api_key: str | None = Header(None)):
    _partner(x_api_key)
    programs, _ = load_kb()
    return {"kb_version": _kb_version(),
            "programs": [{"id": p["id"], "name": p["name"], "category": p["category"], "agency": p["agency"],
                          "issuer": p.get("issuer", "중앙"), "verified": p["verification"]["status"] == "verified",
                          "conditions": p["eligibility"].get("requires", {})}
                         for p in programs.values()],
            # extra에 넣을 수 있는 조건 키 전체 — 모르는 키는 422로 거부
            "extra_keys": sorted(known_extra_keys()), "extra_int_ranges": INT_EXTRA}


@app.get("/api/v1/usage", tags=["판정 API"])
def v1_usage(x_api_key: str | None = Header(None)):
    """기관별 일자별 호출 수 — 월 정산 근거."""
    partner = _partner(x_api_key)
    with store._conn() as c:
        rows = insight.usage(c, partner)
    return {"partner": partner, "total": sum(r["calls"] for r in rows), "daily": rows}


# ── AI 에이전트 연계: MCP 서버(11.18., 2차 교류회 멘토 C — '모두의 AI'처럼 공공 API를 MCP 도구로 쓰는 에이전트용) ─────────
# 판정 API와 같은 엔진·같은 지식베이스. 시·군·읍·면·동·피해 대상·유형·예/아니오 조건만 받고 요청 내용은 저장하지 않음.
from app import mcp as agent_mcp  # noqa: E402

MCP_CONDITIONS = ("정밀 조건(선택, 모르면 비움 → '추가 확인 필요'로 표시). 자주 쓰는 키: is_tenant(세입자)·is_owner(소유자)·"
                  "is_resident(피해 주택에 실제 거주) true/false, household_size(가족 수 1~30), high_schoolers(고등학생 수 0~10), "
                  "floor_area_m2(주택 연면적 ㎡), needs_housing(집에서 지내기 어려움), is_business(소상공인)·is_sme(중소기업), "
                  "reported(피해 신고 했음). 모르는 키를 넣으면 쓸 수 있는 키 목록과 함께 오류로 알려 줌.")
MCP_TOOLS = agent_mcp.tool_defs(MCP_CONDITIONS)
_PROOF = None


def _proof_guide() -> dict:
    global _PROOF
    if _PROOF is None:
        _PROOF = json.loads((ROOT / "kb" / "proof_guide.json").read_text(encoding="utf-8"))
    return _PROOF


def _mcp_event(a: dict) -> dict:
    try:
        return _event(a.get("event_id") or EVENT)
    except HTTPException as e:
        raise agent_mcp.ToolError(f"{e.detail} — list_disasters로 재난 ID를 확인하세요") from None


def _mcp_sigungu(ev: dict, s: str) -> str:
    s = (s or "").strip().replace(" ", "")
    for code, a in ev["areas"].items():
        name = a["sigungu"]
        if s in (code, name) or (len(s) >= 2 and name.startswith(s) and len(name) - len(s) <= 1):
            return code
    raise agent_mcp.ToolError(f"'{s}'은(는) 이 재난({ev['name']}) 대상 시·군이 아니에요. 대상: "
                              + ", ".join(f"{a['sigungu']}({c})" for c, a in ev["areas"].items()))


def _mcp_how(p: dict) -> str:
    ap = p["application"]
    if ap.get("via_report"):
        return "피해 신고하면 시·군·구가 조사해 지급(따로 신청 안 함)"
    if ap["method"] == "원스톱":
        return "피해 신고서 제출 + 개인정보 제3자 제공 동의로 함께 처리"
    return "따로 신청"


def _mcp_src(p: dict) -> list[dict]:
    return [{"title": x.get("title"), "url": x.get("url")} for x in p["verification"].get("sources", [])
            if str(x.get("url", "")).startswith("http")][:2]


def _mcp_check(a: dict) -> dict:
    ev = _mcp_event(a)
    E = ev["id"]
    code = _mcp_sigungu(ev, a.get("sigungu", ""))
    target, dmg = a.get("target"), a.get("damage_type")
    if target not in ("주택", "사업장", "농어업"):
        raise agent_mcp.ToolError("target은 주택·사업장·농어업 중 하나예요")
    if dmg not in ("침수", "반파", "전파", "유실", "파손", "해당없음"):
        raise agent_mcp.ToolError("damage_type은 침수·반파·전파·유실·파손·해당없음 중 하나예요")
    try:
        as_of = check_as_of(date.fromisoformat(a["as_of"])) if a.get("as_of") else today_kst()
        extra = dict(a.get("conditions") or {})
        # 화면과 같은 방식으로 주거 형태·가족 수·사업자 구분을 조건으로 바꿈(web/index.html collectExtra와 같음)
        extra.update({"소유자_실거주": {"is_owner": True, "is_tenant": False, "is_resident": True},
                      "소유자_미거주": {"is_owner": True, "is_tenant": False, "is_resident": False},
                      "세입자": {"is_owner": False, "is_tenant": True, "is_resident": True}}.get(a.get("tenure"), {}))
        if a.get("household_size") is not None:
            extra["household_size"] = a["household_size"]
        if target == "사업장":
            sme = a.get("business") == "중소기업"
            extra.update({"is_business": True, "is_sme": sme, "is_sme_corp": sme})
        extra = check_extra(extra)
    except (ValueError, TypeError) as e:
        hint = f" 쓸 수 있는 키: {', '.join(sorted(known_extra_keys()))}" if "알 수 없는 조건" in str(e) else ""
        raise agent_mcp.ToolError(f"{e}{hint}") from None
    if as_of < date.fromisoformat(ev["period"]["start"]):
        raise agent_mcp.ToolError(f"기준일이 재난 시작일({ev['period']['start']})보다 빨라요")
    try:
        emd = norm_emd(code, (a.get("emd") or "").strip() or None, E)
    except HTTPException as e:
        raise agent_mcp.ToolError(str(e.detail)) from None
    programs, _ = load_kb()
    prof = Profile(code, emd, target, dmg, extra)
    res = match(prof, E, as_of, mvp_only=True)
    if not res:
        raise agent_mcp.ToolError(f"이 재난({ev['name']})에서 판정할 수 있는 지역·대상이 아니에요")
    pl = plan(prof, E, as_of, True)
    amounts = {i["id"]: i["amount"] for i in pl["cash"]}
    fields = _proof_guide().get("form_fields_by_program", {})
    items, report = [], None
    for r in res:
        p = programs[r.program_id]
        if r.program_id == "D01":
            report = {"deadline": r.deadline, "d_day": r.d_day, "where": p["agency"],
                      "note": r.deadline_note or ("기한이 지났어요 — 신고했다면 그대로, 못 했다면 행정복지센터에 바로 문의"
                                                  if r.d_day is not None and r.d_day < 0 else None)}
            continue
        items.append({"program_id": r.program_id, "name": r.name, "status": r.status,
                      "deadline": r.deadline, "d_day": r.d_day, "how": _mcp_how(p), "agency": p["agency"],
                      "documents": p["application"]["documents"], "base_amount": amounts.get(r.program_id),
                      "check_more": [x.replace("추가 확인: ", "") for x in r.reasons if x.startswith("추가 확인")] or None,
                      "verified": r.verified, "sources": _mcp_src(p)})
    ok_ids = [i["program_id"] for i in items if i["status"] == "현재 확인 가능"]
    z = zone_info(ev, code, emd, as_of)
    return {"event": {"id": E, "name": ev["name"], "crisis": crisis_of(ev), "demo": bool(ev.get("demo"))},
            "region": {"sigungu": ev["areas"][code]["sigungu"], "sigungu_code": code, "emd": emd or None},
            "as_of": as_of.isoformat(),
            "special_disaster_zone": {"declared": z["declared"], "date": z["date"], "whole_sigungu": z["whole_sigungu"],
                                      "emd_known": z["emd_known"]},
            "damage_report": report,
            "summary": {"available": len(ok_ids),
                        "need_info": sum(1 for i in items if i["status"] == "추가 확인 필요"),
                        "if_zone_expands": sum(1 for i in items if i["status"] == "조건 변경 시 재확인"),
                        "base_amount_confirmed": pl["cash_total_confirmed"],
                        "base_amount_if_eligible": pl["cash_total_if_eligible"]},
            "results": items,
            "report_form_hints": [{"program_id": k, **fields[k]} for k in ok_ids if k in fields][:8] + [
                {"field": "개인정보 제3자 제공·활용 동의(신고서 끝)", "how": "서명 — 전기·통신 등 공공요금 감면이 함께 처리됨"}],
            "notice": "규정·고시 기준 안내이며 지급 결정이 아님. 지원 대상 여부·금액은 시·군·구 피해 조사로 확정. 답에 sources 출처를 표시해 주세요.",
            "stored": False}


def _mcp_detail(a: dict) -> dict:
    programs, events = load_kb()
    pid = str(a.get("program_id") or "").strip().upper()
    p = programs.get(pid)
    if not p:
        raise agent_mcp.ToolError(f"'{pid}' 지원 제도가 없어요 — check_support 결과의 program_id를 쓰세요")
    code = _mcp_sigungu(events[EVENT], a["sigungu"]) if a.get("sigungu") else ""
    v = _program_view(p, code)
    return {"program_id": pid, "name": p["name"], "category": p["category"], "agency": p["agency"],
            "criteria": p["criteria"], "how": _mcp_how(p), "documents": v["documents"],
            "precondition": p.get("precondition"), "conditions": p["eligibility"].get("requires") or None,
            "special_zone_only": p.get("special_zone_only", False), "amounts": p.get("amounts"),
            "limits": v["limits"] or None, "basis": p.get("basis") or None, "note": p.get("note"),
            "report_form_field": _proof_guide().get("form_fields_by_program", {}).get(pid),
            "verified": v["verified"], "sources": _mcp_src(p)}


def _mcp_search(a: dict) -> dict:
    ev = _mcp_event(a)
    q = unicodedata.normalize("NFC", str(a.get("question") or "")).strip()[:200]
    if len(q) < 2:
        raise agent_mcp.ToolError("question을 두 글자 이상 적어 주세요")
    k = a.get("k") or 4
    if not isinstance(k, int) or not 1 <= k <= 6:
        raise agent_mcp.ToolError("k는 1~6 사이 정수예요")
    idx = _rag_index(ev["id"])
    hits = idx.search(q, k=k)
    if not hits or hits[0][1] < ai_rag.MIN_SCORE:
        return {"retrieval": idx.mode(), "hits": [], "note": "관련 근거를 찾지 못했어요 — 재난 지원·피해 신고에 관한 질문만 찾을 수 있어요"}
    return {"retrieval": idx.mode(),
            "hits": [{"n": n, "title": c["title"], "kind": c["kind"], "text": c["text"][:600], "score": sc,
                      "program_id": c.get("program_id"),
                      "sources": [{"title": x.get("title"), "url": x.get("url")} for x in (c.get("sources") or [])][:2]}
                     for n, (c, sc) in enumerate(hits, 1)],
            "note": "이 조각에 있는 내용만으로 답하고, 금액·날짜·기관은 조각 그대로 쓰세요. 지원 대상 확정 표현은 쓰지 마세요."}


def _mcp_disasters(_: dict) -> dict:
    _, events = load_kb()
    out = []
    for e in events.values():
        out.append({"id": e["id"], "name": e["name"], "crisis": crisis_of(e), "demo": bool(e.get("demo")),
                    "period": e["period"],
                    "areas": [{"sigungu_code": c, "sigungu": a["sigungu"], "emd": a["emd"]} for c, a in e["areas"].items()],
                    "declarations": [{"date": d["date"], "type": d.get("type"),
                                      "scope": [f"{e['areas'].get(x['sigungu_code'], {}).get('sigungu', x['sigungu_code'])} "
                                                f"{'전역' if x['emd'] == '*' else x['emd']}" for x in d["scope"]]}
                                     for d in sorted(e["declarations"], key=lambda d: d["date"])]})
    return {"default_event_id": EVENT, "disasters": out}


_MCP_CALL = {"list_disasters": _mcp_disasters, "check_support": _mcp_check,
             "get_support_detail": _mcp_detail, "search_evidence": _mcp_search}


@app.post("/mcp", tags=["AI 에이전트 연계(MCP)"])
async def mcp_endpoint(request: Request):
    """MCP Streamable HTTP — JSON-RPC 2.0(initialize · tools/list · tools/call · ping). 도구는 읽기 전용, 요청은 저장하지 않음."""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, status_code=400)
    run = lambda m: agent_mcp.handle(m, MCP_TOOLS, lambda n, a: _MCP_CALL[n](a))  # noqa: E731
    if isinstance(body, list):
        outs = [o for o in (run(m) for m in body) if o is not None]
        return JSONResponse(outs) if outs else Response(status_code=202)
    out = run(body)
    return JSONResponse(out) if out is not None else Response(status_code=202)


@app.get("/mcp", include_in_schema=False)
def mcp_get():
    return Response(status_code=405, headers={"Allow": "POST"})


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    return FileResponse(ROOT / "web" / "sw.js", media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest():
    return FileResponse(ROOT / "web" / "manifest.webmanifest", media_type="application/manifest+json")


# 앱 아이콘(11.13.) — 브라우저 탭(favicon)·아이폰 홈 화면·안드로이드 마스크 아이콘. tools/make_icons.py로 생성
ICONS = {"icon-192.png", "icon-512.png", "icon-maskable-192.png", "icon-maskable-512.png",
         "apple-touch-icon.png", "favicon-32.png", "favicon.ico"}


def _icon_route(path: str, name: str):
    def f():
        return FileResponse(ROOT / "web" / name, media_type="image/x-icon" if name.endswith(".ico") else "image/png",
                            headers={"Cache-Control": "public, max-age=86400"})
    app.add_api_route(path, f, methods=["GET"], include_in_schema=False, name=f"icon:{path}")


for _n in sorted(ICONS):
    _icon_route("/" + _n, _n)
_icon_route("/apple-touch-icon-precomposed.png", "apple-touch-icon.png")   # 카카오톡 등 인앱 브라우저·구형 iOS가 찾는 이름


# 화면(HTML)은 매번 서버에 새 버전인지 물어봄(11.15.) — Cache-Control이 없으면 휴대폰 브라우저가
# 마지막 수정 시각으로 추측해 한동안 예전 화면을 보여 줘서, 배포 뒤에도 바뀐 화면이 바로 안 보였음
_NO_CACHE = {"Cache-Control": "no-cache"}


@app.get("/gov")
def gov_page():
    return FileResponse(ROOT / "web" / "gov.html", headers=_NO_CACHE)


@app.get("/partner")
def partner_page():
    return FileResponse(ROOT / "web" / "partner.html", headers=_NO_CACHE)


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html", headers=_NO_CACHE)


@app.get("/admin")
def admin_page():
    return FileResponse(ROOT / "web" / "admin.html", headers=_NO_CACHE)
