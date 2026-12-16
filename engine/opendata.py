"""공공데이터 4종 추가 수집(11.21.) — 지원 제도 후보·이재민 통계·과거 침수 흔적·재해구호 상황보고.

① 행정안전부_대한민국 공공서비스(혜택) 정보(공공데이터포털 15113968, api.odcloud.kr/api/gov24/v3/serviceList)
   - 정부24에 등록된 중앙·지자체 혜택 중 재난·이재민 관련만 → 지식베이스에 없는 것은 운영자 '새 지원 후보'
   - 판정에 바로 쓰지 않음: 원문 대조·사람 승인 뒤 kb/build_programs.py에 추가
② 행정안전부_통계연보_지역별 이재민 발생(15077971, apis.data.go.kr/1741000/DisasterVictimsOccurRegion)
   - 연도별 재해·세대수·이재민수(전국·시도) → 예상 사용자 수 근거(연평균 이재민 세대)
③ 행정안전부_침수흔적도(재난안전데이터공유플랫폼 DSSP-IF-00117)
   - 시·군별 과거 침수 기록(연도·재해명·침수심·면적) → 현황판 '이 시·군 과거 침수', 현장 조사 참고
④ 재해구호상황보고정보(같은 플랫폼 DSSP-IF-10714, 하루 1회 갱신)
   - 시·군별 재해구호 상황보고(피해 일시·원인·대피자·이재민) → 현황판 '최근 재해구호 상황'

키: ①② 공공데이터포털 인증키 DATA_GO_KR_KEY(없으면 KMA_KEY — 같은 계정 키), ③ FLOOD_TRACE_KEY, ④ RELIEF_REPORT_KEY
    (공유플랫폼은 데이터마다 이용신청 키가 따로). 키가 없으면 available=False, 화면에 '연결 예정'(서버 설정 이름은 공개 화면에 내보내지 않음, 12.15.).
원칙: 모두 공공 통계·공개 데이터(개인정보 없음). 판정 결과에는 영향 없음. 호출 한도를 위해 캐시(하루~한 달).
"""
from __future__ import annotations

import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ai.clova import env  # noqa: E402
from engine.collectlog import track  # noqa: E402

KST = timezone(timedelta(hours=9))
DATA = ROOT / "data"
TARGET = {"48310": "거제시", "48220": "통영시"}
SAFETY = "https://www.safetydata.go.kr/V2/api/"


def _get_json(url: str, timeout: int = 40):
    with urllib.request.urlopen(url, timeout=timeout) as r:   # noqa: S310 — 고정 공공 API
        return json.loads(r.read().decode("utf-8"))


def _find_rows(resp, key: str) -> list[dict]:
    """응답 래퍼가 어떻든 key 필드를 가진 레코드를 모두 찾음."""
    if isinstance(resp, list):
        return [r for x in resp for r in _find_rows(x, key)]
    if isinstance(resp, dict):
        if key in resp:
            return [resp]
        return [r for v in resp.values() if isinstance(v, (list, dict)) for r in _find_rows(v, key)]
    return []


def _total(resp) -> int | None:
    if isinstance(resp, dict):
        for k in ("totalCount", "TOTAL_COUNT", "total_count", "matchCount"):
            if k in resp:
                try:
                    return int(resp[k])
                except (TypeError, ValueError):
                    pass
        for v in resp.values():
            t = _total(v)
            if t is not None:
                return t
    if isinstance(resp, list):
        for v in resp:
            t = _total(v)
            if t is not None:
                return t
    return None


def _cache(name: str, max_age: timedelta, now: datetime, build, available: bool, need: str) -> dict:
    """캐시가 신선하면 그대로, 아니면 build()로 새로. 실패하면 옛 캐시 + stale."""
    path = DATA / name
    cached = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if cached and cached.get("fetched_at"):
        try:
            if now - datetime.fromisoformat(cached["fetched_at"]) < max_age:
                return cached
        except ValueError:
            pass
    if not available:
        return cached or {"available": False, "message": f"연결 예정 — {need}"}
    try:
        c = {"available": True, "fetched_at": now.isoformat(timespec="seconds"), **build()}
    except Exception as e:  # noqa: BLE001
        return {**(cached or {"available": False}), "stale": True, "message": f"받지 못했어요 ({type(e).__name__})"}
    DATA.mkdir(exist_ok=True)
    path.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
    return c


