"""주소 → 시군구·행정동 판별 (행안부 도로명주소 검색 API).

API는 법정동(emdNm)과 법정동코드(admCd)를 돌려주고, 특별재난지역 선포는 행정동 기준이라
kb/admin_dong.json으로 법정동 → 행정동을 변환한다. 승인키는 환경변수 JUSO_KEY 또는 .env.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

try:
    from engine.collectlog import note_input_error, track  # noqa: E402 — 데이터 수집 기록(11.18.)
except ImportError:  # engine 폴더만 경로에 있을 때
    from collectlog import note_input_error, track  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
API = "https://business.juso.go.kr/addrlink/addrLinkApi.do"
ADMIN = json.loads((ROOT / "kb" / "admin_dong.json").read_text(encoding="utf-8"))
# 법정동 이름이 행정동 이름과 같은 경우(예: 거제 고현동·장평동) — 변환표에 없어도 그대로 행정동
_EVENTS = json.loads((ROOT / "kb" / "events.json").read_text(encoding="utf-8"))["events"]
ADMIN_NAMES: dict[str, set] = {}
SGG_NAMES: dict[str, str] = {}
for _ev in _EVENTS:
    for _sig, _a in _ev["areas"].items():
        ADMIN_NAMES.setdefault(_sig, set()).update(_a.get("emd") or [])
        SGG_NAMES[_sig] = _a["sigungu"]
# 도로명주소 API 응답 코드 중 서비스 쪽 문제 — 나머지(E00xx)는 검색어 문제(너무 짧음·특수문자·시도만 입력 등)
SYSTEM_ERRORS = {"-999", "E0001", "E0014"}


class InputError(Exception):
    """API가 검색어를 받지 않음 — 주민에게 다시 적어 달라고 안내."""


def clean(keyword: str) -> str:
    """API가 거절하는 특수문자를 빼고 공백 정리(11.25. — 검색어 문제로 실패하던 호출 줄이기)."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s\-]", " ", keyword)).strip()


def _key() -> str:
    if os.environ.get("JUSO_KEY"):
        return os.environ["JUSO_KEY"]
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("JUSO_KEY="):
                return line.split("=", 1)[1].strip()
    raise RuntimeError("도로명주소 승인키 없음 — .env에 JUSO_KEY=... 추가")


def search(keyword: str, count: int = 5) -> list[dict]:
    """검색어 문제는 InputError(실패로 세지 않음), 연결이 끊기면 한 번 더 시도."""
    kw = clean(keyword)
    if len(kw) < 2:
        note_input_error("도로명주소 API")
        raise InputError("주소를 조금 더 적어 주세요")
    try:
        return _call(kw, count)
    except InputError:
        note_input_error("도로명주소 API")
        raise


@track("도로명주소 API", len, ignore=(InputError,))
def _call(keyword: str, count: int) -> list[dict]:
    body = urllib.parse.urlencode({"confmKey": _key(), "keyword": keyword, "resultType": "json",
                                   "countPerPage": str(count), "currentPage": "1"}).encode()
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(urllib.request.Request(API, data=body), timeout=8) as r:
                res = json.loads(r.read().decode("utf-8"))["results"]
            break
        except OSError:
            if attempt == 2:
                raise
    code = res["common"]["errorCode"]
    if code != "0":
        if code in SYSTEM_ERRORS:
            raise RuntimeError(f"주소 API 오류: {res['common']['errorMessage']}")
        raise InputError(res["common"]["errorMessage"])
    return res.get("juso") or []


def guess(text: str) -> list[dict]:
    """주소 검색이 안 될 때 — 적은 글에서 시·군과 읍·면·동 이름을 찾아 후보로(인터넷 연결 없이).
    시·군 이름이 없으면 읍·면·동 이름이 한 시·군에만 있을 때만 후보로."""
    t = re.sub(r"\s+", "", text)
    sigs = [s for s, n in SGG_NAMES.items() if n in t or (len(n) > 2 and n[:-1] in t)]
    out = []
    for sig in (sigs or SGG_NAMES):
        tbl = ADMIN.get(sig) if isinstance(ADMIN.get(sig), dict) else {}
        legal, amb = tbl.get("legal_to_admin", {}), tbl.get("ambiguous", {})
        names = sorted(ADMIN_NAMES.get(sig, set()) | set(legal) | set(amb), key=len, reverse=True)
        hit = next((n for n in names if n in t), None)
        if hit or sigs:
            # 행정동 이름이면 그대로, 법정동이면 행정동으로, 여러 행정동에 걸친 법정동(옥포동)은 비워 두고 화면에서 고르게
            emd = hit if hit in ADMIN_NAMES.get(sig, set()) else legal.get(hit) if hit else None
            out.append({"sigungu_code": sig, "sigungu": SGG_NAMES[sig], "legal_emd": hit, "emd": emd,
                        "road": f"{SGG_NAMES[sig]} {hit or ''}".strip(), "guessed": True,
                        "needs_check": "주소 검색 결과가 없어 적으신 글에서 찾았어요 — 맞는지 확인해 주세요"})
    if not sigs and len(out) > 1:   # 같은 이름의 동이 여러 시·군에 있으면 고르지 않음
        return []
    return out[:3]


def resolve(row: dict) -> dict:
    """API 결과 한 건 → 엔진 Profile용 지역 정보."""
    sigungu = row["admCd"][:5]
    legal = row["emdNm"]
    out = {"sigungu_code": sigungu, "sigungu": row.get("sggNm"), "legal_emd": legal,
           "emd": None, "road": row.get("roadAddr"), "needs_check": None}
    if legal.endswith(("읍", "면")):
        out["emd"] = legal
        return out
    table = ADMIN.get(sigungu, {})
    if legal in table.get("legal_to_admin", {}):
        out["emd"] = table["legal_to_admin"][legal]
        return out
    if legal in ADMIN_NAMES.get(sigungu, set()):
        out["emd"] = legal
        return out
    if legal in table.get("ambiguous", {}):
        out["needs_check"] = f"법정동 '{legal}'은 {'·'.join(table['ambiguous'][legal])}에 걸쳐 있어요 — 읍면동을 직접 골라 주세요"
        return out
    lots = table.get("split_by_lot", {}).get(legal)
    if lots:
        main, sub = int(row.get("lnbrMnnm") or 0), int(row.get("lnbrSlno") or 0)
        for rng in lots:
            if rng["from"] <= main <= rng["to"]:
                out["emd"] = rng["admin"]
                if main in (538, 549) and sub > 2:
                    out["needs_check"] = f"{legal} {main}-{sub}번지는 행정동 경계 — 읍면동 행정복지센터 확인"
                return out
    out["needs_check"] = f"법정동 '{legal}'의 행정동 미확인 — 시군구 단위로만 매칭"
    return out


if __name__ == "__main__":
    import sys
    for row in search(" ".join(sys.argv[1:]) or "통영시 광도면 죽림5로 30", count=3):
        print(resolve(row))
