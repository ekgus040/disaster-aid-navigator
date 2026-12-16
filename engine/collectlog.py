"""데이터 수집 기록(11.18.) — 외부 API·AI 호출마다 성공/실패·받은 건수·시각을 남겨 '수집 현황' 화면에 보여 준다.

개인정보·요청 내용은 남기지 않는다(출처 이름, 성공 여부, 건수, 시각, 오류 종류만).
파일: data/collect_log.json (COLLECT_LOG로 바꿀 수 있음). 쓰기가 실패해도 본래 호출은 그대로 진행.
"""
from __future__ import annotations

import functools
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KST = timezone(timedelta(hours=9))
_LOCK = threading.Lock()


def _path() -> Path:
    return Path(os.environ.get("COLLECT_LOG") or ROOT / "data" / "collect_log.json")


def load() -> dict:
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def record(source: str, ok: bool, n: int | None = None, error: str | None = None) -> None:
    now = datetime.now(KST).isoformat(timespec="seconds")
    with _LOCK:
        d = load()
        s = d.setdefault(source, {"calls": 0, "ok": 0, "fail": 0, "last_ok": None, "last_fail": None, "last_n": None, "last_error": None})
        s["calls"] += 1
        if ok:
            s["ok"] += 1
            s["last_ok"] = now
            if n is not None:
                s["last_n"] = n
        else:
            s["fail"] += 1
            s["last_fail"] = now
            s["last_error"] = (error or "")[:80]
        try:
            p = _path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)
        except OSError:
            pass


def note_input_error(source: str) -> None:
    """주민이 적은 검색어 문제(너무 짧음·특수문자 등)로 API가 거절한 호출 — 실패가 아니라 따로 셈(11.25.)."""
    with _LOCK:
        d = load()
        s = d.setdefault(source, {"calls": 0, "ok": 0, "fail": 0, "last_ok": None, "last_fail": None, "last_n": None, "last_error": None})
        s["input_err"] = s.get("input_err", 0) + 1
        try:
            p = _path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)
        except OSError:
            pass


def track(source: str, count=None, ignore: tuple = ()):
    """함수 호출을 감싸 성공·실패를 기록. count(결과) → 받은 건수."""
    def deco(fn):
        @functools.wraps(fn)
        def wrap(*a, **kw):
            try:
                res = fn(*a, **kw)
            except ignore:   # 호출한 쪽 사정(검색어 문제 등)은 성공·실패로 세지 않음
                raise
            except Exception as e:
                record(source, False, error=type(e).__name__)
                raise
            try:
                n = count(res) if count else None
            except Exception:  # noqa: BLE001
                n = None
            record(source, True, n)
            return res
        return wrap
    return deco
