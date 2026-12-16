"""재난지원 내비게이터 — 규칙 기반 매칭 엔진 (MVP 프로토타입)

AI는 매칭에 관여하지 않는다. Layer 1(제도) x Layer 2(재난별 적용) x 사용자 피해 정보를
결정적 규칙으로 결합해 세 가지 상태로 분류한다.
  - 현재 확인 가능 / 추가 확인 필요 / 조건 변경 시 재확인
"""
from __future__ import annotations

import contextvars
import copy
import json
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

KB = Path(__file__).resolve().parent.parent / "kb"
# 운영자 화면에서 승인한 Layer 2 변경(선포 추가·기한 연장·새 재난) — 배포(kb/ 덮어쓰기)에도 남도록 data/에 따로 둠 (11.11.)
EDITS_DEFAULT = Path(__file__).resolve().parent.parent / "data" / "layer2_edits.json"
_PREVIEW = contextvars.ContextVar("layer2_preview", default=())   # 미리보기용 임시 변경(저장하지 않음)


def edits_path() -> Path:
    return Path(os.environ.get("LAYER2_EDITS") or EDITS_DEFAULT)


def load_edits() -> list[dict]:
    p = edits_path()
    if not p.exists():
        return []
    return json.loads(p.read_text(encoding="utf-8")).get("items", [])


def apply_edits(events: dict, items) -> dict:
    """kb/events.json(검증된 기본) 위에 운영자 승인 변경을 순서대로 얹음. 되돌린 항목은 건너뜀."""
    for it in items:
        if it.get("undone"):
            continue
        kind, eid, data = it["kind"], it["event_id"], copy.deepcopy(it["data"])
        if kind == "event":
            events.setdefault(eid, data)
            continue
        ev = events.get(eid)
        if ev is None:
            continue
        data["_by"] = {"seq": it["seq"], "approver": it.get("approver"), "at": it.get("at")}
        if kind == "declaration":
            ev["declarations"] = sorted(ev["declarations"] + [data], key=lambda d: d["date"])
        elif kind == "deadline":
            ev["deadlines"] = ev["deadlines"] + [data]
    return events

AVAILABLE = "현재 확인 가능"
NEED_INFO = "추가 확인 필요"
RECHECK = "조건 변경 시 재확인"


@dataclass
class Profile:
    sigungu_code: str            # 예: "48220"(통영시)
    emd: str                     # 예: "광도면"
    target: str                  # "주택" | "사업장"
    damage_type: str             # "침수" | "반파" | "전파" | "유실" | "파손"
    extra: dict = field(default_factory=dict)  # 정밀 조건(bool): is_householder, is_owner, is_business ...


def limits_for(p: dict, sigungu: str) -> list[str]:
    """공통 제한 + 그 시군구에만 해당하는 안내(예: 통영시 재산세 감면 방식 — 통영시 회신 10.30.)."""
    return list(p.get("limits", [])) + list(p.get("area_limits", {}).get(sigungu, []))


@dataclass
class Result:
    program_id: str
    name: str
    status: str
    reasons: list[str]
    deadline: str | None = None
    d_day: int | None = None
    verified: bool = False
    issuer: str = "중앙"
    update: str | None = None   # 재난별 변경 공고(verified만)
    deadline_verified: bool = True   # False면 언론 보도 기준 기한(공고 원문 대조 전) — 화면에 '보도 기준' 표시
    deadline_note: str | None = None  # 기한에 붙는 안내(예: 거제 추가 신고 기간은 지급 '검토')
    blocked: str | None = None       # 선행 수급 조건 미충족 사유(plan의 '조건이 안 맞아 빠진 지원'용)


KST = timezone(timedelta(hours=9))


def today_kst() -> date:
    """한국 날짜 — 서버가 UTC면 새벽 0~9시에 date.today()가 전날이 되어 '오늘' 기준 D-day가 하루 밀리던 문제(11.1. 점검)."""
    return datetime.now(KST).date()


def load_kb():
    programs = json.loads((KB / "programs.json").read_text(encoding="utf-8"))["programs"]
    events = json.loads((KB / "events.json").read_text(encoding="utf-8"))["events"]
    evs = {e["id"]: e for e in events}
    extra = list(_PREVIEW.get())
    items = load_edits() + extra
    return {p["id"]: p for p in programs}, (apply_edits(evs, items) if items else evs)


def _d(s: str) -> date:
    return date.fromisoformat(s)


def crisis_of(event: dict) -> str:
    """재난(위기) 유형 — 기본 자연재난. 고용위기처럼 다른 유형은 Layer 1에서 같은 유형의 제도만 판정(11.11. 확장)."""
    return event.get("crisis", "자연재난")


