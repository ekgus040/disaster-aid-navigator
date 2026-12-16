"""AI ① 이미지 공고 → 구조화 → 지식베이스와 대조 → 운영자 승인 후 반영.

흐름: CLOVA OCR(이미지 → 텍스트) → 항목 추출(라벨 규칙, 실패 시 CLOVA Studio) → 원문 일치 검증
     → events.json 기한과 비교해 '이미 반영 / 변경 후보 / 신규 후보' 판정 → 운영자가 승인해야 반영.
신청서 원칙: "원문 이미지와 추출 결과를 함께 저장하고, 원문 일치가 확인된 값만 반영"
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVENTS = ROOT / "kb" / "events.json"
LABELS = ["대상 지역", "대상 세목", "당초 납부기한", "변경 납부기한"]
DATE_RE = re.compile(r"(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")


def _today() -> str:
    """한국 날짜(서버 시간대와 무관) — 공고 반영일이 전날로 기록되지 않게."""
    from datetime import datetime, timedelta, timezone
    return datetime.now(timezone(timedelta(hours=9))).date().isoformat()


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _iso(s: str) -> str | None:
    m = DATE_RE.search(s)
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
    except ValueError:  # '2026년 2월 30일' 같은 OCR 오류 — 서버 500 대신 '검증 실패'로(10.31. 점검)
        return None


def _lab(label: str) -> str:
    r"""'대상 지역' → 대\s*상\s*지\s*역 (OCR이 띄어쓰기를 바꿔도 찾음)"""
    return r"\s*".join(re.escape(c) for c in label.replace(" ", ""))


def _known_regions(flat: str) -> list[str]:
    try:
        ev = json.loads(EVENTS.read_text(encoding="utf-8"))["events"][0]
        names = [a["sigungu"] for a in ev["areas"].values()]
    except (OSError, KeyError, ValueError):
        names = []
    hits = [(flat.find(n), n) for n in names if n in flat]
    return [n for _, n in sorted(hits)]


def extract(lines: list[str], llm=None) -> dict:
    """OCR 줄 목록 → 항목. 줄 순서·띄어쓰기가 바뀌어도 되도록 라벨 근처 값 + 전체 검색을 함께 쓴다.
    규칙으로 못 찾은 칸만 CLOVA Studio로 채우고, 모든 값은 원문 일치 검증을 거친다."""
    text = "\n".join(lines)
    flat = " ".join(lines)
    out = {"issuer": None, "regions": [], "item": None, "original": None, "new": None, "note": None, "method": "rule"}
    m = re.search(r"([가-힣]+(?:지방국세청|국세청|시청|군청|도청))", flat)
    out["issuer"] = m[1] if m else None
    out["regions"] = _known_regions(flat)
    dates = [(d.start(), _iso(d.group(0))) for d in DATE_RE.finditer(flat) if _iso(d.group(0))]

    def date_after(label):
        lm = re.search(_lab(label), flat)
        if not lm:
            return None
        after = [d for pos, d in dates if pos > lm.end()]
        return after[0] if after else None

    out["original"] = date_after("당초 납부기한") or date_after("당초")
    out["new"] = date_after("변경 납부기한") or date_after("변경")
    if out["original"] == out["new"] and len(dates) >= 2:
        out["original"], out["new"] = dates[0][1], dates[1][1]
    im = re.search(r"'?\d{2}\s*년\s*귀속[^※]*?(?=당\s*초|변\s*경|\d{4}\s*년|※|$)", flat)
    if im:
        out["item"] = im.group(0).strip(" :·")
    else:
        sm = re.search(_lab("대상 세목") + r"\s*[:·]?\s*([^\n]+?)(?=당\s*초|변\s*경|\d{4}\s*년|$)", flat)
        out["item"] = sm.group(1).strip() if sm and sm.group(1).strip() else None
    note = re.search(r"※\s*(.+?)(?=$)", flat)
    out["note"] = note[1].strip() if note else None
    missing = [k for k in ("regions", "item", "original", "new") if not out[k]]
    if missing and llm is not None:
        try:
            got = _llm_extract(text, llm)
        except Exception as e:  # noqa: BLE001 — AI가 멈춰도 규칙 결과로 계속(원칙: AI 장애 시 규칙 대체)
            got, out["llm_error"] = {}, type(e).__name__
        for k in missing:
            if got.get(k):
                out[k] = _snap(got[k], flat) if isinstance(got[k], str) else got[k]
        out["method"] = "rule + llm(" + ",".join(missing) + ")" if got else "rule (llm 실패)"
    out["verified_fields"] = verify(out, flat)
    return out


def _snap(value: str, source: str) -> str:
    """AI 값이 원문에 그대로 없으면 원문에 있는 가장 긴 앞부분(어절 단위, 2어절 이상)으로 줄인다.
    실호출(10.30.)에서 HCX-005가 세목 뒤에 '납부기한 연장'을 덧붙인 사례 — 줄인 값도 원문 일치 검증을 다시 거친다."""
    src = _norm(source)
    if _norm(value) in src:
        return value
    words = value.split()
    for n in range(len(words) - 1, 1, -1):
        cand = " ".join(words[:n])
        if _norm(cand) in src:
            return cand
    return value


def _llm_extract(text: str, llm) -> dict:
    sys = ("너는 행정 공고에서 항목을 뽑는 도구다. 공고 텍스트에 그대로 있는 값만 JSON으로 답한다. "
           "키: issuer, regions(목록), item, original_text, new_text. 없으면 null. 다른 말은 하지 않는다. "
           "item은 대상 세목을 가리키는 원문 구절을 글자 그대로 복사하고, 원문에 없는 말(예: '납부기한 연장')을 덧붙이지 않는다.")
    raw = llm.chat(sys, text, max_tokens=300, temperature=0.0)
    d = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    return {"issuer": d.get("issuer"), "regions": d.get("regions") or [], "item": d.get("item"),
            "original": _iso(d.get("original_text") or ""), "new": _iso(d.get("new_text") or "")}


def verify(fields: dict, source: str) -> dict:
    """추출 값이 원문에 실제로 있는지 — 날짜는 숫자 조합으로, 나머지는 공백 무시 부분일치."""
    src = _norm(source)
    res = {}
    for k in ("issuer", "item", "note"):
        if fields.get(k):
            res[k] = _norm(fields[k]) in src
    res["regions"] = all(_norm(r) in src for r in fields.get("regions", [])) and bool(fields.get("regions"))
    for k in ("original", "new"):
        if fields.get(k):
            y, m, d = fields[k].split("-")
            res[k] = any(re.search(rf"{y}\s*년\s*0?{int(m)}\s*월\s*0?{int(d)}\s*일", source) for _ in [0])
    return res


def compare(fields: dict, events_path: Path = EVENTS) -> dict:
    """지식베이스 기한과 대조. 결과: 이미 반영 / 변경 후보 / 신규 후보 / 검증 실패."""
    if not all(fields["verified_fields"].get(k) for k in ("regions", "original", "new")):
        return {"status": "검증 실패", "reason": "원문과 일치하지 않는 값이 있어 반영 불가", "fields": fields}
    # 날짜가 원문에 '있기만' 하면 통과하던 문제(10.31. 점검) — 공고일을 당초 기한으로 읽거나 당초·변경을 뒤바꾼 경우
    if fields["new"] <= fields["original"]:
        return {"status": "검증 실패", "reason": f"변경 기한({fields['new']})이 당초 기한({fields['original']})보다 늦지 않음 — 날짜 배정 확인 필요",
                "fields": fields}
    ev = json.loads(events_path.read_text(encoding="utf-8"))["events"][0]
    code = {a["sigungu"]: c for c, a in ev["areas"].items()}
    regions = [code[r] for r in fields["regions"] if r in code]
    for dl in ev["deadlines"]:
        if dl.get("original") == fields["original"]:
            codes = dl["applies_to"]["sigungu_code"]
            codes = codes if isinstance(codes, list) else [codes]
            if set(regions) <= set(codes) or codes == ["*"]:
                if dl["date"] == fields["new"]:
                    return {"status": "이미 반영", "deadline_id": dl["id"], "fields": fields}
                return {"status": "변경 후보", "deadline_id": dl["id"], "from": dl["date"], "to": fields["new"], "fields": fields}
    return {"status": "신규 후보", "regions": regions, "fields": fields}


def approve(candidate: dict, program_id: str | None, approver: str, events_path: Path = EVENTS,
            source_title: str = "공고 이미지") -> dict:
    """운영자 승인 → events.json 반영(원문 출처·추출 방법·승인자 기록)."""
    if candidate["status"] not in ("변경 후보", "신규 후보"):
        raise ValueError(f"반영할 수 없는 상태: {candidate['status']}")
    data = json.loads(events_path.read_text(encoding="utf-8"))
    ev = data["events"][0]
    f = candidate["fields"]
    # 화면에서 돌아온 후보를 그대로 쓰지 않고 다시 확인(10.31. 점검: '9999-99-99'가 지식베이스에 기록되던 문제)
    try:
        orig, new = date.fromisoformat(f["original"]), date.fromisoformat(f["new"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("기한 날짜 형식이 올바르지 않음")
    if new <= orig:
        raise ValueError("변경 기한이 당초 기한보다 늦지 않음")
    if not all((f.get("verified_fields") or {}).get(k) for k in ("regions", "original", "new")):
        raise ValueError("원문 일치 검증을 통과하지 않은 후보")
    ver = {"status": "verified", "sources": [{"title": f"{f.get('issuer') or ''} {source_title}".strip(), "official": True}],
           "extracted_by": f"CLOVA OCR + {f['method']}", "approved_by": approver, "approved_at": _today()}
    if candidate["status"] == "변경 후보":
        dl = next(d for d in ev["deadlines"] if d["id"] == candidate["deadline_id"])
        dl.setdefault("history", []).append({"date": dl["date"], "verification": dl["verification"]})
        dl["date"], dl["verification"] = f["new"], ver
        dl["announced"] = _today()
        out = dl
    else:
        if not program_id:
            raise ValueError("신규 후보는 연결할 지원(program_id)이 필요")
        out = {"id": f"DL-OCR-{program_id}-{f['new']}", "program_id": program_id, "rule": f"{f['item']} 납부기한 변경",
               "original": f["original"], "date": f["new"], "announced": _today(),
               "applies_to": {"sigungu_code": candidate["regions"]}, "verification": ver}
        ev["deadlines"].append(out)
    events_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


# ── AI ① 게시판 공고 분류: 재난지원 관련 글만 골라 변경 후보 큐로 ─────────────
TYPES = {"선포": r"특별재난지역|선포",
         "기한": r"기한|연장|유예|납부|신고\s*기간",
         "지원·감면": r"지원금|지원|감면|면제|경감|지급|구호",
         "금리·융자": r"금리|융자|대출|보증"}
DISASTER = r"호우|집중호우|수해|침수|재난|특별재난|피해\s*주민|피해\s*복구|이재민"
REGION = r"거제|통영|경남|경상남도|전국"


def classify(title: str, body: str = "", llm=None) -> dict:
    """규칙 1차 → 애매하면(재난어는 있는데 지역이 없는 등) 경량 모델(HCX-DASH-002)로 2차. 반영은 하지 않는다."""
    text = f"{title} {body}"
    d, r = re.search(DISASTER, text), re.search(REGION, text)
    types = [k for k, p in TYPES.items() if re.search(p, text)]
    out = {"title": title, "relevant": bool(d and r and types), "types": types,
           "evidence": [m.group(0) for m in (d, r) if m], "method": "rule"}
    if llm is not None and d and not out["relevant"] and getattr(llm, "available", lambda: True)():
        try:
            sys = ("너는 지자체 게시글이 '2026년 8월 거제·통영 호우 피해자 지원'과 관련 있는지 분류한다. "
                   "JSON으로만 답한다: {\"relevant\": true/false, \"types\": [선포, 기한, 지원·감면, 금리·융자 중], \"evidence\": \"글에서 그대로 복사한 구절\"}")
            raw = llm.chat(sys, text[:1500], max_tokens=150, temperature=0.0, model="HCX-DASH-002")
            j = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
            ev = str(j.get("evidence") or "")
            if ev and _norm(ev) in _norm(text):
                out.update(relevant=bool(j.get("relevant")), types=[t for t in j.get("types", []) if t in TYPES] or types,
                           evidence=[ev], method="HCX-DASH-002 + 근거 검증")
        except Exception:
            pass
    return out