def data_go_kr_key() -> str | None:
    return env("DATA_GO_KR_KEY") or env("KMA_KEY")


# ── ① 공공서비스(혜택) — 새 지원 후보 ─────────────────────────────────────
GOV24 = "https://api.odcloud.kr/api/gov24/v3/serviceList"
GOV24_WORDS = ["재난", "재해", "이재민", "침수", "호우", "태풍", "풍수해", "산불", "피해주민", "피해 주민", "복구"]
DISASTER_RE = re.compile(r"재난|재해|이재민|침수|호우|태풍|풍수해|산불|피해\s?주민|피해\s?가구|피해\s?농가|피해\s?어가|피해\s?소상공인")
REGION_RE = re.compile(r"거제|통영")
REVIEW = ROOT / "kb" / "gov24_review.json"
VERDICT = {"in_kb": "이미 있음", "candidate": "새 후보", "prevent": "평시 대비(보험·예방)", "unrelated": "재난 피해 지원 아님", None: "검토 전"}


def _review() -> dict:
    try:
        return {k: v for k, v in json.loads(REVIEW.read_text(encoding="utf-8")).items() if not k.startswith("_")}
    except (OSError, ValueError):
        return {}


@track("공공서비스(혜택) API", len)
def _gov24_fetch(key: str) -> list[dict]:
    out = {}
    for w in GOV24_WORDS:
        q = urllib.parse.urlencode({"page": 1, "perPage": 500, "returnType": "JSON", "serviceKey": key, "cond[서비스명::LIKE]": w})
        for r in _find_rows(_get_json(f"{GOV24}?{q}"), "서비스ID"):
            out[r["서비스ID"]] = r
    return list(out.values())


def _norm(s: str) -> str:
    return re.sub(r"[\s·ㆍ\-()「」『』\[\]]", "", s or "")


def gov24_classify(rows: list[dict], kb_names: list[str], review: dict | None = None) -> list[dict]:
    """재난 관련이고(서비스명·지원대상·선정기준), 중앙·경상남도(도)·거제·통영 것만(경남 다른 시·군 제외, 11.21.).
    사람이 검토한 결과(kb/gov24_review.json)가 있으면 그 판정, 없으면 이름이 비슷한 지식베이스 항목으로 in_kb, 아니면 '검토 전'."""
    names = [_norm(n) for n in kb_names if n]
    review = _review() if review is None else review
    out = []
    for r in rows:
        text = " ".join(str(r.get(k) or "") for k in ("서비스명", "서비스목적요약", "지원대상", "선정기준"))
        if not DISASTER_RE.search(text):
            continue
        org, otype = r.get("소관기관명") or "", r.get("소관기관유형") or ""
        central = "중앙" in otype or not re.search(r"(시|군|구|도)$", org)
        if not (central or org.strip() in ("경상남도", "경남") or REGION_RE.search(org)):
            continue
        n = _norm(r.get("서비스명"))
        rv = review.get(str(r.get("서비스ID"))) or {}
        in_kb = rv.get("verdict") == "in_kb" or (not rv and any(n and (n in k or k in n) for k in names if len(k) >= 4))
        verdict = rv.get("verdict") or ("in_kb" if in_kb else None)
        out.append({"id": r.get("서비스ID"), "name": r.get("서비스명"), "org": org, "org_type": otype, "dept": r.get("부서명"),
                    "type": r.get("지원유형"), "target": (r.get("지원대상") or "")[:300], "content": (r.get("지원내용") or "")[:300],
                    "how": (r.get("신청방법") or "")[:200], "deadline": r.get("신청기한"), "url": r.get("상세조회URL"),
                    "phone": r.get("전화문의"), "updated": r.get("수정일시"), "local": bool(REGION_RE.search(org) or org.strip() == "경상남도"),
                    "in_kb": in_kb, "verdict": verdict, "verdict_label": VERDICT.get(verdict, "검토 전"),
                    "kb": rv.get("kb"), "note": rv.get("note")})
    order = {None: 0, "candidate": 1, "in_kb": 2, "prevent": 3, "unrelated": 4}
    out.sort(key=lambda x: (order.get(x["verdict"], 0), not x["local"], x["name"] or ""))
    return out