def zone_words(event: dict) -> tuple[str, str]:
    """화면·사유 문구 — (구역 이름, 동사). 자연재난: ('특별재난지역', '선포'), 고용위기: ('고용위기 선제대응지역', '지정')."""
    return event.get("zone_label", "특별재난지역"), event.get("zone_verb", "선포")


def _active(dec: dict, as_of: date) -> bool:
    """as_of에 효력이 있는 선포·지정 — 발표일 이후이고, 지정 기간 끝(until)이 있으면 그날까지."""
    return _d(dec["date"]) <= as_of and (not dec.get("until") or as_of <= _d(dec["until"]))


def zone_until(event: dict, sigungu: str, emd: str, as_of: date) -> dict | None:
    """내 지역을 덮는 유효한 지정 중 가장 늦게 끝나는 것 — 지정 기간 연장 공고가 나오면 신청 기한이 같이 늘어남."""
    decs = [d for d in event["declarations"] if d.get("until") and _active(d, as_of) and _scope_hit(d["scope"], sigungu, emd)]
    return max(decs, key=lambda d: d["until"]) if decs else None


def _scope_hit(scope: list[dict], sigungu: str, emd: str) -> bool:
    for s in scope:
        if s["sigungu_code"] != sigungu:
            continue
        if s["emd"] == "*" or emd in s["emd"]:
            return True
    return False


def special_zone(event: dict, sigungu: str, emd: str, as_of: date) -> str | None:
    """as_of 시점까지 발표된 선포 중 사용자 지역을 포함하는 첫 선포 id."""
    for dec in sorted(event["declarations"], key=lambda d: d["date"]):
        if _active(dec, as_of) and _scope_hit(dec["scope"], sigungu, emd):
            return dec["id"]
    return None


def zone_info(event: dict, sigungu: str, emd: str, as_of: date) -> dict:
    """결과 화면 상단 배너용 — 내 동네가 as_of 시점에 특별재난지역인지, 언제 어떤 선포로 포함됐는지."""
    decs = sorted(event["declarations"], key=lambda d: d["date"])
    if emd:
        hit = next((d for d in decs if _active(d, as_of) and _scope_hit(d["scope"], sigungu, emd)), None)
    else:  # 읍면동을 모르면 시·군 전역 선포일 때만 '해당'으로 판단
        hit = next((d for d in decs if _active(d, as_of)
                    and any(s["sigungu_code"] == sigungu and s["emd"] == "*" for s in d["scope"])), None)
    until = zone_until(event, sigungu, emd, as_of) if hit else None
    ended = None if hit else next((d for d in reversed(decs) if d.get("until") and _d(d["until"]) < as_of
                                   and _scope_hit(d["scope"], sigungu, emd or "")), None)
    label, verb = zone_words(event)
    return {"declared": hit is not None,
            "label": label, "verb": verb,
            "until": until["until"] if until else None,      # 지정 기간 끝(고용위기) — 연장 공고 반영
            "until_d_day": (_d(until["until"]) - as_of).days if until else None,
            "ended": ended["until"] if ended else None,       # 지정 기간이 끝난 경우 그 날짜(연장 공고 전)
            "declaration_id": hit["id"] if hit else None,
            "date": hit["date"] if hit else None,
            "type": hit.get("type") if hit else None,
            "emd_known": bool(emd),
            "whole_sigungu": bool(hit) and any(s["sigungu_code"] == sigungu and s["emd"] == "*" for s in hit["scope"])}


def deadline(event: dict, program_id: str, sigungu: str, as_of: date) -> dict | None:
    """as_of 시점에 유효한 기한. 연장 공고(supersedes)가 발표됐으면 그것을 우선."""
    cands = []
    for dl in event.get("deadlines", []):
        if dl["program_id"] != program_id:
            continue
        if _d(dl.get("announced", "1900-01-01")) > as_of:
            continue
        codes = dl["applies_to"]["sigungu_code"]
        if codes == "*" or sigungu == codes or (isinstance(codes, list) and sigungu in codes):
            cands.append(dl)
    superseded = {c.get("supersedes") for c in cands}
    cands = [c for c in cands if c["id"] not in superseded]
    return max(cands, key=lambda c: c["date"]) if cands else None


def _match_list(rule, value) -> bool:
    return rule == "*" or value in rule


