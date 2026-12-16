"""운영자·지자체 담당자용 Layer 2 편집 — 선포 추가, 기한 추가·연장, 새 재난 만들기 (11.11.)

기획서 운영 2단계('지자체 재난 담당자가 추가 지원과 선포 범위를 직접 입력, 운영자는 검토만')의 첫 구현.
- kb/events.json은 원문 대조를 마친 기본값으로 두고, 화면에서 승인한 변경은 data/layer2_edits.json에 순서대로 쌓는다.
- 미리보기 → 승인(승인자 이름 필수) → 반영. 반영 기록은 지우지 않고 '되돌림' 표시만 한다(감사 기록).
- 판정 로직은 그대로 — 엔진은 기본값 위에 승인된 변경을 얹어 읽을 뿐이다.
"""
from __future__ import annotations

import copy
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
from match import (AVAILABLE, Profile, _PREVIEW, crisis_of, edits_path, load_edits, load_kb, match,  # noqa: E402
                   special_zone, zone_until)

KST = timezone(timedelta(hours=9))
HAZARDS = ("호우", "태풍", "대설", "지진", "강풍", "풍랑", "해일", "한파", "기타", "산불")
# 2026 거제·통영 재난에만 해당하는 조치(국세청 직권 연장, 거제·통영 자체 지원) — 새 재난에는 기본 제외
LOCAL_ONLY = ["T01", "T02", "T03", "L01", "L02", "L03", "L04"]
SAMPLE = {"is_resident": True, "is_owner": True, "is_tenant": False, "household_size": 2}
# 자연재난이 아닌 유형 — 새 재난을 만들 때 쓰는 기본 설정(11.11.). 지정 기간이 있는 위기(고용위기)는 별도 PR
SOC_PRICE = {"title": "행정안전부고시 제2026-18호 「사회재난 생활안정지원 항목별 단가」 — 주거비는 자연재난 복구비용 산정기준, 세입자 600만 원·교육비 100만 원",
             "url": "https://www.law.go.kr/LSW/flDownload.do?flSeq=162637617", "date": "2026-11-10", "official": True}
SOC_RULE = {"title": "행정안전부고시 제2026-16호 사회재난 운영지침 제2조 — 특별재난지역으로 선포된 사회재난에 적용",
            "url": "https://www.law.go.kr/LSW/flDownload.do?flSeq=162621323", "date": "2026-11-10", "official": True}
_TODO = {"verification": {"status": "todo", "sources": [SOC_RULE],
                          "note": "이 재난에도 적용된다는 정부 발표를 확인하면 kb/events.json에서 원문 상태를 바꿔요 — 그 전에는 '추가 확인 필요'"}}
_SOC_SHARE = {pid: {"verification": {"status": "verified", "sources": [SOC_PRICE]}} for pid in ("D02B", "D04", "D06")}
_SOC_SHARE.update({pid: dict(_TODO) for pid in ("D01", "D07", "D03", "N01", "G01", "G03", "G04", "G07", "S33", "S26", "S29", "G09", "W01")})
CRISIS = {"산불": {"crisis": "사회재난", "zone_required": True, "damage_types": ["전파", "반파"],
                 "extra_targets": [{"v": "농어업", "label": "농업(작물·가축·시설)"}],
                 "share_programs": _SOC_SHARE, "exclude_programs": list(LOCAL_ONLY) + ["F01"],   # F01은 2025 영남 산불 특별법 전용
                 "program_overrides": [{"program_id": "D01", "name": "사회재난 피해 신고",
                                        "detail": "사회재난은 「사회재난 구호 및 복구 비용 부담기준 등에 관한 규정」에 따른 피해 신고 — 신고 기간은 시·군 공고 확인",
                                        "verification": {"status": "verified", "sources": [SOC_RULE]}}],
                 "caveats": ["사회재난 지원은 특별재난지역으로 선포된 시·군에만 적용돼요(사회재난 운영지침 제2조)",
                             "주거비·세입자·교육비 외 지원은 이 재난에 적용된다는 발표를 확인하기 전이라 '추가 확인 필요'로 보여요",
                             "농업 지원은 평상시 지원율 안내 — 금액은 시·군 농업 부서 조사로 정해져요"],
                 "sample": ("주택", "전파", SAMPLE, "주택 전파(거주 소유자)")}}


def _d(s: str) -> date:
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        raise ValueError(f"날짜 형식이 아니에요: {s!r} (예: 2026-09-04)")


def _source(src: dict | None) -> dict:
    src = src or {}
    title = (src.get("title") or "").strip()
    if not title:
        raise ValueError("근거(공고·보도자료 제목)를 넣어 주세요 — 근거 없는 변경은 반영하지 않아요")
    url = (src.get("url") or "").strip()
    if url and not re.match(r"^https?://", url):
        raise ValueError("근거 주소는 http(s)로 시작해야 해요")
    return {"title": title, "url": url, "date": src.get("date") or "", "official": bool(src.get("official"))}


