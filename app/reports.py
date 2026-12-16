"""피해 기록 사전 접수 → 지자체 현장 조사 순서 분류 (2단계 시안, 11.10.)

1차 교류회 피드백: '현장이 사라지기 전 신뢰할 수 있는 증거 확보 + 현장 조사 우선순위 분류'.
주민이 동의하면 피해 기록 요약을 시·군에 미리 보낸다. 담당자는 접수 목록에서 사진 점검 결과·침수 데이터·같은 동 접수 수를
한눈에 보고 방문 순서를 정한다.

보내는 것: 피해 위치(시군구·읍면동·도로명 주소), 피해 대상·유형·주거 형태, 휴대전화(연락용), 집에서 지낼 수 있는지,
          방문 때 도움이 필요한지, 사진 점검 결과(원본 지문 SHA-256·촬영 시각/위치 판정·홍수경보 영향범위 판정)
보내지 않는 것: 이름·주민등록번호, 사진 원본(주민 휴대폰에 보관 — 신고·방문 때 원본 제출), 사진 좌표 원문
원칙: 분류는 '방문 순서'를 돕는 보조다. 피해 인정·지원 대상 판정은 하지 않고, 공식 피해조사를 대체하지 않는다.
보관: 알림 신청과 같이 마지막 지원 신청 기한 + 90일에 자동 삭제, 주민이 언제든 삭제 가능.
"""
from __future__ import annotations

import json
import random
import re
import uuid
from collections import Counter
from datetime import date, timedelta

FIRST, CHECK, NORMAL, READY = "먼저 방문", "자료 확인 필요", "일반", "자료 갖춤"
ORDER = {FIRST: 0, CHECK: 1, NORMAL: 2, READY: 3}
HEAVY = ("반파", "전파", "유실")
DEMO_PHONE = "010-0000-"