def _apply_prerequisites(out: list[Result], programs: dict, profile: Profile) -> None:
    """선행 수급 조건(relations.requires)을 목록 판정에도 반영.
    예: 건강보험료 경감(S33)은 재난지원금 수급자·소상공인만 — 전에는 '받을 수 있는 조합'에서만 빠지고
    '지원 목록'에는 '현재 확인 가능'으로 남아 두 화면이 서로 달랐음(10.31. 점검)."""
    status = {r.program_id: r.status for r in out}
    for r in out:
        if r.status == RECHECK:
            continue
        for rel in programs[r.program_id].get("relations", []):
            if rel["type"] != "requires":
                continue
            ok = any(status.get(x) == AVAILABLE for x in rel["any_of"]) or profile.extra.get(rel.get("or_extra")) is True
            pending = any(status.get(x) == NEED_INFO for x in rel["any_of"])
            if ok:
                continue
            if pending:
                if r.status == AVAILABLE:
                    r.status = NEED_INFO
                r.reasons.append(f"추가 확인: {rel['note']}")
            else:
                r.blocked = rel["note"]


def match(profile: Profile, event_id: str, as_of: date, include_unverified: bool = True,
          mvp_only: bool = False, keep_blocked: bool = False) -> list[Result]:
    programs, events = load_kb()
    ev = events[event_id]
    if profile.sigungu_code not in ev["areas"]:
        return []
    zone = special_zone(ev, profile.sigungu_code, profile.emd, as_of)
    kind = crisis_of(ev)
    zlabel, verb = zone_words(ev)   # (requires 루프의 label과 이름이 겹치지 않게)
    zuntil = zone_until(ev, profile.sigungu_code, profile.emd, as_of) if ev.get("zone_deadline") else None
    # 다른 위기 유형의 제도를 이 재난에 그대로 쓰는 경우(예: 산불 = 사회재난인데 주거비·간접지원은 자연재난 기준과 같음)
    # — 재난별 근거(verification)를 Layer 2에 두고, 근거가 원문 확인 전이면 '추가 확인'으로 (11.11.)
    share = ev.get("share_programs", {})
    all_zone = bool(ev.get("zone_required"))   # 사회재난 생활안정지원은 특별재난지역 선포 때만(운영지침 제2조)
    out: list[Result] = []
    skip = set(ev.get("exclude_programs", []))   # 다른 재난에만 해당하는 조치(예: 특정 재난 국세 직권 연장) — Layer 2에서 끔
    for pid, p in programs.items():  # 선행 조건 판정을 위해 전체를 먼저 판정하고, MVP 필터는 마지막에
        if pid in skip:
            continue
        if kind not in p.get("crisis", ["자연재난"]) and pid not in share:
            continue   # 다른 위기 유형의 제도(예: 호우 재난에 고용위기 지원)는 판정하지 않음
        if p.get("announced") and as_of < _d(p["announced"]):
            continue   # 아직 발표 전인 지원(예: 10.30. 공지된 통영 이재민 의료급여)은 그 전 기준일에 안내하지 않음
        el = p["eligibility"]
        if not _match_list(el["targets"], profile.target):
            continue
        if not _match_list(el["damage_types"], profile.damage_type):
            continue
        areas = p.get("areas", "*")
        if areas != "*" and profile.sigungu_code not in areas:
            continue  # 지자체 지원은 주소(시군구) 기준
        reasons = ([f"피해 대상 '{profile.target}', 피해 유형 '{profile.damage_type}' 일치"]
                   if kind == "자연재난" and profile.damage_type != "해당없음" else [f"대상 '{profile.target}' 일치"])
        status = AVAILABLE
        if el.get("special_zone") or (all_zone and pid != "D01"):   # 피해 신고는 선포 전에도 받음 — 선포 판단의 근거(11.13.)
            if zone:
                reasons.append(f"{zlabel}({zone}) 포함")
            else:
                status = RECHECK
                reasons.append(f"{zlabel} {verb} 시 적용 — 현재 {verb} 범위 밖")
        if not all(profile.extra.get(k) is True for k in el.get("only_if_true", [])):
            continue  # 직업별 지원(공무원 재난부조금 등) — 그 직업이라고 고른 사람에게만(11.25.)
        if any(profile.extra.get(k) is False for k in el.get("exclude_if_false", [])):
            continue  # 예: 실거주 아님 → 이재민 구호·공공요금 감면 제외
        missing = []
        excluded = False
        for key, label in el.get("requires", {}).items():
            v = profile.extra.get(key)
            if v is None:
                missing.append(label)
            elif v is False:
                excluded = True
        if excluded:
            continue
        if missing and status == AVAILABLE:
            status = NEED_INFO
        reasons += [f"추가 확인: {m}" for m in missing]
        verified = p["verification"]["status"] == "verified"
        if pid in share:   # 이 재난에 적용된다는 근거의 확인 상태가 우선
            verified = verified and share[pid]["verification"]["status"] == "verified"
        if not verified and not include_unverified:
            continue
        if not verified and status == AVAILABLE:  # 원문(공고) 대조 전 → 확정 표시 대신 추가 확인
            status = NEED_INFO
            reasons.append("추가 확인: 공고 원문 확인 전 — 담당 기관에 문의")
        r = Result(pid, p["name"], status, reasons, verified=verified, issuer=p.get("issuer", "중앙"))
        for o in ev.get("program_overrides", []):
            if o["program_id"] != pid:
                continue
            if o.get("from") and as_of < _d(o["from"]):
                continue   # 기준일에는 아직 발표 전인 변경(예: 10/6 보도된 특례를 8/25 기준으로 보여 주지 않음, 11.13.)
            if o["verification"]["status"] == "verified":
                r.update = o["detail"]
                if o.get("name"):   # 재난별 이름(예: 산불은 사회재난 피해 신고)
                    r.name = o["name"]
            elif o.get("show_press"):   # 보도로만 확인한 재난별 상향(예: 산불 농업 지원율) — '보도 기준'을 붙여 안내(11.11.)
                r.update = "(보도 기준) " + o["detail"]
        dl = deadline(ev, pid, profile.sigungu_code, as_of)
        if dl:
            r.deadline = dl["date"]
            r.d_day = (_d(dl["date"]) - as_of).days
            r.deadline_verified = dl["verification"]["status"] == "verified"
            r.deadline_note = dl.get("note")
        elif zuntil and el.get("special_zone") and status != RECHECK and p.get("zone_deadline", True):
            # 고용위기: 우대 지원은 '지정 기간 중 신청'(고시 별표 2) → 지정 기간 끝이 곧 신청 기한. 연장 공고가 나오면 함께 늘어남
            r.deadline = zuntil["until"]
            r.d_day = (_d(zuntil["until"]) - as_of).days
            r.deadline_verified = zuntil["verification"]["status"] == "verified"
            r.deadline_note = f"{zlabel} 지정 기간 안에 신청해야 우대 적용"
        out.append(r)
    _apply_prerequisites(out, programs, profile)
    if not keep_blocked:
        out = [r for r in out if not r.blocked]
    if mvp_only:
        out = [r for r in out if programs[r.program_id].get("mvp")]
    order = {AVAILABLE: 0, NEED_INFO: 1, RECHECK: 2}
    return sorted(out, key=lambda r: (order[r.status], r.program_id))