def _verification(src: dict) -> dict:
    return {"status": "verified" if src["official"] else "press_only", "sources": [src],
            "note": "운영자 화면에서 승인·반영" + ("" if src["official"] else " — 공식 원문 대조 전(보도 기준)")}


def _scope(ev: dict, scope: list) -> list[dict]:
    if not scope:
        raise ValueError("선포 지역을 하나 이상 골라 주세요")
    out = []
    for s in scope:
        code = str(s.get("sigungu_code", ""))
        area = ev["areas"].get(code)
        if not area:
            raise ValueError(f"이 재난에 등록되지 않은 시·군이에요: {code}")
        emd = s.get("emd", "*")
        if emd != "*":
            emd = [e for e in emd if e]
            if not emd:
                raise ValueError(f"{area['sigungu']}: 읍·면·동을 고르거나 '전역'으로 해 주세요")
            bad = [e for e in emd if e not in area["emd"]]
            if bad:
                raise ValueError(f"{area['sigungu']}에 없는 읍·면·동: {', '.join(bad)}")
        out.append({"sigungu_code": code, "emd": emd})
    return out


def normalize(kind: str, event_id: str, data: dict, seq: int | None = None) -> tuple[str, dict]:
    """입력 검증 + 엔진 형식으로 정리. 문제가 있으면 ValueError(화면에 그대로 보여 줄 문장)."""
    programs, events = load_kb()
    if kind == "event":
        name = (data.get("name") or "").strip()
        if not name:
            raise ValueError("재난 이름을 넣어 주세요")
        if any(e["name"].strip() == name for e in events.values()):   # 11.13. 같은 재난을 두 번 만들던 문제(승인 두 번 클릭 등)
            raise ValueError(f"같은 이름의 재난이 이미 있어요: {name}")
        hazard = data.get("hazard") or "기타"
        if hazard not in HAZARDS:
            raise ValueError(f"재난 유형은 {', '.join(HAZARDS)} 중 하나예요")
        start, end = _d(data.get("start")), _d(data.get("end"))
        if end < start:
            raise ValueError("종료일이 시작일보다 빨라요")
        areas = {}
        for a in data.get("areas") or []:
            code, nm = str(a.get("sigungu_code", "")).strip(), (a.get("sigungu") or "").strip()
            if not re.fullmatch(r"\d{5}", code) or not nm:
                raise ValueError("시·군은 '5자리 코드 + 이름'으로 넣어 주세요 (예: 47110 포항시)")
            areas[code] = {"sigungu": nm, "emd": [e.strip() for e in a.get("emd") or [] if e.strip()]}
        if not areas:
            raise ValueError("대상 시·군을 하나 이상 넣어 주세요")
        eid = f"EV-{start.strftime('%Y-%m')}-ADM{seq or 0}"
        if hazard in CRISIS:   # 자연재난이 아닌 유형(사회재난 등) — 유형별 기본 설정을 얹고, 피해 신고 기한은 시·군 공고로
            c = {k: v for k, v in copy.deepcopy(CRISIS[hazard]).items() if k != "sample"}
            ev = {"id": eid, "name": name, "demo": True, "hazard": hazard,
                  "program_overrides": [], "exclude_programs": [], "deadlines": [], **c,
                  "demo_note": f"운영자 화면에서 추가한 {hazard}({c['crisis']})예요 — 선포마다 근거와 원문 확인 상태를 함께 표시해요."
                               + (" 사회재난 지원은 특별재난지역으로 선포돼야 시작돼요." if c.get("zone_required") else ""),
                  "period": {"start": start.isoformat(), "end": end.isoformat()}, "areas": areas,
                  "declarations": [], "presets": [], "changes_from": start.isoformat()}
            return eid, ev
        report = (end + timedelta(days=10)).isoformat()
        ev = {"id": eid, "name": name, "demo": True, "hazard": hazard,
              "demo_note": "운영자 화면에서 추가한 재난이에요 — 선포·기한마다 근거와 원문 확인 상태를 함께 표시해요. "
                           "금액은 현행 고시 단가라 당시 지급액과 다를 수 있어요.",
              "period": {"start": start.isoformat(), "end": end.isoformat()}, "areas": areas,
              "declarations": [], "program_overrides": [], "exclude_programs": list(LOCAL_ONLY),
              "deadlines": [{"id": "DL-REPORT-DEFAULT", "program_id": "D01", "rule": "재난 종료일부터 10일 이내",
                             "date": report, "applies_to": {"sigungu_code": "*"},
                             "note": "규정상 기본 기한 — 시·군별 연장 공고는 운영자 화면에서 추가",
                             "verification": {"status": "todo",
                                              "basis": "자연재난 구호 및 복구 비용 부담기준 등에 관한 규정 제9조제2항"}}],
              "presets": [], "changes_from": start.isoformat()}
        return eid, ev
    ev = events.get(event_id)
    if not ev:
        raise ValueError(f"등록되지 않은 재난이에요: {event_id}")
    src = _source(data.get("source"))
    if kind == "declaration":
        day = _d(data.get("date"))
        if day < _d(ev["period"]["start"]):
            raise ValueError("선포일이 재난 시작일보다 빨라요")
        label, verb = ev.get("zone_label", "특별재난지역"), ev.get("zone_verb", "선포")
        typ = (data.get("type") or "").strip() or f"{label} {verb}"
        n = len(ev["declarations"]) + 1
        out = {"id": f"DEC-{n}" if not any(d["id"] == f"DEC-{n}" for d in ev["declarations"]) else f"DEC-ADM{seq}",
               "date": day.isoformat(), "type": typ, "scope": _scope(ev, data.get("scope") or []),
               "verification": _verification(src)}
        if data.get("until"):   # 지정 기간 끝(고용위기 지정·연장) — 이 날까지 신청해야 우대(11.11.)
            until = _d(data["until"])
            if until < day:
                raise ValueError("지정 기간 끝이 지정일보다 빨라요")
            out["until"] = until.isoformat()
        elif ev.get("zone_deadline"):
            raise ValueError(f"{verb} 기간이 끝나는 날을 넣어 주세요 — 이 날이 우대 지원의 신청 기한이에요")
        return event_id, out
    if kind == "deadline":
        pid = data.get("program_id") or "D01"
        if pid not in programs:
            raise ValueError(f"지식베이스에 없는 지원이에요: {pid}")
        day = _d(data.get("date"))
        if day < _d(ev["period"]["end"]):
            raise ValueError("기한이 재난 종료일보다 빨라요")
        codes = data.get("sigungu_code") or "*"
        if codes != "*":
            codes = [c for c in codes if c]
            bad = [c for c in codes if c not in ev["areas"]]
            if not codes or bad:
                raise ValueError("적용 시·군을 다시 골라 주세요")
        sup = data.get("supersedes") or None
        if sup and not any(dl["id"] == sup for dl in ev["deadlines"]):
            raise ValueError(f"바꿀 기존 기한이 없어요: {sup}")
        out = {"id": f"DL-ADM{seq or 0}", "program_id": pid, "date": day.isoformat(),
               "applies_to": {"sigungu_code": codes}, "note": (data.get("note") or "").strip() or None,
               "announced": (data.get("announced") or src.get("date") or None), "verification": _verification(src)}
        if sup:
            out["supersedes"] = sup
        return event_id, {k: v for k, v in out.items() if v is not None}
    raise ValueError(f"알 수 없는 변경 종류예요: {kind}")


