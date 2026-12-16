"""실사용 테스트 기록(11.17.) — 테스트 링크(?t=참가자번호)로 들어와 동의한 사람의 '누른 순서·걸린 시간'만 기록.

저장하는 것: 참가자 번호, 탭마다 만든 임의 세션 번호, 화면 안(A/B), 무엇을 눌렀는지(정해진 이름), 짧은 값(개수·예/아니요),
           세션 시작부터 걸린 시간(ms), 기록 시각.
저장하지 않는 것: 적은 글·질문 문장·주소·사진·전화번호·IP. 값은 정해진 글자만 허용해 자유 입력이 들어오지 않게 함.
보관: 90일 뒤 삭제(서버 시작 때).
"""
from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
KEEP_DAYS = 90

EVENTS = {
    "consent": "동의", "start": "시작", "step": "단계 이동", "ai_fill": "AI 칸 채우기", "qa": "추가 질문 답함",
    "emd_prompt": "읍·면·동 다시 물음", "emd_choice": "동 후보 고름", "mic": "녹음", "photo": "사진으로 입력", "see_list": "요약에서 지원 목록 열기",
    "result": "결과 봄", "tab": "메뉴 이동", "ask": "궁금한 점 질문", "fix_cond": "결과에서 조건 고르기",
    "back": "조건 바꾸기", "easy": "가 크게", "speak": "읽어 주기", "save": "저장", "share": "공유",
    "calendar": "캘린더", "form1": "공식 신고서", "feedback": "도움이 됐나요", "survey": "설문", "error": "오류",
    "contact": "기관 전화·안내 열기", "ev_more": "첫 화면 다른 재난 목록 열기",   # 11.25. 외부 F
    "job_more": "하시는 일 안내에서 다른 피해 대상으로 다시 보기",
    "emd_pick": "읍·면·동 큰 버튼에서 '모르겠어요'",   # 11.25. 70대 위치 단계 막힘   # 11.25. 60대 — val: farm/biz
    "oq": "한 화면 한 질문 — 본 질문",   # 11.25. 고령층 화면(C) — val: target/dmg/tenure/hh/farm/biz   # 11.24. 따로 신청 지원의 전화·바로가기 — val 예: tel:G15, url:G08D, map:D02B
}
TESTER = re.compile(r"^[A-Za-z0-9_-]{1,20}$")
SID = re.compile(r"^[a-z0-9]{8,24}$")
VAL = re.compile(r"^[A-Za-z0-9_:,.=+\-]{0,40}$")   # 숫자·짧은 영문 표식만 — 한글 자유 입력 차단

SURVEY_Q = {"q1": "지원 찾기 쉬웠나요", "q2": "안내를 믿을 수 있나요", "q3": "실제로 쓰겠나요"}
SURVEY_A = {"2": "그래요", "1": "보통", "0": "아니에요"}
# 11.21. 동의 때 연령대 한 칸(나이 자체는 받지 않음)
# 11.24. 실사용 의견 "'40대 이하'에서 40대가 어디인지 멈칫" → 20대 이하·30대·40대로 나눔. "40"은 이전 선택지(40대 이하) 기록용
AGES = {"20": "20대 이하", "30": "30대", "41": "40대", "50": "50대", "60": "60대", "70": "70대 이상", "40": "40대 이하(11.24. 이전)"}


def _age(es: list[dict]) -> str:
    for e in es:
        if e["ev"] == "consent":
            m = re.search(r"age=(\d+)", e["val"] or "")
            if m and m[1] in AGES:
                return AGES[m[1]]
    return ""


def ensure(c) -> None:
    c.execute("""CREATE TABLE IF NOT EXISTS ut_events(
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, sid TEXT NOT NULL, tester TEXT NOT NULL,
        ui TEXT NOT NULL, ev TEXT NOT NULL, step INTEGER, val TEXT, ms INTEGER)""")
    c.execute("CREATE INDEX IF NOT EXISTS ut_events_sid ON ut_events(sid)")


def valid(tester: str, sid: str, ev: str, val: str | None) -> bool:
    return bool(TESTER.match(tester or "") and SID.match(sid or "") and ev in EVENTS and VAL.match(val or ""))


def log(c, tester: str, sid: str, ui: str, ev: str, step: int | None, val: str | None, ms: int | None,
        now: datetime | None = None) -> None:
    ensure(c)
    ts = (now or datetime.now(KST)).astimezone(KST).isoformat(timespec="seconds")
    c.execute("INSERT INTO ut_events(ts, sid, tester, ui, ev, step, val, ms) VALUES (?,?,?,?,?,?,?,?)",
              (ts, sid, tester, ui, ev, step, val or None, ms))


def purge(c, now: datetime | None = None) -> int:
    ensure(c)
    cut = ((now or datetime.now(KST)) - timedelta(days=KEEP_DAYS)).astimezone(KST).isoformat(timespec="seconds")
    return c.execute("DELETE FROM ut_events WHERE ts < ?", (cut,)).rowcount


def events(c) -> list[dict]:
    ensure(c)
    cols = ["ts", "tester", "sid", "ui", "ev", "step", "val", "ms"]
    return [dict(zip(cols, r)) for r in c.execute(f"SELECT {','.join(cols)} FROM ut_events ORDER BY sid, id")]


def _sec(ms) -> int | None:
    return None if ms is None else round(ms / 1000)


