"""AI ⑥ 선포 보도자료 → 재난 설정(Layer 2) '선포 추가' 초안 (11.11.)

운영자가 행안부 보도자료나 기관 게시글을 붙여 넣으면 선포일·종류·시·군·읍면동(지정 기간이 있는 위기는 끝나는 날)을
뽑아 '선포 추가' 칸을 채운다. 반영은 하지 않는다 — 미리보기 → 승인자 이름 → 반영은 그대로(app/layer2.py).

원칙(AI ③ 자연어 입력·AI ① 공고 구조화와 같음)
- 값마다 원문 속 근거 문장을 함께 돌려주고, 원문에 없는 지역명·날짜는 버린다.
- 이 재난(Layer 2)에 등록된 시·군·읍면동만 고른다.
- 보도자료에 함께 나오는 '앞서 선포된 지역'은 이미 선포 범위라 초안에서 뺀다(규칙: 선포일 전날 이미 범위면 제외).
- CLOVA Studio 키가 있으면 모델이 먼저 뽑고 위 검증을 통과한 값만 쓰며, 없거나 검증에 걸리면 규칙 결과를 쓴다.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

SENT = re.compile(r"(?<=[다요음]\.)\s+|\n+|(?<=\.)\s+(?=[가-힣\[\(])")
PARTICLE = r"(?=$|[\s·,ㆍ.)\]」』]|과|와|을|를|이|가|은|는|등|에|의|도|까지)"


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in SENT.split(text) if s and s.strip()]


def _stem(name: str) -> str:
    return name[:-1] if len(name) >= 3 and name[-1] in "시군구" else name


def _find_name(name: str, s: str) -> bool:
    """'안동시'·'안동시를'·'안동·청송' 모두 잡고, '안동역' 같은 다른 말은 잡지 않음."""
    if name in s:
        return True
    st = _stem(name)
    return st != name and re.search(re.escape(st) + PARTICLE, s) is not None


DATE_PATTERNS = [
    (re.compile(r"(20\d{2})\s*[.년]\s*(\d{1,2})\s*[.월]\s*(\d{1,2})\s*[.일]?"), "ymd"),
    (re.compile(r"(?<![\d.])(\d{1,2})\s*월\s*(\d{1,2})\s*일"), "md"),
    (re.compile(r"(?<![\d.])(\d{1,2})\.\s?(\d{1,2})\.(?!\d)"), "md"),       # 3.27. (3.6만 같은 숫자는 제외)
    (re.compile(r"(?<![\d.월])(\d{1,2})\s*일(?:\s*\(\S\))?\s*(?:오[전후]\s*\d+시\s*)?"), "d"),
]


def _dates(s: str, year: int, month: int) -> list[tuple[date, str]]:
    out, used = [], []
    for rx, kind in DATE_PATTERNS:
        for m in rx.finditer(s):
            if any(a <= m.start() < b for a, b in used):
                continue
            try:
                if kind == "ymd":
                    d = date(int(m[1]), int(m[2]), int(m[3]))
                elif kind == "md":
                    d = date(year, int(m[1]), int(m[2]))
                else:
                    d = date(year, month, int(m[1]))
            except ValueError:
                continue
            used.append((m.start(), m.end()))
            out.append((d, m.group(0).strip()))
    return out


def _evidence(s: str, n: int = 90) -> str:
    return s if len(s) <= n else s[:n] + "…"


def _rule(text: str, ev: dict) -> dict:
    start = date.fromisoformat(ev["period"]["start"])
    verb = ev.get("zone_verb", "선포")
    sents = _sentences(text)
    ev_sents = [s for s in sents if verb in s or "특별재난" in s] or sents
    # 1) 선포일 — '선포' 문장의 날짜 중 재난 시작 이후 120일 안, '앞서·지난'으로 시작하는 과거 언급은 뒤로
    cands = []
    for s in ev_sents:
        past = bool(re.search(r"앞서|지난|이미|이에 앞서", s))
        for d, raw in _dates(s, start.year, start.month):
            if start <= d <= start + timedelta(days=120):
                cands.append((past, d, raw, s))
    cands.sort(key=lambda x: (x[0], -x[1].toordinal()))   # 과거 언급이 아닌 것 중 가장 늦은 날짜
    day = cands[0] if cands else None
    # 2) 시·군·읍면동 — 이 재난에 등록된 이름만
    scope, evid, found = [], [], []
    now_sents = [s for s in ev_sents if not re.search(r"앞서|지난|이미|이에 앞서", s)]   # '앞서 선포' 문장은 이번 범위가 아님(11.12.)
    for code, a in ev["areas"].items():
        cands = [s for s in now_sents if _find_name(a["sigungu"], s)]
        hit_now = next((s for s in cands if re.search(r"\d+\s*일", s)), None) or (cands[0] if cands else None)   # 제목보다 날짜 있는 본문 문장
        hit = hit_now or next((s for s in ev_sents if _find_name(a["sigungu"], s)), None)
        if not hit:
            continue
        src = now_sents if hit_now else ev_sents
        emds = [e for e in a["emd"] if any(e in s for s in src if _find_name(a["sigungu"], s) or e in s)]
        if any(re.search(re.escape(_stem(a["sigungu"])) + r"\S*\s*전역", c) for c in cands):
            emds = []   # '통영시 전역' — 일부 읍·면만 선포됐던 곳의 전역 확대
        scope.append({"sigungu_code": code, "emd": emds or "*"})
        found.append(a["sigungu"])
        evid.append({"field": f"지역 · {a['sigungu']}" + (f" {'·'.join(emds)}" if emds else " 전역"), "text": _evidence(hit)})
    # 3) 종류
    flat = " ".join(ev_sents)
    if verb == "지정":
        typ = "지정 기간 연장" if "연장" in flat else f"{ev.get('zone_label', '')} 지정".strip()
    else:
        typ = ("특별재난지역 추가 선포" if re.search(r"추가\s*(로\s*)?선포|추가\s*선포", flat)   # '추가 지원'은 아님(11.12.)
               else "특별재난지역 우선 선포" if "우선 선포" in flat else "특별재난지역 선포")
    out = {"date": day[1].isoformat() if day else None, "type": typ, "scope": scope}
    if day:
        evid.insert(0, {"field": f"{verb}일 · {day[1].isoformat()}", "text": _evidence(day[3])})
    # 4) 지정 기간 끝(지정 기간이 있는 위기만) — '~ 2027. 5. 20.' / '5월 20일까지'
    if ev.get("zone_deadline"):
        for s in sents:
            if "까지" not in s and "~" not in s:
                continue
            ds = [d for d, _ in _dates(s, start.year, start.month) if not day or d > day[1]]
            if ds:
                out["until"] = max(ds).isoformat()
                evid.append({"field": f"{verb} 기간 끝 · {out['until']}", "text": _evidence(s)})
                break
    return {"data": out, "evidence": evid}


SYSTEM = ("너는 정부 보도자료에서 특별재난지역 선포(또는 위기 지역 지정) 사항만 뽑는 도구다. 원문에 그대로 있는 값만 JSON으로 답한다. "
          "키: date(이번에 새로 선포·지정한 날짜, YYYY-MM-DD), type(원문 표현 그대로, 예: 특별재난지역 추가 선포), "
          "regions(이번에 새로 선포된 시·군·구 이름 목록 — '앞서 선포된' 지역은 넣지 않는다), emd(읍·면·동 단위로 선포됐으면 {시군: [읍면동]}), "
          "until(지정 기간 끝, 없으면 null). 모르는 값은 null. 다른 말은 하지 않는다.")


def _llm(text: str, ev: dict, llm) -> dict | None:
    """모델 추출 → 이 재난 지역·원문 근거 검증을 통과한 값만. 하나라도 어긋나면 None(규칙 결과 사용)."""
    raw = llm.chat(SYSTEM, text[:3000], max_tokens=300, temperature=0.0)
    j = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    names = {a["sigungu"]: code for code, a in ev["areas"].items()}
    scope = []
    for r in j.get("regions") or []:
        code = names.get(r) or next((c for n, c in names.items() if _stem(n) == _stem(str(r))), None)
        if not code or not _find_name(ev["areas"][code]["sigungu"], text):
            return None          # 이 재난에 없는 지역이거나 원문에 없는 이름
        emds = [e for e in (j.get("emd") or {}).get(r, []) if e in ev["areas"][code]["emd"] and e in text]
        scope.append({"sigungu_code": code, "emd": emds or "*"})
    d = j.get("date")
    try:
        dd = date.fromisoformat(d) if d else None
    except ValueError:
        return None
    if dd and not re.search(rf"(?<!\d){dd.month}\s*[.월]\s*{dd.day}(?!\d)|(?<!\d){dd.day}\s*일", text):
        return None              # 날짜가 원문에 없음
    out = {"date": dd.isoformat() if dd else None, "type": str(j.get("type") or "").strip() or None, "scope": scope}
    if j.get("until"):
        out["until"] = j["until"]
    return out


def _drop_already(ev: dict, data: dict) -> list[str]:
    """선포일 전날 이미 선포 범위였던 시·군은 초안에서 뺌(보도자료의 '앞서 선포' 언급)."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
    from match import special_zone  # noqa: E402
    if not data.get("date"):
        return []
    prev = date.fromisoformat(data["date"]) - timedelta(days=1)
    keep, dropped = [], []
    for s in data["scope"]:
        a = ev["areas"][s["sigungu_code"]]
        emds = (a["emd"] or [""]) if s["emd"] == "*" else s["emd"]
        if all(special_zone(ev, s["sigungu_code"], e, prev) for e in emds):
            dropped.append(a["sigungu"])
        else:
            keep.append(s)
    data["scope"] = keep
    return dropped