def _now() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M")


def _read() -> dict:
    p = edits_path()
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"items": []}


def _write(doc: dict) -> None:
    p = edits_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)   # 쓰다가 끊겨도 반쯤 쓴 파일이 남지 않게


def _next_seq() -> int:
    return max([it["seq"] for it in load_edits()] or [0]) + 1


def preview(kind: str, event_id: str, data: dict, conn=None) -> dict:
    """반영하지 않고 결과만 — 선포라면 새로 범위에 들어오는 읍·면·동, 예시 주민의 지원 변화, 영향받는 구독자·조회 수."""
    seq = _next_seq()
    eid, item = normalize(kind, event_id, data, seq)
    out = {"kind": kind, "event_id": eid, "item": item, "warnings": []}
    if kind != "declaration":
        if kind == "deadline":
            _, events = load_kb()
            if not item.get("supersedes") and any(dl["program_id"] == item["program_id"] for dl in events[eid]["deadlines"]):
                out["warnings"].append("같은 지원의 기한이 이미 있어요 — 연장이라면 '바꿀 기존 기한'을 골라 주세요")
        return out
    _, before = load_kb()
    ev0, day = before[eid], _d(item["date"])
    token = _PREVIEW.set(({"seq": seq, "kind": kind, "event_id": eid, "data": item},))
    try:
        _, after = load_kb()
        ev1 = after[eid]
        newly = []
        for s in item["scope"]:
            area = ev0["areas"][s["sigungu_code"]]
            emds = (area["emd"] or [""]) if s["emd"] == "*" else s["emd"]
            for e in emds:
                if not special_zone(ev0, s["sigungu_code"], e, day) and special_zone(ev1, s["sigungu_code"], e, day):
                    newly.append(f"{area['sigungu']} {e}".strip() if e else f"{area['sigungu']} 전역")
        s0 = item["scope"][0]
        area0 = ev0["areas"][s0["sigungu_code"]]
        emd0 = "" if s0["emd"] == "*" and not area0["emd"] else (s0["emd"][0] if s0["emd"] != "*" else area0["emd"][0])
        c = CRISIS.get(crisis_of(ev0))
        dmg0 = (ev0.get("damage_types") or ["침수"])[0]   # 재난별 피해 유형(예: 산불은 전파)
        tgt, dmg, extra, who = c["sample"] if c else ("주택", dmg0, SAMPLE, f"주택 {dmg0}(거주 소유자)")
        prof = Profile(s0["sigungu_code"], emd0, tgt, dmg, extra)
        ok1 = {r.program_id: r.name for r in match(prof, eid, day) if r.status == AVAILABLE}
        u1 = zone_until(ev1, s0["sigungu_code"], emd0, day)
    finally:
        _PREVIEW.reset(token)
    ok0 = {r.program_id for r in match(prof, eid, day) if r.status == AVAILABLE}
    u0 = zone_until(ev0, s0["sigungu_code"], emd0, day)
    out["newly_in_zone"] = newly
    out["sample"] = {"who": f"{area0['sigungu']} {emd0 or '전역'} {who}",
                     "before": len(ok0), "after": len(ok1), "new": [n for p, n in ok1.items() if p not in ok0]}
    if u1 and (not u0 or u1["until"] > u0["until"]):   # 지정 기간 연장 — 신청 기한이 함께 늘어남
        out["until_change"] = {"from": u0["until"] if u0 else None, "to": u1["until"]}
    if not newly and "until_change" not in out:
        out["warnings"].append("이미 선포 범위에 있는 지역이에요 — 새로 범위에 들어오는 읍·면·동이 없어요")
    if conn is not None and eid == "EV-2026-08-GN-RAIN":
        rows = conn.execute("SELECT profile FROM subscribers").fetchall()
        hit = 0
        for (prof_json,) in rows:
            p = json.loads(prof_json)
            if not special_zone(ev0, p["sigungu_code"], p.get("emd") or "", day) and \
                    any(s["sigungu_code"] == p["sigungu_code"] and (s["emd"] == "*" or (p.get("emd") or "") in s["emd"])
                        for s in item["scope"]):
                hit += 1
        out["subscribers"] = hit
    return out