def changes(profile: Profile, event_id: str, before: date, after: date, mvp_only: bool = False) -> list[dict]:
    """두 시점 사이 상태 변화 → 알림 후보 (새로 해당 / 기한 변경)."""
    a = {r.program_id: r for r in match(profile, event_id, before, mvp_only=mvp_only)}
    b = {r.program_id: r for r in match(profile, event_id, after, mvp_only=mvp_only)}
    notes = []
    for pid, rb in b.items():
        ra = a.get(pid)
        if rb.status in (AVAILABLE, NEED_INFO) and (ra is None or ra.status == RECHECK):
            notes.append({"type": "새로 해당되는 지원", "program_id": pid, "name": rb.name})
        elif ra and ra.deadline and rb.deadline and ra.deadline != rb.deadline:
            notes.append({"type": "기한 변경", "program_id": pid, "name": rb.name,
                          "from": ra.deadline, "to": rb.deadline, "verified": rb.deadline_verified})
        elif ra and ra.status in (AVAILABLE, NEED_INFO) and rb.status == RECHECK:
            # 지정 기간이 끝나 우대가 빠짐(고용위기) — 자연재난 선포는 기간이 없어 해당 없음
            notes.append({"type": "지정 기간 끝나 빠진 지원", "program_id": pid, "name": rb.name})
    return notes


