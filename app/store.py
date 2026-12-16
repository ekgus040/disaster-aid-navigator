"""피해 정보 저장 → 선포·공고 반영 시 재매칭 → 문자 알림.

신청서 원칙: 성명·주민번호 미수집, 휴대전화 번호만, 마지막 지원 신청 기한 + 90일 후 자동 삭제, 즉시 삭제 가능.
MVP는 SQLite. 운영 시 Naver Cloud DB(PostgreSQL) + 번호 암호화(KMS)로 옮긴다.
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT))
from match import Profile, changes, load_kb, today_kst  # noqa: E402

from ai.clova import Sens  # noqa: E402
from app import insight  # noqa: E402
from app import push  # noqa: E402
from app import reports  # noqa: E402

DB = ROOT / "data" / "app.db"
EVENT = "EV-2026-08-GN-RAIN"


def _conn(path: Path = DB) -> sqlite3.Connection:
    path.parent.mkdir(exist_ok=True)
    c = sqlite3.connect(path)
    c.execute("""CREATE TABLE IF NOT EXISTS subscribers(
        id TEXT PRIMARY KEY, phone TEXT NOT NULL, profile TEXT NOT NULL,
        last_checked TEXT NOT NULL, created TEXT NOT NULL, delete_after TEXT NOT NULL)""")
    # 웹 푸시 구독(11.11.) — 휴대전화 번호 없이 기기 알림 주소만. 보관 기한은 문자 구독과 같음
    c.execute("""CREATE TABLE IF NOT EXISTS push_subs(
        id TEXT PRIMARY KEY, endpoint TEXT UNIQUE NOT NULL, sub TEXT NOT NULL, profile TEXT NOT NULL,
        last_checked TEXT NOT NULL, created TEXT NOT NULL, delete_after TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS notifications(
        id INTEGER PRIMARY KEY AUTOINCREMENT, subscriber TEXT, sent_on TEXT, kind TEXT, text TEXT, dry_run INTEGER)""")
    insight.ensure(c)
    reports.ensure(c)
    return c


def retention_date() -> date:
    """마지막 지원 신청 기한 + 90일."""
    _, events = load_kb()
    last = max(date.fromisoformat(d["date"]) for d in events[EVENT]["deadlines"])
    return last + timedelta(days=90)


def norm_phone(phone: str) -> str:
    """'010-1234-5678'과 '01012345678'을 같은 번호로 — 같은 사람에게 문자가 두 번 가던 문제(10.31. 점검)."""
    return re.sub(r"\D", "", phone or "")


def subscribe(phone: str, profile: dict, as_of: date, path: Path = DB) -> str:
    """같은 번호·같은 조건으로 다시 신청하면 새로 만들지 않고 기존 신청의 기준일만 갱신(중복 문자 방지).
    기준일은 앞으로만 옮김 — 더 과거 기준일로 다시 신청해 이미 보낸 알림이 또 가던 문제(10.31. 점검)."""
    phone = norm_phone(phone)
    prof = json.dumps(profile, ensure_ascii=False, sort_keys=True)
    with _conn(path) as c:
        rows = [r for r in c.execute("SELECT id, profile, last_checked, phone FROM subscribers") if norm_phone(r[3]) == phone]
        for sid, p, last, _ in rows:  # 예전에 하이픈 넣어 저장된 번호도 같은 번호로
            if json.dumps(json.loads(p), ensure_ascii=False, sort_keys=True) == prof:
                c.execute("UPDATE subscribers SET last_checked=?, delete_after=? WHERE id=?",
                          (max(as_of.isoformat(), last), retention_date().isoformat(), sid))
                return sid
    sid = uuid.uuid4().hex[:12]
    with _conn(path) as c:
        c.execute("INSERT INTO subscribers VALUES (?,?,?,?,?,?)",
                  (sid, phone, json.dumps(profile, ensure_ascii=False), as_of.isoformat(),
                   today_kst().isoformat(), retention_date().isoformat()))
    return sid


def unsubscribe(sid: str, path: Path = DB) -> bool:
    with _conn(path) as c:
        n = c.execute("DELETE FROM subscribers WHERE id=?", (sid,)).rowcount
        c.execute("DELETE FROM notifications WHERE subscriber=?", (sid,))
    return n == 1


def purge_expired(today: date, path: Path = DB) -> int:
    """보관 기한(마지막 신청 기한 + 90일)이 된 날 삭제 — 동의 문구 '90일 뒤 자동 삭제'에 맞춰 91일째가 아니라 90일째(10.31. 정리).
    신청 뒤 기한이 연장됐으면 지금 지식베이스 기준 보관 기한까지 둠(신청 때 정한 날짜로 일찍 지우지 않음)."""
    keep_until = retention_date().isoformat()
    with _conn(path) as c:
        ids = [r[0] for r in c.execute("SELECT id FROM subscribers WHERE max(delete_after, ?) <= ?",
                                       (keep_until, today.isoformat()))]
        for i in ids:
            c.execute("DELETE FROM notifications WHERE subscriber=?", (i,))
            c.execute("DELETE FROM subscribers WHERE id=?", (i,))
        reports.purge(c, today)   # 사전 접수 피해 기록도 같은 보관 기한
        pids = [r[0] for r in c.execute("SELECT id FROM push_subs WHERE max(delete_after, ?) <= ?", (keep_until, today.isoformat()))]
        for i in pids:
            c.execute("DELETE FROM notifications WHERE subscriber=?", (i,))
            c.execute("DELETE FROM push_subs WHERE id=?", (i,))
    return len(ids) + len(pids)


def push_subscribe(sub: dict, profile: dict, as_of: date, path: Path = DB) -> str:
    """같은 기기(endpoint)로 다시 신청하면 조건·기준일만 갱신. 기준일은 앞으로만."""
    prof = json.dumps(profile, ensure_ascii=False, sort_keys=True)
    with _conn(path) as c:
        row = c.execute("SELECT id, last_checked FROM push_subs WHERE endpoint=?", (sub["endpoint"],)).fetchone()
        if row:
            c.execute("UPDATE push_subs SET sub=?, profile=?, last_checked=?, delete_after=? WHERE id=?",
                      (json.dumps(sub), prof, max(as_of.isoformat(), row[1]), retention_date().isoformat(), row[0]))
            return row[0]
        sid = "p" + uuid.uuid4().hex[:11]
        c.execute("INSERT INTO push_subs VALUES (?,?,?,?,?,?,?)",
                  (sid, sub["endpoint"], json.dumps(sub), prof, as_of.isoformat(), today_kst().isoformat(),
                   retention_date().isoformat()))
    return sid


def push_unsubscribe(sid: str, path: Path = DB) -> bool:
    with _conn(path) as c:
        n = c.execute("DELETE FROM push_subs WHERE id=?", (sid,)).rowcount
        c.execute("DELETE FROM notifications WHERE subscriber=?", (sid,))
    return n == 1


def push_get(sid: str, path: Path = DB) -> dict | None:
    with _conn(path) as c:
        row = c.execute("SELECT sub FROM push_subs WHERE id=?", (sid,)).fetchone()
    return json.loads(row[0]) if row else None


def _push_body(text: str) -> str:
    return text.replace("[재난지원 내비게이터] ", "").replace(" 링크에서 확인하세요.", "")


def run_push_update(as_of: date, dry_run: bool = True, path: Path = DB, mvp_only: bool = True) -> list[dict]:
    """run_update와 같은 재매칭을 웹 푸시 구독자에게 — 결과가 바뀐 기기에만 알림."""
    out = []
    with _conn(path) as c:
        for sid, sub, prof, last in list(c.execute("SELECT id, sub, profile, last_checked FROM push_subs")):
            p = json.loads(prof)
            if as_of <= date.fromisoformat(last):
                continue
            notes = changes(Profile(p["sigungu_code"], p.get("emd") or "", p["target"], p["damage_type"], p.get("extra", {})),
                            EVENT, date.fromisoformat(last), as_of, mvp_only=mvp_only)
            if not notes:
                continue
            text = message(notes)
            res = push.send(json.loads(sub), "지원이 바뀌었어요", _push_body(text), "/", dry_run=dry_run)
            row = {"subscriber": sid, "phone": "이 기기 알림", "type": "PUSH", "text": text, "dry_run": res["dry_run"], "notes": notes}
            if res.get("gone"):
                c.execute("DELETE FROM push_subs WHERE id=?", (sid,))
                out.append({**row, "error": "알림이 해지된 기기 — 구독 삭제"})
                continue
            if res.get("error"):
                out.append({**row, "error": res["error"]})
                continue
            if not dry_run:
                c.execute("INSERT INTO notifications(subscriber, sent_on, kind, text, dry_run) VALUES (?,?,?,?,0)",
                          (sid, as_of.isoformat(), "PUSH", text))
                c.execute("UPDATE push_subs SET last_checked=?, delete_after=max(delete_after, ?) WHERE id=?",
                          (as_of.isoformat(), retention_date().isoformat(), sid))
            out.append(row)
    return out


def push_prealert(sigungus: list[str], text: str, dry_run: bool = True, today: date | None = None, path: Path = DB) -> list[dict]:
    today = today or today_kst()
    out = []
    with _conn(path) as c:
        sent = {r[0] for r in c.execute("SELECT subscriber FROM notifications WHERE kind='PRE' AND sent_on=? AND dry_run=0",
                                        (today.isoformat(),))}
        for sid, sub, prof in list(c.execute("SELECT id, sub, profile FROM push_subs")):
            if json.loads(prof).get("sigungu_code") not in sigungus or sid in sent:
                continue
            res = push.send(json.loads(sub), "치우기 전에 사진부터", _push_body(text), "/", dry_run=dry_run)
            if res.get("gone"):
                c.execute("DELETE FROM push_subs WHERE id=?", (sid,))
            if not res["dry_run"] and not res.get("error"):
                c.execute("INSERT INTO notifications(subscriber, sent_on, kind, text, dry_run) VALUES (?,?,?,?,0)",
                          (sid, today.isoformat(), "PRE", text))
            out.append({"subscriber": sid, "phone": "이 기기 알림", "type": "PUSH", "text": text, "dry_run": res["dry_run"],
                        **({"error": res["error"]} if res.get("error") else {})})
    return out


def message(notes: list[dict]) -> str:
    new = [n["name"] for n in notes if n["type"] == "새로 해당되는 지원"]
    moved = [n for n in notes if n["type"] == "기한 변경"]
    parts = []
    if new:
        parts.append(f"새로 해당되는 지원 {len(new)}건: {new[0]}" + (f" 외 {len(new) - 1}건" if len(new) > 1 else ""))
    for m in moved[:2]:
        # 언론 보도만 확인된 기한은 문자에도 표시(10.31. 점검 — 화면과 같은 원칙)
        parts.append(f"{m['name']} 기한 {m['from'][5:].replace('-', '/')}→{m['to'][5:].replace('-', '/')}"
                     + ("" if m.get("verified", True) else "(보도 기준, 시청 확인)"))
    return "[재난지원 내비게이터] " + " / ".join(parts) + ". 링크에서 확인하세요."


def run_update(as_of: date, dry_run: bool = True, path: Path = DB, mvp_only: bool = True) -> list[dict]:
    """선포 확대·공고 반영 후 호출 → 구독자 전원 재매칭 → 바뀐 사람에게만 알림."""
    sens, demo_sens, out = Sens(dry_run=dry_run), Sens(dry_run=True), []
    with _conn(path) as c:
        rows = list(c.execute("SELECT id, phone, profile, last_checked FROM subscribers"))
        for sid, phone, prof, last in rows:
            p = json.loads(prof)
            if as_of <= date.fromisoformat(last):
                continue  # 이미 확인한 시점보다 과거 기준으로는 비교하지 않음(기한이 거꾸로 바뀐 문자 방지)
            notes = changes(Profile(p["sigungu_code"], p.get("emd") or "", p["target"], p["damage_type"], p.get("extra", {})),
                            EVENT, date.fromisoformat(last), as_of, mvp_only=mvp_only)
            if not notes:
                continue
            text = message(notes)
            is_demo = norm_phone(phone).startswith(norm_phone(insight.DEMO_PHONE))
            res = (demo_sens if is_demo else sens).send(phone, text)  # 시연용 번호는 절대 발송 안 함(하이픈 유무 무관)
            if not dry_run and res["dry_run"] and not is_demo:
                # 실제 발송을 요청했는데 문자 키가 없어 미리보기로 처리됨 → 기준일을 옮기지 않아야 다음 발송 때 다시 보냄(10.31. 점검)
                out.append({"subscriber": sid, "phone": phone[:3] + "****" + phone[-4:], "type": res["type"],
                            "text": text, "dry_run": True, "notes": notes, "error": "문자 발송 키 없음 — 보내지 않음"})
                continue
            if not dry_run:  # 미리보기는 기록하지 않음 — 미리보기 뒤 실제 발송이 비어 버리던 문제 방지
                c.execute("INSERT INTO notifications(subscriber, sent_on, kind, text, dry_run) VALUES (?,?,?,?,?)",
                          (sid, as_of.isoformat(), res["type"], text, int(res["dry_run"])))
                # 기한이 연장되면 보관 기한(마지막 기한 + 90일)도 함께 늘림
                c.execute("UPDATE subscribers SET last_checked=?, delete_after=max(delete_after, ?) WHERE id=?",
                          (as_of.isoformat(), retention_date().isoformat(), sid))
            out.append({"subscriber": sid, "phone": phone[:3] + "****" + phone[-4:], "type": res["type"],
                        "text": text, "dry_run": res["dry_run"], "notes": notes})
    return out


def prealert(sigungus: list[str], text: str, dry_run: bool = True, today: date | None = None, path: Path = DB) -> list[dict]:
    """호우특보 발효 시 해당 시·군 구독자에게 '복구 전 촬영' 안내(운영자 승인 후). 같은 날 같은 번호에는 한 번만.
    시연용 번호는 절대 발송하지 않음. 판정·기준일(last_checked)은 바꾸지 않음."""
    today = today or today_kst()
    sens, demo_sens, out, done = Sens(dry_run=dry_run), Sens(dry_run=True), [], set()
    with _conn(path) as c:
        sent = {r[0] for r in c.execute("SELECT subscriber FROM notifications WHERE kind='PRE' AND sent_on=? AND dry_run=0",
                                        (today.isoformat(),))}
        for sid, phone, prof in list(c.execute("SELECT id, phone, profile FROM subscribers")):
            if json.loads(prof).get("sigungu_code") not in sigungus or sid in sent:
                continue
            key = norm_phone(phone)
            if key in done:
                continue
            done.add(key)
            is_demo = key.startswith(norm_phone(insight.DEMO_PHONE))
            res = (demo_sens if is_demo else sens).send(phone, text)
            masked = phone[:3] + "****" + phone[-4:]
            if not dry_run and res["dry_run"] and not is_demo:
                out.append({"subscriber": sid, "phone": masked, "text": text, "dry_run": True,
                            "error": "문자 발송 키 없음 — 보내지 않음"})
                continue
            if not res["dry_run"]:
                c.execute("INSERT INTO notifications(subscriber, sent_on, kind, text, dry_run) VALUES (?,?,?,?,0)",
                          (sid, today.isoformat(), "PRE", text))
            out.append({"subscriber": sid, "phone": masked, "type": res["type"], "text": text, "dry_run": res["dry_run"],
                        **({"response": res.get("response")} if not res["dry_run"] else {})})
    return out