def apply(kind: str, event_id: str, data: dict, approver: str) -> dict:
    approver = (approver or "").strip()
    if not approver:
        raise ValueError("승인자 이름을 넣어 주세요 — 누가 반영했는지 기록해요")
    seq = _next_seq()
    eid, item = normalize(kind, event_id, data, seq)
    doc = _read()
    doc["items"].append({"seq": seq, "kind": kind, "event_id": eid, "data": item, "approver": approver, "at": _now()})
    _write(doc)
    return {"seq": seq, "event_id": eid, "item": item}


def undo(seq: int, approver: str) -> dict:
    approver = (approver or "").strip()
    if not approver:
        raise ValueError("되돌리는 사람 이름을 넣어 주세요")
    doc = _read()
    it = next((x for x in doc["items"] if x["seq"] == seq), None)
    if not it or it.get("undone"):
        raise ValueError("되돌릴 수 있는 변경이 아니에요")
    if it["kind"] == "event" and any(x["event_id"] == it["event_id"] and not x.get("undone") and x["seq"] != seq
                                     for x in doc["items"]):
        raise ValueError("이 재난에 추가한 선포·기한을 먼저 되돌려 주세요")
    it["undone"] = {"by": approver, "at": _now()}
    _write(doc)
    return {"seq": seq}


def summary() -> dict:
    programs, events = load_kb()
    evs = []
    for e in events.values():
        evs.append({"id": e["id"], "name": e["name"], "demo": bool(e.get("demo")), "hazard": e.get("hazard", "호우"),
                    "period": e["period"],
                    "areas": [{"sigungu_code": k, "sigungu": v["sigungu"], "emd": v["emd"]} for k, v in e["areas"].items()],
                    "crisis": crisis_of(e), "zone_verb": e.get("zone_verb", "선포"),
                    "declarations": [{"id": d["id"], "date": d["date"], "type": d["type"], "scope": d["scope"], "until": d.get("until"),
                                      "status": d["verification"]["status"], "by": d.get("_by")} for d in e["declarations"]],
                    "deadlines": [{"id": d["id"], "program_id": d["program_id"], "name": programs[d["program_id"]]["name"],
                                   "date": d["date"], "applies_to": d["applies_to"]["sigungu_code"],
                                   "supersedes": d.get("supersedes"), "status": d["verification"]["status"],
                                   "by": d.get("_by")} for d in e["deadlines"]]})
    return {"events": evs, "log": list(reversed(_read()["items"]))[:50],
            "programs": [{"id": p["id"], "name": p["name"]} for p in programs.values()], "hazards": list(HAZARDS)}