def gov24_candidates(kb_names: list[str], now: datetime | None = None, key: str | None = None, fetch=None) -> dict:
    now = now or datetime.now(KST)
    key = key if key is not None else data_go_kr_key()

    def build():
        rows = (fetch or _gov24_fetch)(key)
        items = gov24_classify(rows, kb_names)
        return {"source": "행정안전부_대한민국 공공서비스(혜택) 정보(공공데이터포털)", "scanned": len(rows), "items": items,
                "rows": rows}
    d = _cache("gov24_candidates_v2.json", timedelta(days=7), now, build, bool(key),
                  "공공데이터포털 「행정안전부_대한민국 공공서비스(혜택) 정보」 활용신청(자동승인)")
    if d.get("rows") is not None:   # 검토 기록이 바뀌면 다시 부르지 않고 저장된 원 행으로 다시 분류
        d = {**d, "items": gov24_classify(d["rows"], kb_names)}
    items = d.get("items") or []
    d["new"] = sum(i.get("verdict") in (None, "candidate") for i in items)
    d["by_verdict"] = {VERDICT[k]: sum(i.get("verdict") == k for i in items) for k in VERDICT}
    return {k: v for k, v in d.items() if k != "rows"}


# ── ② 이재민 발생 통계 — 예상 사용자 수 근거 ───────────────────────────────
VICTIMS = "https://apis.data.go.kr/1741000/DisasterVictimsOccurRegion/getDisasterVictimsOccurRegionList"


def _num(v) -> int:
    try:
        return int(float(re.sub(r"[^\d.\-]", "", str(v)) or 0))
    except ValueError:
        return 0


@track("이재민 발생 통계 API", len)
def _victims_fetch(key: str, years: list[int]) -> list[dict]:
    out = []
    for y in years:
        q = urllib.parse.urlencode({"ServiceKey": key, "pageNo": 1, "numOfRows": 200, "type": "json", "bas_yy": y})
        for r in _find_rows(_get_json(f"{VICTIMS}?{q}"), "tot_houshol"):
            out.append({**r, "bas_yy": r.get("bas_yy") or y})
    return out


TOTAL_RE = re.compile(r"^\s*(합\s*계|총\s*계|소\s*계|계|총|전\s*체|total)\s*$", re.I)   # 실데이터: 2016~2022 '총', 2023 '합계'(disst_occu)


def _drop_totals(rows: list[dict]) -> tuple[list[dict], int]:
    """연도 안의 합계·소계 행을 뺌(11.21. 대조) — 이름이 '계·합계·소계'이거나 비어 있는 행, 또는 값이 나머지 행의 합과 같은 행."""
    keep = [r for r in rows if not (TOTAL_RE.match(str(r.get("disst_nm") or "")) or TOTAL_RE.match(str(r.get("disst_occu") or ""))
                                    or (not str(r.get("disst_nm") or "").strip() and not str(r.get("disst_occu") or "").strip()))]
    dropped = len(rows) - len(keep)
    for r in list(keep):   # 이름으로 못 거른 합계 행: 세대·인원이 둘 다 나머지 합과 같으면 합계
        rest = [x for x in keep if x is not r]
        if rest and _num(r.get("tot_houshol")) > 0 and _num(r.get("tot_houshol")) == sum(_num(x.get("tot_houshol")) for x in rest) \
                and _num(r.get("tot_prsnum")) == sum(_num(x.get("tot_prsnum")) for x in rest):
            keep.remove(r); dropped += 1
            break
    return keep, dropped