# ── 수혜 조합 정리 (중복 집계 방지·선행 조건·택일) ────────────────
def _event_amount(ov: dict, base: tuple[int | None, str], profile: Profile) -> tuple[int | None, str]:
    """재난별 당시 지원 기준(Layer 2 amount_overrides) — 지난 재난을 현행 단가로 계산하지 않도록 (11.10.)
    amount: 고정 금액(None이면 '당시 기준 미확인'으로 금액 없음) / by_damage: 피해 유형별 금액 / extra_by_damage: 기본 금액에 더하는 추가 지원"""
    if any(profile.extra.get(k) for k in ov.get("skip_if_extra", [])):
        return base   # 예: 소상공인 기준 상향은 중소기업에 적용하지 않음
    tag = "" if ov["verification"]["status"] == "verified" else " (보도 기준)"
    dt = profile.damage_type
    if "by_damage" in ov:
        v = ov["by_damage"].get(dt)
        return (v, ov["basis"] + tag) if v is not None else (None, ov.get("basis_missing", "당시 기준 미확인"))
    if "extra_by_damage" in ov:
        add = ov["extra_by_damage"].get(dt)
        if add is None or base[0] is None:
            return base
        return base[0] + add, f"{base[1]} + {ov['basis']}{tag}"
    if "amount" in ov:
        return (ov["amount"], ov["basis"] + (tag if ov["amount"] is not None else ""))
    return base


def _amount(p: dict, profile: Profile, ev: dict | None = None) -> tuple[int | None, str]:
    """기준 금액(원)과 산정 근거. 최종 지급액이 아니라 규정·고시상 기준 단가.
    ev에 당시 지원 기준(amount_overrides)이 있으면 그것을 씀 — 지난 재난 시연용."""
    base = _amount_now(p, profile)
    ov = (ev or {}).get("amount_overrides", {}).get(p["id"])
    return _event_amount(ov, base, profile) if ov else base


def _amount_now(p: dict, profile: Profile) -> tuple[int | None, str]:
    a, ex = p.get("amounts") or {}, profile.extra
    if p["id"] == "D05":
        n, days = ex.get("household_size"), a.get("days", {}).get(profile.damage_type)
        if n and days:
            return a["unit_price"] * n * days, f"1인 1일 {a['unit_price']:,}원 × {n}명 × {days}일"
        return None, "가구원 수 입력 시 산정"
    if p["id"] == "D06":
        # 고교 무상교육(2021년 전면 시행) 대상 학교는 수업료가 이미 없어 면제 금액이 생기지 않음 →
        # 수업료를 내는 학교(자율형사립고 등)라고 답한 경우에만 기준 금액으로 셈 (10.31. 점검)
        n = ex.get("high_schoolers")
        if not n:
            return None, "고등학생 수 입력 시 산정"
        if ex.get("hs_tuition_charged") is True:
            return a["unit_price"] * n, f"1인 {a['unit_price']:,}원 × {n}명(1학기, 수업료를 내는 학교)"
        if ex.get("hs_tuition_charged") is False:
            return None, "고교 무상교육 대상 학교라 수업료 부담이 없어 금액 없음"
        return None, "수업료를 내는 학교(자율형사립고 등)면 1인 1학기 100만 원 기준 — 무상교육 대상 학교는 금액 없음, 학교 입력 시 산정"
    if p["id"] == "D03":
        if ex.get("is_sme") or ex.get("is_sme_corp"):
            return a["중소기업"], "업체당 기준(중소기업)"
        return a["소상공인"], "업체당 기준(소상공인, 중소기업은 600만 원)"
    if a.get("unit") == "인" and p["id"].startswith("L"):
        n = ex.get("household_size")
        return (a["unit_price"] * n, f"1인 {a['unit_price']:,}원 × {n}명") if n else (None, "가구원 수 입력 시 산정")
    if p["id"] == "D02B":
        area = ex.get("floor_area_m2")
        if not area:
            return None, "연면적 입력 시 산정"
        bands = [(66, 0), (82, 1), (98, 2), (114, 3), (10**9, 4)]
        row = a["unit_price_by_area"][next(i for lim, i in bands if area < lim)]
        key = "반파" if profile.damage_type == "반파" else "전파·유실"
        return int(row[key] * a["support_rate"]), f"연면적 {row['area']} {key} 단가 {row[key]:,}원 × 지원 30% (별도 융자 60~70%)"
    if a.get("unit") == "세대" and "unit_price" in a:
        return int(a["unit_price"] * a.get("support_rate", 1)), "세대당 기준 단가"
    return None, ""


