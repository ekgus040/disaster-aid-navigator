"""지자체 현황판 — 주민 조회를 개인 식별 없이 집계해 담당 부서가 바로 쓸 수 있는 숫자로 바꾼다.

저장하는 것: 조회 기준일, 시군구·읍면동, 피해 대상·유형, 판정 결과 개수, 해당 지원 ID, 확인 못 한 조건 이름.
저장하지 않는 것: 이름·전화번호·주소 상세·IP·자유 입력 문장.
표시 원칙: 5건 미만 칸은 숫자 대신 '5 미만'(소수 셀 비공개).
"""
from __future__ import annotations

import json
import random
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))
from match import AVAILABLE, NEED_INFO, RECHECK, Profile, deadline, load_kb, match, special_zone  # noqa: E402

EVENT = "EV-2026-08-GN-RAIN"
K_MIN = 5
DEMO_PHONE = "010-0000-"


def ensure(c) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS queries(
        id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, sigungu_code TEXT NOT NULL, emd TEXT,
        target TEXT, damage_type TEXT, n_available INTEGER, n_need INTEGER, n_recheck INTEGER,
        programs TEXT, missing TEXT, source TEXT NOT NULL DEFAULT 'web')""")
    # '도움이 됐나요' 응답 — 재난·시군구·대상·예/아니요·이유(고른 항목)만. 입력 문장·주소·연락처는 받지 않음(11.11.)
    c.execute("""CREATE TABLE IF NOT EXISTS feedback(
        id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT NOT NULL, event_id TEXT NOT NULL, sigungu_code TEXT NOT NULL,
        target TEXT, helpful INTEGER NOT NULL, reason TEXT, source TEXT NOT NULL DEFAULT 'web')""")
    # A/B 화면 표시(11.15.) — 기존 DB에는 열을 덧붙임
    if "ui" not in {r[1] for r in c.execute("PRAGMA table_info(feedback)")}:
        c.execute("ALTER TABLE feedback ADD COLUMN ui TEXT NOT NULL DEFAULT 'A'")
    c.execute("""CREATE TABLE IF NOT EXISTS api_usage(
        partner TEXT NOT NULL, day TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(partner, day))""")


def _summ(results) -> tuple[int, int, int, list[str], list[str]]:
    n = Counter(r.status for r in results)
    progs = [r.program_id for r in results if r.status in (AVAILABLE, NEED_INFO)]
    missing = sorted({x.split("추가 확인: ", 1)[1] for r in results for x in r.reasons if x.startswith("추가 확인: ")})
    return n[AVAILABLE], n[NEED_INFO], n[RECHECK], progs, missing


def log_query(c, prof: Profile, day: date, results, source: str = "web") -> None:
    a, nd, rc, progs, missing = _summ(results)
    c.execute("INSERT INTO queries(day, sigungu_code, emd, target, damage_type, n_available, n_need, n_recheck,"
              " programs, missing, source) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
              (day.isoformat(), prof.sigungu_code, prof.emd or None, prof.target, prof.damage_type, a, nd, rc,
               json.dumps(progs), json.dumps(missing, ensure_ascii=False), source))


FEEDBACK_REASONS = {"no_match": "내 경우에 맞는 지원이 없어요", "hard_words": "말이 어려워요",
                    "wrong_info": "금액·기한이 틀린 것 같아요", "how_to_apply": "어디서 어떻게 신청하는지 모르겠어요"}


def log_feedback(c, event_id: str, sigungu: str, target: str, helpful: bool, reason: str | None, day: date,
                 ui: str = "A") -> None:
    c.execute("INSERT INTO feedback(day, event_id, sigungu_code, target, helpful, reason, ui) VALUES (?,?,?,?,?,?,?)",
              (day.isoformat(), event_id, sigungu, target, int(helpful), reason, ui))


def feedback_by_ui(c) -> list[dict]:
    """A/B 화면별 '도움이 됐나요' — 응답 수·도움 됐어요 비율(K_MIN건 미만이면 비율 비공개)·'말이 어려워요' 수(11.15.)"""
    out = []
    for ui in ("A", "B", "C"):   # C: 고령층 비교 화면(11.25.)
        rows = c.execute("SELECT helpful, reason FROM feedback WHERE ui=?", (ui,)).fetchall()
        n, yes = len(rows), sum(h for h, _ in rows)
        out.append({"ui": ui, "responses": n, "helpful_rate": round(100 * yes / n) if n >= K_MIN else None,
                    "hard_words": _k(sum(1 for h, r in rows if not h and r == "hard_words"))})
    return out


def feedback_summary(c, event_id: str | None = None, sigungu: str | None = None) -> dict:
    """응답 수·'도움 됐어요' 비율·아쉬운 이유 — 응답이 K_MIN건 미만이면 비율은 비공개(개인 추정 방지)."""
    q, a = "SELECT helpful, reason FROM feedback WHERE 1=1", []
    if event_id:
        q += " AND event_id=?"; a.append(event_id)
    if sigungu:
        q += " AND sigungu_code=?"; a.append(sigungu)
    rows = c.execute(q, a).fetchall()
    n, yes = len(rows), sum(h for h, _ in rows)
    reasons = Counter(r for h, r in rows if not h and r)
    return {"responses": n, "helpful": yes, "helpful_rate": round(100 * yes / n) if n >= K_MIN else None,
            "reasons": [{"reason": FEEDBACK_REASONS[k], "n": _k(v)} for k, v in reasons.most_common() if k in FEEDBACK_REASONS]}


def count_usage(c, partner: str, day: date) -> None:
    c.execute("INSERT INTO api_usage VALUES (?,?,1) ON CONFLICT(partner, day) DO UPDATE SET n = n + 1",
              (partner, day.isoformat()))


def usage(c, partner: str) -> list[dict]:
    return [{"day": d, "calls": n} for d, n in
            c.execute("SELECT day, n FROM api_usage WHERE partner=? ORDER BY day", (partner,))]


def _k(n: int):
    """소수 셀 비공개: 1~4건은 숫자 대신 '5 미만'."""
    return n if n == 0 or n >= K_MIN else f"{K_MIN} 미만"


# ── 현황판 ─────────────────────────────────────────────────────────
@lru_cache(maxsize=1)
def _foi() -> dict:
    """정보공개 회신 — 실제 피해 신고 접수 건수(kb/foi_reports.json). 없으면 빈 dict."""
    try:
        return json.loads((ROOT / "kb" / "foi_reports.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def foi_reports(event_id: str, sigungu: str) -> dict | None:
    d = _foi().get(event_id, {}).get(sigungu)
    return d if isinstance(d, dict) else None


def dashboard(c, sigungu: str, as_of: date) -> dict:
    programs, events = load_kb()
    ev = events[EVENT]
    area = ev["areas"][sigungu]
    zone_cache: dict = {}

    def in_zone(emd, day):
        key = (emd, day)
        if key not in zone_cache:
            zone_cache[key] = bool(special_zone(ev, sigungu, emd or "", date.fromisoformat(day)))
        return zone_cache[key]

    foi = foi_reports(EVENT, sigungu)
    rows = list(c.execute("SELECT day, emd, target, damage_type, n_available, n_need, n_recheck, programs, missing, source"
                          " FROM queries WHERE sigungu_code=? AND day<=?", (sigungu, as_of.isoformat())))
    week_from = (as_of - timedelta(days=6)).isoformat()

    # 읍면동 × 피해 유형
    dmg_types = ["침수", "파손", "반파", "전파", "유실"]
    cell = defaultdict(Counter)
    for day, emd, tgt, dmg, *_ in rows:
        cell[emd or "(미입력)"][dmg] += 1
    emd_rows = []
    for emd in area["emd"]:
        cnt = cell.get(emd, Counter())
        total = sum(cnt.values())
        zone = special_zone(ev, sigungu, emd, as_of)
        by_type = {t: _k(cnt[t]) for t in dmg_types}
        shown_total = _k(total)
        # 가려진 칸이 하나뿐이면 '계 − 나머지 칸'으로 그 값이 계산됨 → 계도 가림(10.31. 점검)
        if sum(1 for v in by_type.values() if isinstance(v, str)) == 1 and isinstance(shown_total, int):
            shown_total = f"{K_MIN} 이상"
        emd_rows.append({"emd": emd, "total": shown_total, "_total": total, "in_zone": bool(zone), "by_type": by_type,
                         "reported": (foi or {}).get("by_emd", {}).get(emd)})   # 실제 신고 건수(공개 자료라 그대로)
    emd_rows.sort(key=lambda r: (-r["_total"], -(r["reported"] or 0)))
    out_of_zone_hot = [r["emd"] for r in emd_rows if not r["in_zone"] and r["_total"] >= K_MIN]
    no_query = [r["emd"] for r in emd_rows if r["_total"] == 0]
    for r in emd_rows:
        r.pop("_total")

    # 일별 추이 (최근 21일)
    per_day = Counter(r[0] for r in rows)
    trend = [{"day": (as_of - timedelta(days=i)).isoformat(),
              "n": _k(per_day.get((as_of - timedelta(days=i)).isoformat(), 0))} for i in range(20, -1, -1)]   # 일별 1~4건도 비공개

    # 지원별 관심도·확인 못 한 조건
    interest = Counter(pid for r in rows for pid in json.loads(r[7] or "[]"))
    missing = Counter(m for r in rows for m in json.loads(r[8] or "[]"))
    demand_cats = ("직접지원", "생활지원", "주거지원", "금융지원")
    top_programs = [{"id": pid, "name": programs[pid]["name"], "category": programs[pid]["category"], "n": _k(n)}
                    for pid, n in interest.most_common() if pid in programs
                    and programs[pid]["category"] in demand_cats][:8]
    # 비율은 건수를 역산할 수 있어 5건 이상인 조건만 표시
    top_missing = [{"condition": m, "n": n, "share": round(100 * n / len(rows))} for m, n in missing.most_common(5) if n >= K_MIN]

    # 알림 신청 주민 (해당 시군구) — 기한 임박·선포 확대 대기
    subs = []
    for sid, phone, prof in c.execute("SELECT id, phone, profile FROM subscribers"):
        p = json.loads(prof)
        if p.get("sigungu_code") == sigungu:
            subs.append((sid, phone, p))
    imminent = Counter()
    waiting = 0
    for sid, phone, p in subs:
        res = match(Profile(sigungu, p.get("emd") or "", p["target"], p["damage_type"], p.get("extra", {})),
                    EVENT, as_of, mvp_only=True)
        for r in res:
            if r.status in (AVAILABLE, NEED_INFO) and r.d_day is not None and 0 <= r.d_day <= 14:
                imminent[r.program_id] += 1
        if any(r.status == RECHECK for r in res):
            waiting += 1
    deadlines = []
    for pid in sorted({dl["program_id"] for dl in ev["deadlines"]}):
        dl = deadline(ev, pid, sigungu, as_of)
        if not dl:
            continue
        d_day = (date.fromisoformat(dl["date"]) - as_of).days
        if 0 <= d_day <= 14:
            deadlines.append({"program_id": pid, "name": programs[pid]["name"], "date": dl["date"], "d_day": d_day,
                              "rule": dl.get("rule", ""), "subscribers": _k(imminent[pid]),
                              "verified": dl["verification"]["status"] == "verified"})
    deadlines.sort(key=lambda d: d["d_day"])

    ids = [s[0] for s in subs]
    notif = Counter()
    if ids:
        q = ",".join("?" * len(ids))
        for kind, dry in c.execute(f"SELECT kind, dry_run FROM notifications WHERE subscriber IN ({q})", ids):
            notif["미리보기" if dry else "발송"] += 1
    notif = {k: _k(v) for k, v in notif.items()}
    out_n = sum(1 for r in rows if not in_zone(r[1], r[0]))
    hidden_rows = [r for r in emd_rows if isinstance(r["total"], str) and r["total"].endswith("미만")]

    return {
        "sigungu": area["sigungu"], "sigungu_code": sigungu, "as_of": as_of.isoformat(),
        # 전체 조회 수 − 공개된 읍·면·동 계로 가려진 한 곳이 계산되지 않게, 가려진 곳이 하나면 전체 수는 10건 단위로
        "kpi": {"queries": (_k(len(rows)) if len(hidden_rows) != 1 else f"약 {round(len(rows), -1):,}"),
                "queries_7d": _k(sum(1 for r in rows if r[0] >= week_from)),
                "subscribers": _k(len(subs)), "waiting_expansion": _k(waiting),
                "out_of_zone_share": (0 if not rows else
                                      round(100 * out_n / len(rows)) if (out_n == 0 or out_n >= K_MIN)
                                      and (len(rows) - out_n == 0 or len(rows) - out_n >= K_MIN) else None)},
        "emd": emd_rows, "out_of_zone_hot": out_of_zone_hot, "no_query": no_query,
        "trend": trend, "top_programs": top_programs, "top_missing": top_missing,
        "deadlines": deadlines, "notifications": dict(notif),
        "feedback": feedback_summary(c, EVENT, sigungu),
        "demo_rows": sum(1 for r in rows if r[9] == "demo"),
        "real_rows": sum(1 for r in rows if r[9] != "demo"),
        "foi": ({k: foi[k] for k in ("source", "what", "period", "total")} if foi else None),
        "privacy": f"개인 식별 정보 없음 · {K_MIN}건 미만 칸은 숫자 비공개",
    }


# ── 시연용 모의 데이터 (명확히 표시, 언제든 삭제) ─────────────────────
HOT = {"48310": {"고현동": 9, "옥포1동": 6, "장평동": 6, "상문동": 5, "연초면": 5, "하청면": 4, "사등면": 4, "아주동": 3},
       "48220": {"광도면": 9, "산양읍": 8, "봉평동": 6, "도산면": 5, "무전동": 4, "용남면": 4, "북신동": 3}}
DAMAGE = [("침수", 70), ("파손", 12), ("반파", 8), ("유실", 6), ("전파", 4)]
# 주민이 답한 정도를 다양하게: 조건마다 답함(예/아니오) 또는 모름(미입력)
ANSWER_RATE = {"is_resident": .8, "is_owner": .7, "is_tenant": .6, "has_high_schooler": .5, "is_business": .7,
               "has_income_tax_notice": .25, "needs_housing": .45, "is_pension_insured": .3, "tongyeong_resident_0415": .55}


def _extra(rnd, tgt: str) -> dict:
    ex = {}
    for k, rate in ANSWER_RATE.items():
        if rnd.random() < rate:
            ex[k] = rnd.random() < (.85 if k in ("is_resident", "tongyeong_resident_0415") else .5)
    if tgt == "사업장":
        ex["is_business"] = True
    if ex.get("is_owner"):
        ex["is_tenant"] = False
    return ex


def _volume(day: date, sigungu: str) -> int:
    d = (day - date(2026, 8, 17)).days
    base = [3, 6, 10, 14, 34, 30, 26, 22, 18, 15, 12, 10, 9, 8, 7, 7, 6, 6, 6, 6, 5, 5, 5, 5, 5, 4, 4][max(0, min(d, 26))]
    if sigungu == "48220" and date(2026, 9, 4) <= day <= date(2026, 9, 9):
        base += [22, 18, 14, 10, 7, 5][(day - date(2026, 9, 4)).days]
    return base if sigungu == "48220" else int(base * 1.2)


@lru_cache(maxsize=4096)
def _cached(sig, emd, tgt, dmg, day, extra_json):
    return tuple(match(Profile(sig, emd, tgt, dmg, json.loads(extra_json)), EVENT, date.fromisoformat(day), mvp_only=True))


def seed_demo(c, until: date = date(2026, 9, 12), n_subscribers: int = 18) -> dict:
    clear_demo(c)
    _, events = load_kb()
    areas = events[EVENT]["areas"]
    rnd = random.Random(2026)
    n = 0
    day = date(2026, 8, 17)
    while day <= until:
        for sig in ("48310", "48220"):
            emds = areas[sig]["emd"]
            w = [HOT[sig].get(e, 1) for e in emds]
            for _ in range(_volume(day, sig)):
                emd = rnd.choices(emds, w)[0]
                dmg = rnd.choices([d for d, _ in DAMAGE], [x for _, x in DAMAGE])[0]
                tgt = "사업장" if rnd.random() < 0.22 else "주택"
                extra = _extra(rnd, tgt)
                res = _cached(sig, emd, tgt, dmg, day.isoformat(), json.dumps(extra, sort_keys=True))
                log_query(c, Profile(sig, emd, tgt, dmg, extra), day, res, source="demo")
                n += 1
        day += timedelta(days=1)
    for i in range(n_subscribers):
        sig = "48220" if i % 3 else "48310"
        emd = rnd.choices(list(HOT[sig]), list(HOT[sig].values()))[0]
        prof = {"sigungu_code": sig, "emd": emd, "target": "주택", "damage_type": "침수",
                "extra": _extra(rnd, "주택"), "demo": True}
        c.execute("INSERT INTO subscribers VALUES (?,?,?,?,?,?)",
                  (f"demo{i:04d}", f"{DEMO_PHONE}{i:04d}", json.dumps(prof, ensure_ascii=False),
                   "2026-08-22", date.today().isoformat(), "2026-12-31"))
    return {"queries": n, "subscribers": n_subscribers}


def clear_demo(c) -> int:
    n = c.execute("DELETE FROM queries WHERE source='demo'").rowcount
    c.execute("DELETE FROM notifications WHERE subscriber LIKE 'demo%'")
    c.execute("DELETE FROM subscribers WHERE phone LIKE ?", (DEMO_PHONE + "%",))
    return n