def ensure(c) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS reports(
        id TEXT PRIMARY KEY, created TEXT NOT NULL, sigungu_code TEXT NOT NULL, emd TEXT, addr TEXT,
        target TEXT, damage_type TEXT, tenure TEXT, can_stay INTEGER, needs_help INTEGER,
        phone TEXT, photos TEXT, source TEXT NOT NULL DEFAULT 'web', delete_after TEXT NOT NULL)""")


def submit(c, rec: dict, created: date, delete_after: date, source: str = "web") -> str:
    ensure(c)
    rid = uuid.uuid4().hex[:12]
    c.execute("INSERT INTO reports VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (rid, created.isoformat(), rec["sigungu_code"], rec.get("emd") or "", rec.get("addr") or "",
               rec["target"], rec["damage_type"], rec.get("tenure") or "", _b(rec.get("can_stay")), _b(rec.get("needs_help")),
               re.sub(r"\D", "", rec.get("phone") or ""), json.dumps(rec.get("photos", []), ensure_ascii=False),
               source, delete_after.isoformat()))
    return rid


def delete(c, rid: str) -> bool:
    ensure(c)
    return c.execute("DELETE FROM reports WHERE id=?", (rid,)).rowcount == 1


def purge(c, today: date) -> int:
    ensure(c)
    return c.execute("DELETE FROM reports WHERE delete_after <= ?", (today.isoformat(),)).rowcount


def _b(v):
    return None if v is None else int(bool(v))


def _mask(phone: str) -> str:
    return phone[:3] + "-****-" + phone[-4:] if len(phone) >= 8 else "—"


def _sig(photos: list[dict], key: str) -> bool | None:
    """사진 여러 장의 판정 → 하나라도 불일치면 False, 하나라도 확인이면 True, 아니면 None(정보 없음)."""
    vals = [p.get(key) for p in photos]
    if any(v is False for v in vals):
        return False
    if any(v is True for v in vals):
        return True
    return None


def triage(row: dict, same_emd: int) -> dict:
    """방문 순서 분류 — 규칙과 이유를 그대로 보여 준다(점수 블랙박스 없음)."""
    photos = row["photos"]
    t, g, f = _sig(photos, "time_ok"), _sig(photos, "place_ok"), _sig(photos, "flood_hit")
    first, check, ready = [], [], []
    if row["damage_type"] in HEAVY:
        first.append(f"{row['damage_type']} — 주거 사용이 어려울 수 있는 구조 피해")
    if row["can_stay"] == 0:
        first.append("집에서 지낼 수 없다고 응답")
    if row["needs_help"] == 1:
        first.append("방문 때 도움이 필요하다고 응답")
    if not photos:
        check.append("사진 점검 기록 없음 — 복구 전 상태 확인 필요")
    if t is False:
        check.append("촬영 시각이 재난 이전이거나 이상함")
    if g is False:
        check.append("촬영 위치가 신고 시·군 밖")
    if photos and t is True and g is True and f is True:
        ready.append("사진 시각·위치 확인 + 홍수경보 영향범위 안")
    if same_emd >= 5:
        ready.append(f"같은 읍·면·동 접수 {same_emd}건 — 묶어서 방문 가능")
    tier = FIRST if first else CHECK if check else READY if any(r.startswith("사진") for r in ready) else NORMAL
    return {"tier": tier, "reasons": first + check + ready, "time_ok": t, "place_ok": g, "flood_hit": f}


def board(c, sigungu: str, as_of: date) -> dict:
    """지자체 화면 — 기준일까지 접수된 기록을 방문 순서대로."""
    ensure(c)
    cols = [d[1] for d in c.execute("PRAGMA table_info(reports)")]
    rows = [dict(zip(cols, r)) for r in c.execute(
        "SELECT * FROM reports WHERE sigungu_code=? AND created<=? ORDER BY created", (sigungu, as_of.isoformat()))]
    for r in rows:
        r["photos"] = json.loads(r["photos"] or "[]")
    per_emd = Counter(r["emd"] for r in rows)
    out = []
    for r in rows:
        tri = triage(r, per_emd[r["emd"]])
        out.append({"id": r["id"], "created": r["created"], "emd": r["emd"], "addr": r["addr"], "target": r["target"],
                    "damage_type": r["damage_type"], "tenure": r["tenure"], "phone": _mask(r["phone"]),
                    "n_photos": len(r["photos"]), "same_emd": per_emd[r["emd"]], "demo": r["source"] == "demo", **tri})
    out.sort(key=lambda x: (ORDER[x["tier"]], x["created"]))
    for i, x in enumerate(out, 1):
        x["rank"] = i
    n = Counter(x["tier"] for x in out)
    return {"as_of": as_of.isoformat(), "total": len(out), "by_tier": {k: n.get(k, 0) for k in ORDER},
            "by_emd": per_emd.most_common(), "rows": out, "demo": any(x["demo"] for x in out),
            "rules": [f"{FIRST}: 반파·전파·유실, 집에서 지낼 수 없음, 방문 때 도움 필요 중 하나",
                      f"{CHECK}: 사진 점검 기록 없음, 촬영 시각 이상, 촬영 위치가 시·군 밖 중 하나",
                      f"{READY}: 사진 시각·위치 확인 + 홍수경보 영향범위 안 — 확인 자료가 갖춰진 건(방문 순서는 담당자 판단)",
                      f"{NORMAL}: 그 밖",
                      "분류는 방문 순서를 돕는 보조예요. 피해 인정·지원 대상은 담당 공무원의 피해사실 확인으로 정해요."]}


# ── 시연 데이터 ──────────────────────────────────────────────
_ROADS = {"48220": {"광도면": "통영시 광도면 죽림5로", "무전동": "통영시 무전대로", "북신동": "통영시 북신로", "봉평동": "통영시 봉평로",
                    "산양읍": "통영시 산양읍 산양일주로", "도산면": "통영시 도산면 도산일주로", "미수동": "통영시 미수해안로"},
          "48310": {"고현동": "거제시 고현로", "장평동": "거제시 장평로", "옥포2동": "거제시 옥포대첩로", "사등면": "거제시 사등면 거제대로",
                    "아주동": "거제시 아주로", "장승포동": "거제시 장승로", "연초면": "거제시 연초면 연하해안로"}}


def _photo(rnd, ok_time=True, ok_place=True, flood=True) -> dict:
    return {"sha256": "%064x" % rnd.getrandbits(256), "time_ok": ok_time, "place_ok": ok_place, "flood_hit": flood}


def seed_demo(c, start: date = date(2026, 8, 19), n: int = 26) -> int:
    """시연용 접수 기록 — 화면에 '시연용' 표시, 번호는 010-0000-(문자 발송 안 함)."""
    ensure(c)
    rnd = random.Random(1110)
    k = 0
    for sig, emds in _ROADS.items():
        names = list(emds)
        for i in range(n // 2):
            emd = names[0] if i % 3 == 0 else rnd.choice(names)   # 한 동에 접수가 몰리는 모습
            dmg = rnd.choices(["침수", "반파", "전파", "파손"], [70, 14, 6, 10])[0]
            prof = rnd.random()
            if prof < 0.6:
                photos = [_photo(rnd) for _ in range(rnd.randint(2, 5))]
            elif prof < 0.76:
                photos = [_photo(rnd, flood=None) for _ in range(rnd.randint(1, 3))]
            elif prof < 0.85:
                photos = [_photo(rnd), _photo(rnd, ok_time=False, flood=None)]
            elif prof < 0.9:
                photos = [_photo(rnd, ok_place=False, flood=None)]
            else:
                photos = []
            rec = {"sigungu_code": sig, "emd": emd, "addr": f"{emds[emd]} ○○ (시연용 주소)", "target": "주택",
                   "damage_type": dmg, "tenure": rnd.choice(["소유(거주)", "소유(거주)", "세입"]),
                   "can_stay": dmg not in HEAVY and rnd.random() > 0.04, "needs_help": rnd.random() < 0.08,
                   "phone": f"{DEMO_PHONE}{rnd.randint(1000, 9999)}", "photos": photos}
            submit(c, rec, start + timedelta(days=rnd.randint(0, 14)), date(2027, 3, 31), source="demo")
            k += 1
    return k


def clear_demo(c) -> int:
    ensure(c)
    return c.execute("DELETE FROM reports WHERE source='demo'").rowcount