def plan(profile: Profile, event_id: str, as_of: date, mvp_only: bool = False) -> dict:
    """매칭 결과를 '받을 수 있는 조합'으로 정리.
    - part_of: 같은 지원의 세부·구성요소 → 상위 항목에 묶고 중복 집계하지 않음
    - requires: 선행 수급 조건 미충족 시 제외, 미확정이면 조건부
    - exclusive: 택일 — 기준 금액이 큰 쪽을 추천, 나머지는 선택지로 표시
    """
    programs, events = load_kb()
    kb = json.loads((KB / "programs.json").read_text(encoding="utf-8"))
    res_all = [r for r in match(profile, event_id, as_of, mvp_only=mvp_only, keep_blocked=True)
               if r.status in (AVAILABLE, NEED_INFO)]
    blocked = [{"id": r.program_id, "name": r.name, "note": r.blocked} for r in res_all if r.blocked]
    res = [r for r in res_all if not r.blocked]
    status = {r.program_id: r.status for r in res}
    items, merged, choices = {}, [], []

    # 피해 신고(D01)가 전제인 지원: 신고 기한이 지났으면 신고 여부에 따라 합계 처리 (10.31. 점검, 11.1. 원문 반영)
    #  - reported=False → 국비 재난지원금 확정 합계에서는 빼되, 규정 제8조제3항제3호에 따라 시·군이 지방비로 지원해야 하는
    #    대상이므로 '조건부'로 남김(세부 기준은 시·군이 정함 — 같은 조 제4항) / 미입력 → '신고를 마쳤다는 전제' 표시
    rdl = deadline(events[event_id], "D01", profile.sigungu_code, as_of)
    report_passed = bool(rdl) and _d(rdl["date"]) < as_of
    reported = profile.extra.get("reported")

    for r in res:
        p = programs[r.program_id]
        item = {"id": r.program_id, "name": r.name, "status": r.status, "issuer": r.issuer,
                "verified": r.verified, "conditional": None, "limits": limits_for(p, profile.sigungu_code), "update": r.update,
                "expired": r.d_day is not None and r.d_day < 0, "report_note": None}
        if p.get("needs_report") and report_passed and reported is not True:
            if reported is False and crisis_of(events[event_id]) != "자연재난":   # 지방비 지원 조항은 자연재난 규정 — 사회재난은 시·군 확인
                item["report_note"] = (f"피해 신고 기한({rdl['date']})을 놓침 — 늦은 신고를 받아 주는지는 시·군이 정해요. "
                                       "행정복지센터에 바로 문의하세요")
                item["conditional"] = item["report_note"]
            elif reported is False:
                item["report_note"] = (f"피해 신고 기한({rdl['date']})을 놓침 — 신고기간 안에 신고하지 못해 재난지원금을 받지 못한 경우에도 "
                                       "시·군이 지방비로 지원하도록 정해져 있어요(자연재난 구호 및 복구 비용 부담기준 등에 관한 규정 "
                                       "제8조제3항제3호, 세부 기준은 시·군이 정함). 행정복지센터에 바로 신고·문의하세요")
                item["conditional"] = item["report_note"]   # 확정 합계에서는 빼고, '조건부 포함' 합계에만
            else:
                item["report_note"] = f"피해 신고 기한({rdl['date']}) 안에 신고를 마쳤다는 전제의 금액"
        drop = False
        for rel in p.get("relations", []):
            t = rel["type"]
            if t == "part_of":
                parent = next((w for w in rel["with"] if w in status), None)
                if parent:
                    merged.append({"id": r.program_id, "name": r.name, "into": parent, "note": rel["note"], "issuer": r.issuer})
                    drop = True
            elif t == "requires":
                ok = any(status.get(x) == AVAILABLE for x in rel["any_of"]) or profile.extra.get(rel.get("or_extra")) is True
                pending = any(status.get(x) == NEED_INFO for x in rel["any_of"])
                if not ok and not pending:
                    blocked.append({"id": r.program_id, "name": r.name, "note": rel["note"]})
                    drop = True
                elif not ok:
                    item["conditional"] = rel["note"]
        if drop:
            continue
        item["amount"], item["amount_basis"] = _amount(p, profile, events[event_id])
        items[r.program_id] = item

    # 택일 그룹: 기준 금액 큰 쪽 추천
    for pid in list(items):
        for rel in programs[pid].get("relations", []):
            if rel["type"] != "exclusive" or pid not in items:
                continue
            group = [x for x in [pid] + rel["with"] if x in items]
            if len(group) < 2:
                continue
            best = max(group, key=lambda x: items[x]["amount"] or 0)
            for x in group:
                if x != best:
                    choices.append({"pick": best, "instead_of": x, "name": items[x]["name"], "note": rel.get("note", "")})
                    items.pop(x)

    cash = [i for i in items.values() if i["amount"]]
    return {
        "cash": cash,
        # 신청 기한이 지난 지원은 합계에서 뺌(목록에는 '기한 지남'으로 남김)
        "cash_total_confirmed": sum(i["amount"] for i in cash
                                    if i["status"] == AVAILABLE and not i["conditional"] and i["verified"] and not i["expired"]),
        "cash_total_if_eligible": sum(i["amount"] for i in cash if not i["expired"]),
        "other": [i for i in items.values() if not i["amount"]],
        "merged": merged, "blocked": blocked, "choices": choices,
        "local_count": sum(1 for i in list(items.values()) + merged if i["issuer"] == "지자체"),
        "damage_notes": _damage_caveats(profile),   # 결과 상단에 바로 보여 줄 안내
        "caveats": (kb.get("general_exclusions", []) + _damage_caveats(profile) + [
            "금액은 규정·고시상 기준 단가 — 최종 지급액은 시·군·구 조사와 재난지수 등급(별표 3)으로 확정"])
            if crisis_of(events[event_id]) == "자연재난" else list(events[event_id].get("caveats", [])),
    }