def draft(text: str, ev: dict, title: str = "", url: str = "", llm=None) -> dict:
    text = (text or "").strip()
    if len(text) < 10:
        raise ValueError("보도자료나 공고 본문을 붙여 넣어 주세요")
    rule = _rule(text, ev)
    data, method = rule["data"], "규칙"
    if llm is not None and getattr(llm, "available", lambda: True)():
        try:
            got = _llm(text, ev, llm)
            if got and got.get("scope"):
                data = {**data, **{k: v for k, v in got.items() if v}}
                method = "CLOVA Studio + 원문 검증"
        except Exception:  # noqa: BLE001 — 네트워크·형식 오류면 규칙 결과
            pass
    dropped = _drop_already(ev, data)
    first = next((l.strip() for l in text.splitlines() if l.strip()), "")
    title = (title or "").strip() or (first if len(first) <= 100 else first[:100] + "…")
    url = (url or "").strip()
    data["source"] = {"title": title, "url": url, "date": data.get("date") or "",
                      "official": bool(re.match(r"^https?://([^/]+\.)?(go\.kr|korea\.kr)(/|$)", url))}
    missing = [k for k, lab in (("date", "선포일"), ("scope", "지역")) if not data.get(k)]
    evidence = [e for e in rule["evidence"] if not any(e["field"].startswith(f"지역 · {n}") for n in dropped)]
    return {"data": data, "evidence": evidence, "dropped": dropped, "method": method,
            "missing": ["선포일" if m == "date" else "새로 선포된 지역" for m in missing]}