def victims_summarize(rows: list[dict]) -> dict:
    by, raw = {}, {}
    for r in rows:
        raw.setdefault(str(r.get("bas_yy")), []).append(r)
    rows, dropped = [], 0
    for y in raw:
        k, d = _drop_totals(raw[y]); rows += k; dropped += d
    for r in rows:
        y = str(r.get("bas_yy"))
        b = by.setdefault(y, {"year": int(y), "events": 0, "households": 0, "persons": 0, "gn_households": 0, "gn_persons": 0})
        b["events"] += 1
        b["households"] += _num(r.get("tot_houshol"))
        b["persons"] += _num(r.get("tot_prsnum"))
        b["gn_households"] += _num(r.get("lgyeongnam_houshol"))
        b["gn_persons"] += _num(r.get("lgyeongnam_prsnum"))
    years = sorted(by.values(), key=lambda x: x["year"])
    n = len(years) or 1
    hs = sorted(y["households"] for y in years)
    med = (hs[(n - 1) // 2] + hs[n // 2]) / 2 if years else 0   # 한 해(예: 2022 수도권 호우·힌남노)가 평균을 크게 끌어올려 중앙값을 같이 씀
    return {"years": years, "dropped_total_rows": dropped, "median_households": round(med),
            "avg": {"households": round(sum(y["households"] for y in years) / n), "persons": round(sum(y["persons"] for y in years) / n),
                    "gn_households": round(sum(y["gn_households"] for y in years) / n)},
            "span": f"{years[0]['year']}~{years[-1]['year']}" if years else ""}


def victims_stats(now: datetime | None = None, key: str | None = None, fetch=None) -> dict:
    now = now or datetime.now(KST)
    key = key if key is not None else data_go_kr_key()
    years = list(range(now.year - 11, now.year))

    def build():
        rows = (fetch or _victims_fetch)(key, years)
        cols = ("bas_yy", "disst_occu", "disst_nm", "tot_houshol", "tot_prsnum", "lgyeongnam_houshol", "lgyeongnam_prsnum")
        return {"source": "행정안전부_통계연보_지역별 이재민 발생(재해연보, 공공데이터포털)", **victims_summarize(rows),
                "rows": [{k: r.get(k) for k in cols} for r in rows]}   # 원 행(대조용, 공개 통계)
    return _cache("victims_stats_v2.json", timedelta(days=30), now, build, bool(key),
                  "공공데이터포털 「행정안전부_통계연보_지역별 이재민 발생」 활용신청(자동승인)")


# ── ③④ 재난안전데이터공유플랫폼 페이지 넘기기 ─────────────────────────────
def _safety_pages(api: str, key: str, keep, pages: int, field: str, size: int = 1000, tail: int = 0) -> list[dict]:
    """조회 조건이 없는 API라 페이지를 넘기며 keep()에 맞는 것만. tail>0이면 마지막 tail쪽도(최신이 뒤에 쌓이는 경우)."""
    def page(n):
        q = urllib.parse.urlencode({"serviceKey": key, "pageNo": n, "numOfRows": size, "returnType": "json"})
        return _get_json(f"{SAFETY}{api}?{q}", timeout=60)
    first = page(1)
    total = _total(first) or 0
    last = max(1, -(-total // size)) if total else 1
    nums = list(range(2, min(last, pages) + 1)) + (list(range(max(2, last - tail + 1), last + 1)) if tail else [])
    seen, out = set(), []
    for n, resp in [(1, first)] + [(n, None) for n in sorted(set(nums))]:
        rows = _find_rows(resp if resp is not None else page(n), field)
        for r in rows:
            k = json.dumps({x: r.get(x) for x in ("SN", "SITU_RPT_MNG_NO")}, ensure_ascii=False)
            if k not in seen and keep(r):
                seen.add(k); out.append(r)
    return out


def _sgg(r: dict) -> str:
    """법정동시군구코드가 5자리(48310)든 3자리(310)든, 법정동코드(10자리)든 시·군 5자리로."""
    c = re.sub(r"\D", "", str(r.get("STDG_SGG_CD") or r.get("STDG_CD") or ""))
    p = re.sub(r"\D", "", str(r.get("STDG_CTPV_CD") or ""))
    if len(c) >= 5:
        return c[:5]
    return (p[:2] + c.zfill(3)) if p and c else c


@track("침수흔적도 API", len)
def _flood_fetch(key: str) -> list[dict]:
    rows = _safety_pages("DSSP-IF-00117", key, lambda r: _sgg(r) in TARGET, pages=80, field="SN")
    return [{k: v for k, v in r.items() if k != "GEOM"} for r in rows]   # 지오메트리는 크고 화면에 안 씀


def flood_summarize(rows: list[dict]) -> dict:
    out = {}
    for r in rows:
        c = _sgg(r)
        if c not in TARGET:
            continue
        s = out.setdefault(c, {"sigungu": TARGET[c], "records": 0, "max_depth_m": 0.0, "area_m2": 0.0, "events": {}})
        s["records"] += 1
        try:
            d = float(str(r.get("FLDN_DOWA") or 0))
        except ValueError:
            d = 0.0
        s["max_depth_m"] = max(s["max_depth_m"], d)
        try:
            s["area_m2"] += float(r.get("FLDN_AREA") or 0)
        except (TypeError, ValueError):
            pass
        ek = f"{r.get('FLDN_YR') or ''} {r.get('FLDN_DST_NM') or ''}".strip()
        e = s["events"].setdefault(ek, {"year": str(r.get("FLDN_YR") or ""), "name": r.get("FLDN_DST_NM") or "", "records": 0,
                                         "start": r.get("FLDN_BGNG_YMD"), "cause": (r.get("FLDN_CS_DTL_NM") or "")[:80]})
        e["records"] += 1
    for s in out.values():
        s["events"] = sorted(s["events"].values(), key=lambda e: e["year"], reverse=True)
        s["area_m2"] = round(s["area_m2"])
    return out


def flood_traces(now: datetime | None = None, key: str | None = None, fetch=None) -> dict:
    now = now or datetime.now(KST)
    key = key if key is not None else env("FLOOD_TRACE_KEY")

    def build():
        return {"source": "행정안전부_침수흔적도(재난안전데이터공유플랫폼 DSSP-IF-00117)", "by_sigungu": flood_summarize((fetch or _flood_fetch)(key))}
    return _cache("flood_traces.json", timedelta(days=7), now, build, bool(key),
                  "재난안전데이터공유플랫폼 「행정안전부_침수흔적도」 이용 승인 뒤 표시돼요")


@track("재해구호 상황보고 API", len)
def _relief_fetch(key: str) -> list[dict]:
    return _safety_pages("DSSP-IF-10714", key, lambda r: _sgg(r) in TARGET and str(r.get("DEL_YN") or "N") != "Y", pages=5, field="SITU_RPT_MNG_NO", tail=5)


def relief_summarize(rows: list[dict]) -> dict:
    out = {}
    for r in rows:
        c = _sgg(r)
        if c not in TARGET or str(r.get("TMPR_STRG_YN") or "N") == "Y":
            continue
        out.setdefault(c, []).append({"at": r.get("DAM_DT") or r.get("FRST_REG_DT"), "year": r.get("MSTN_YR"),
                                      "cause": (r.get("DAM_CS_CN") or "")[:160], "dead": _num(r.get("DCSD_CNT")),
                                      "injured": _num(r.get("INJPSN_CNT")), "evacuees": (r.get("EVPE_DSSTR_ETC") or "")[:200],
                                      "relief": (r.get("SLGN_ACTV_PRCON_ETC") or "")[:200]})
    for c in out:
        out[c].sort(key=lambda x: str(x["at"] or ""), reverse=True)
        out[c] = out[c][:30]
    return out


def relief_reports(now: datetime | None = None, key: str | None = None, fetch=None) -> dict:
    now = now or datetime.now(KST)
    key = key if key is not None else env("RELIEF_REPORT_KEY")

    def build():
        return {"source": "행정안전부 재해구호상황보고정보(재난안전데이터공유플랫폼 DSSP-IF-10714)", "by_sigungu": relief_summarize((fetch or _relief_fetch)(key))}
    return _cache("relief_reports.json", timedelta(hours=20), now, build, bool(key),
                  "재난안전데이터공유플랫폼 「재해구호상황보고정보」 이용 승인 뒤 표시돼요")