def _damage_caveats(profile: Profile) -> list[str]:
    """주택 '파손'을 고르면 금액이 나오는 지원이 없는 이유를 함께 안내(10.31. 정리)."""
    if profile.target == "주택" and profile.damage_type == "파손":
        return ["호우 피해의 주택 '파손'(소파)은 재난지원금 지원 항목이 없어요 — 소파 지원은 지진 피해에 한정 "
                "(자연재난 구호 및 복구 비용 부담기준 등에 관한 규정 제4조제1항제1호나목). 기둥·벽체·지붕 같은 주요 구조부가 "
                "부서져 수리 없이 살 수 없으면 공무원 조사에서 반파로 정해질 수 있으니 피해 신고는 꼭 하세요"]
    return []


# ── 조건별 비교: "이 정보를 입력하면 무엇이 달라지는가" ─────────────────
AMOUNT_INPUTS = {"household_size": "가구원 수(주민등록상)", "floor_area_m2": "피해 주택 연면적(㎡)",
                 "high_schoolers": "고등학생 자녀 수",
                 "hs_tuition_charged": "고등학생이 수업료를 내는 학교(자율형사립고 등)에 다니는지"}


def compare(profile: Profile, event_id: str, as_of: date, mvp_only: bool = False) -> dict:
    """미입력 정밀 조건마다 '예'/'아니오'일 때의 지원·기준 금액을 비교해 영향이 큰 순으로 정렬."""
    programs, _ = load_kb()
    res = match(profile, event_id, as_of, mvp_only=mvp_only)
    missing: dict[str, str] = {}
    for r in res:
        for k, label in programs[r.program_id]["eligibility"].get("requires", {}).items():
            if profile.extra.get(k) is None:
                missing.setdefault(k, label)

    def ids(pl):
        return {i["id"]: i["name"] for i in pl["cash"] + pl["other"]}

    rows = []
    for k, label in missing.items():
        yes = plan(Profile(profile.sigungu_code, profile.emd, profile.target, profile.damage_type,
                           {**profile.extra, k: True}), event_id, as_of, mvp_only)
        no = plan(Profile(profile.sigungu_code, profile.emd, profile.target, profile.damage_type,
                          {**profile.extra, k: False}), event_id, as_of, mvp_only)
        gained = [n for pid, n in ids(yes).items() if pid not in ids(no)]
        rows.append({"key": k, "question": label, "programs_if_yes": gained,
                     "cash_if_yes": yes["cash_total_if_eligible"], "cash_if_no": no["cash_total_if_eligible"],
                     "delta": yes["cash_total_if_eligible"] - no["cash_total_if_eligible"]})
    rows.sort(key=lambda x: (-x["delta"], -len(x["programs_if_yes"])))

    base = plan(profile, event_id, as_of, mvp_only)
    need_amount = sorted({k for i in base["cash"] + base["other"] for k in AMOUNT_INPUTS
                          if k not in profile.extra and AMOUNT_INPUTS[k] and i.get("amount") is None
                          and _needs_input(i["id"], k)})
    return {"conditions": rows,
            "amount_inputs": [{"key": k, "label": AMOUNT_INPUTS[k]} for k in need_amount]}


def _needs_input(pid: str, key: str) -> bool:
    return (pid, key) in {("D05", "household_size"), ("D02B", "floor_area_m2"), ("D06", "high_schoolers"),
                          ("D06", "hs_tuition_charged"), ("L03", "household_size")}