def sessions(c) -> list[dict]:
    """세션(탭) 한 줄 요약 — 시트로 보기 좋게"""
    by = defaultdict(list)
    for e in events(c):
        by[e["sid"]].append(e)
    tester_age = {}   # 같은 참가자가 새 탭으로 다시 들어와 동의 기록이 없는 세션도 연령대를 이어 씀
    for es in by.values():
        if (a := _age(es)):
            tester_age[es[0]["tester"]] = a
    out = []
    for sid, es in by.items():
        first = es[0]
        res = [e for e in es if e["ev"] == "result"]
        steps = [e["step"] for e in es if e["ev"] == "step" and e["step"]]
        ai = [e["val"] for e in es if e["ev"] == "ai_fill"]
        start = next((e["val"] for e in es if e["ev"] == "start"), "")
        fb = next((e["val"] for e in reversed(es) if e["ev"] == "feedback"), None)
        sv = {}
        for e in es:
            if e["ev"] == "survey" and e["val"]:
                for kv in e["val"].split(","):
                    k, _, v = kv.partition("=")
                    if k in SURVEY_Q and v in SURVEY_A:
                        sv[k] = SURVEY_A[v]
        out.append({
            "참가자": first["tester"], "세션": sid, "연령대": _age(es) or tester_age.get(first["tester"], ""),
            "화면": first["ui"], "시작 시각": first["ts"],
            "시작 방법": {"voice": "말로 설명", "pick": "직접 고르기", "start": "내 지원 확인", "sample": "예시", "demo_sample": "시연 추천 예시", "consent": "동의하고 바로 시작"}.get(start, start),
            "결과 봄": "예" if res else "아니요",
            "결과까지(초)": _sec(res[0]["ms"]) if res else None,
            "마지막 단계": max(steps) if steps else None,
            "AI 칸 채우기": ("실패" if all(a == "fail" for a in ai) else "성공") if ai else "안 씀",
            "AI가 채운 칸 수": max((int(m.group(1)) for a in ai if (m := re.match(r"^\w+:(\d+)", a or ""))), default=None),
            "추가 질문 답함": sum(e["ev"] == "qa" for e in es),
            "읍·면·동 다시 물음": "예" if any(e["ev"] == "emd_prompt" for e in es) else "",
            "받을 수 있는 지원(건)": next((int(kv[3:]) for kv in (res[-1]["val"] or "").split(",") if kv.startswith("ok:") and kv[3:].isdigit()), None) if res else None,
            "조건 바꾸기": sum(e["ev"] in ("back", "fix_cond") for e in es),
            "본 메뉴": ",".join(dict.fromkeys(e["val"] for e in es if e["ev"] == "tab" and e["val"])),
            "질문 수": sum(e["ev"] == "ask" for e in es),
            "가 크게": "예" if any(e["ev"] == "easy" and e["val"] == "on" for e in es) else "",
            "도움이 됐나요": {"1": "예", "0": "아니요"}.get((fb or "").split(":")[0], "") if fb else "",
            **{SURVEY_Q[k]: sv.get(k, "") for k in SURVEY_Q},
            "마지막 기록(초)": _sec(es[-1]["ms"]),
        })
    out.sort(key=lambda r: r["시작 시각"], reverse=True)
    return out


def totals(rows: list[dict]) -> dict:
    n = len(rows)
    done = [r for r in rows if r["결과 봄"] == "예"]
    t = sorted(r["결과까지(초)"] for r in done if r["결과까지(초)"] is not None)
    ai = [r for r in rows if r["AI 칸 채우기"] != "안 씀"]
    return {"sessions": n, "testers": len({r["참가자"] for r in rows}), "reached_result": len(done),
            "median_sec": t[len(t) // 2] if t else None,
            "ai_used": len(ai), "ai_ok": sum(r["AI 칸 채우기"] == "성공" for r in ai),
            "helpful_yes": sum(r["도움이 됐나요"] == "예" for r in rows),
            "helpful_no": sum(r["도움이 됐나요"] == "아니요" for r in rows),
            "by_ui": {ui: sum(r["화면"] == ui for r in rows) for ui in ("A", "B", "C")},
            "by_age": _by_age(rows)}


def _by_age(rows: list[dict]) -> list[dict]:
    """연령대별 — 참가자 수, 결과까지 간 비율, 결과까지 걸린 시간 중앙값, '찾기 쉬웠다' 비율(11.21.)"""
    out = []
    for label in list(AGES.values()) + [""]:
        rs = [r for r in rows if r.get("연령대", "") == label]
        if not rs:
            continue
        done = [r for r in rs if r["결과 봄"] == "예"]
        t = sorted(r["결과까지(초)"] for r in done if r["결과까지(초)"] is not None)
        q1 = [r[SURVEY_Q["q1"]] for r in rs if r.get(SURVEY_Q["q1"])]
        out.append({"age": label or "모름", "testers": len({r["참가자"] for r in rs}), "sessions": len(rs),
                    "reached": len(done), "reach_rate": round(len(done) / len(rs) * 100),
                    "median_sec": t[len(t) // 2] if t else None,
                    "easy_yes": sum(v == "그래요" for v in q1), "easy_n": len(q1)})
    return out


def to_csv(rows: list[dict]) -> str:
    """엑셀에서 한글이 깨지지 않게 BOM 포함"""
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    return "﻿" + buf.getvalue()