if __name__ == "__main__":
    p = Profile("48220", "광도면", "주택", "침수", {"is_resident": True})
    for d in ("2026-08-22", "2026-09-05"):
        print(f"\n== {d} 기준: 통영시 광도면 / 주택 / 침수 ==")
        for r in match(p, "EV-2026-08-GN-RAIN", _d(d), mvp_only=True):
            dd = (f" (기한 {r.deadline}, " + (f"D-{r.d_day})" if r.d_day >= 0 else "기한 경과)")) if r.deadline else ""
            v = "" if r.verified else " *미검증"
            print(f"[{r.status}] {r.program_id} {r.name}{dd}{v}")
    print("\n== 알림 (8/22 → 9/5) ==")
    for n in changes(p, "EV-2026-08-GN-RAIN", _d("2026-08-22"), _d("2026-09-05"), mvp_only=True):
        print(n)

    def show(title, prof, d):
        pl = plan(prof, "EV-2026-08-GN-RAIN", _d(d), mvp_only=True)
        print(f"\n== 수혜 조합: {title} ({d}) ==")
        for i in pl["cash"]:
            tag = " (조건부)" if i["conditional"] or i["status"] != AVAILABLE else ""
            tag += "" if i["verified"] else " *원문 확인 전"
            print(f"  [금액] {i['name']} {i['amount']:,}원 — {i['amount_basis']}{tag}")
            for lim in i["limits"]:
                print(f"         · 제한: {lim}")
        print(f"  기준 금액 합계: 원문 확인·조건 충족 {pl['cash_total_confirmed']:,}원 / 미확인·조건부 포함 {pl['cash_total_if_eligible']:,}원")
        print("  [감면·유예·융자·기타] " + ", ".join(f"{i['name']}" + ("(지자체)" if i["issuer"] == "지자체" else "") for i in pl["other"]))
        for m in pl["merged"]:
            print(f"  [세부 항목·합산 안 함] {m['name']} → {m['into']}: {m['note']}")
        for b in pl["blocked"]:
            print(f"  [제외] {b['name']}: {b['note']}")
        print(f"  지자체 지원 {pl['local_count']}건 · 유의: {pl['caveats'][-1]}")

    show("통영 광도면 / 주택 침수 / 2인 가구", Profile("48220", "광도면", "주택", "침수",
         {"is_resident": True, "household_size": 2, "tongyeong_resident_0415": True}), "2026-09-05")
    show("거제 고현동 / 주택 전파 / 소유자 4인·고교생 1·75㎡", Profile("48310", "고현동", "주택", "전파",
         {"is_owner": True, "is_tenant": False, "household_size": 4, "high_schoolers": 1, "has_high_schooler": True,
          "floor_area_m2": 75}), "2026-09-05")


# ── 선포 단계별 비교 (11.10.) ──────────────────────────────
def timeline(profile: Profile, event_id: str, mvp_only: bool = False) -> list[dict]:
    """선포 전 → 각 선포 시점마다 내 조건의 결과가 어떻게 달라지는지.

    시점: 첫 선포 전날, 그리고 선포일마다. 각 시점의 선포 여부·확인 가능 건수·'선포 시 해당' 건수와,
    바로 앞 시점 대비 새로 '확인 가능'이 된 지원 이름을 돌려준다(판정 로직은 match() 그대로)."""
    _, events = load_kb()
    ev = events[event_id]
    decs = sorted(ev["declarations"], key=lambda d: d["date"])
    if not decs:   # 운영자가 막 만든 재난(선포 전) — 비교할 시점이 없음
        return []
    _, verb = zone_words(ev)
    points = [(_d(decs[0]["date"]) - timedelta(days=1), f"{verb} 전", None)]
    points += [(_d(d["date"]), d["type"], d["id"]) for d in decs]
    last = max((d["until"] for d in decs if d.get("until")), default=None)
    if last:   # 지정 기간이 있는 위기(고용위기) — 끝난 다음 날, 연장 공고가 없으면 무엇이 빠지는지
        points.append((_d(last) + timedelta(days=1), f"{verb} 기간 끝난 뒤(연장 공고 전)", None))
    out, prev = [], set()
    for day, label, dec_id in points:
        res = match(profile, event_id, day, mvp_only=mvp_only)
        ok = {r.program_id: r.name for r in res if r.status == AVAILABLE}
        z = zone_info(ev, profile.sigungu_code, profile.emd, day)
        out.append({"date": day.isoformat(), "label": label, "declaration_id": dec_id,
                    "in_zone": z["declared"], "zone_since": z["date"],
                    "this_declaration_hit": bool(dec_id) and z["declaration_id"] == dec_id,
                    "n_available": len(ok), "n_recheck": sum(r.status == RECHECK for r in res),
                    "new": [ok[p] for p in ok if p not in prev] if out else []})
        prev = set(ok)
    return out
