"""선포 자동 감지 (11.12.) — 정부 보도자료 피드 → '특별재난지역 선포' 글만 → AI ⑥ 초안 → 운영자 승인 대기함.

- 피드: 환경변수 DECL_FEEDS(쉼표 구분, RSS 2.0·Atom). 비우면 기본값(정책브리핑 행정안전부 보도자료).
- 주기: DECL_WATCH_MIN(분, 기본 30, 0이면 끔) — 서버 시작 때 백그라운드로 돎. 운영자 화면 '지금 확인'으로도 실행.
- 반영은 하지 않음. 초안은 승인 대기함에만 쌓이고, 운영자가 '초안 검토' → 미리보기 → 승인해야 반영(Layer 2와 같은 절차).
- 잘못 붙는 것을 막는 장치
  · 제목에 '특별재난지역'과 '선포'가 모두 있는 글만
  · 선포일이 글 게시일 ±10일 안이어야 그 재난에 붙임 — 몇 년 뒤 같은 지역 선포가 옛 재난에 붙지 않게
  · 지역은 AI ⑥ 규칙과 같음 — 재난에 등록된 시·군 이름이 원문에 있어야 함, '앞서 선포된' 지역은 뺌
  · 어느 재난에도 안 붙으면 '새 재난 후보'로만 표시(운영자가 새 재난을 만들지 판단)
"""
from __future__ import annotations

import html
import json
import os
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlsplit
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from engine.collectlog import track  # noqa: E402 — 데이터 수집 기록(11.18.)

ROOT = Path(__file__).resolve().parent.parent
# 행정안전부 보도자료 — RSS(게시판의 'RSS주소')와 게시판 목록 HTML을 함께 씀. 둘 중 하나만 돼도 감지(같은 글은 nttId로 한 번만)
# (11.13. 정책브리핑 dept_mois.xml은 404 → 교체)
DEFAULT_FEEDS = ["https://www.mois.go.kr/gpms/view/jsp/rss/rss.jsp?ctxCd=1012",
                 "https://www.mois.go.kr/frt/bbs/type010/commonSelectBoardList.do?bbsId=BBSMSTR_000000000008"]
# 지자체 고시·공고·새소식 게시판(11.21.) — 납부기한 연장·지방세 감면·자체 지원금·피해 신고 안내는 시·군 게시판에 먼저 올라옴.
# 재난 관련 제목만 골라 운영자 '확인할 지자체 공고'로 올림(판정에는 바로 쓰지 않음 — 원문을 AI ②로 읽고 사람이 승인해야 반영)
DEFAULT_LOCAL = ["https://www.tongyeong.go.kr/00852/00853/00858.web",                          # 통영시 고시/공고
                 "https://www.tongyeong.go.kr/00852/00853/00859.web?gcode=9078",               # 통영시 보도자료
                 "https://www.geoje.go.kr/index.geoje?menuCd=DOM_000008902001002001",           # 거제시 고시공고
                 "https://www.geoje.go.kr/board/list.geoje?boardId=BBS_0000008&menuCd=DOM_000008902001001001"]   # 거제시 새소식
LOCAL_WORDS = re.compile(r"재난|호우|태풍|산불|침수|수해|피해|이재민|구호|복구|특별재난|감면|납부기한|징수유예|기한\s?연장|지원금|재해")
LOCAL_SKIP = re.compile(r"공시송달|채용|입찰|모집 공고|과태료|청문")   # 피해·지원과 무관한 행정 공고(예: '피해' 없는 공시송달)
KST = timezone(timedelta(hours=9))
MAX_BYTES = 10_000_000   # 11.13. 행안부 RSS는 요약에 본문 HTML을 통째로 넣어 1MB 넘음 — 여유 있게
MAX_TEXT = 8000
SEEN_CAP = 1000
_lock = threading.Lock()


def feeds() -> list[str]:
    raw = os.environ.get("DECL_FEEDS", "").strip()
    return [u.strip() for u in raw.split(",") if u.strip()] if raw else list(DEFAULT_FEEDS)


def local_feeds() -> list[str]:
    raw = os.environ.get("LOCAL_FEEDS", "").strip()
    if raw.lower() in ("0", "off", "none"):
        return []
    return [u.strip() for u in raw.split(",") if u.strip()] if raw else list(DEFAULT_LOCAL)


def relevant_local(title: str) -> bool:
    return bool(LOCAL_WORDS.search(title)) and not LOCAL_SKIP.search(title)


def state_path() -> Path:
    return Path(os.environ.get("DECL_WATCH_STATE") or ROOT / "data" / "decl_watch.json")


def load_state() -> dict:
    p = state_path()
    try:
        s = json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        s = {}
    s.setdefault("seen", []); s.setdefault("inbox", []); s.setdefault("feeds", {}); s.setdefault("last_run", None)
    return s


def save_state(s: dict) -> None:
    p = state_path(); p.parent.mkdir(parents=True, exist_ok=True)
    s["seen"] = s["seen"][-SEEN_CAP:]
    tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8"); tmp.replace(p)


def _get(url: str, timeout: int = 30, retries: int = 1) -> bytes:
    """11.21. 실패 376회 중 10회(2.7%) — 행안부 RSS가 글 본문을 통째로 담아 6MB 안팎이라 15초 안에 다 못 받는 때가 있음.
    30초로 늘리고 네트워크 오류는 2초 뒤 한 번 더 받음(같은 글은 30분 뒤 다음 확인에서도 다시 보므로 놓치지는 않음)."""
    if not re.match(r"^https?://", url):
        raise ValueError("http(s) 주소만")
    req = urllib.request.Request(url, headers={"User-Agent": "disaster-navigator/1.0 (+https://disaster-navi.duckdns.org)"})
    for i in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310 — 운영자가 정한 피드만
                raw = r.read(MAX_BYTES + 1)
            break
        except (OSError, TimeoutError):   # URLError·소켓 시간 초과·연결 끊김
            if i == retries:
                raise
            time.sleep(2)
    if len(raw) > MAX_BYTES:   # 잘린 피드를 '정상 0건'으로 보이지 않게
        raise ValueError(f"피드가 너무 큼({MAX_BYTES // 1_000_000}MB 넘음) — 일부만 받아 읽지 않음")
    return raw


fetch = track("정책브리핑 보도자료 피드")(_get)
fetch_local = track("지자체 고시·공고 게시판")(_get)   # 11.21. 데이터 수집 현황에 따로 셈


def _t(el, *names) -> str:
    for n in names:
        x = el.find(n)
        if x is not None:
            return (x.text or x.get("href") or "").strip()
    return ""


def parse_feed(raw: bytes) -> list[dict]:
    """RSS 2.0(channel/item)·Atom(entry) 공통 — 제목·링크·게시일·요약."""
    root = ET.fromstring(raw)
    atom = "{http://www.w3.org/2005/Atom}"
    items = root.findall("./channel/item") or root.findall(f"{atom}entry")
    out = []
    for it in items:
        title = _t(it, "title", f"{atom}title")
        link = _t(it, "link", f"{atom}link")
        guid = _t(it, "guid", f"{atom}id") or link
        pub = _t(it, "pubDate", f"{atom}published", f"{atom}updated", "{http://purl.org/dc/elements/1.1/}date")
        desc = _t(it, "description", f"{atom}summary", f"{atom}content", "{http://purl.org/rss/1.0/modules/content/}encoded")
        link = link if re.match(r"^https?://", link or "") else ""   # javascript: 등은 버림(운영자 화면 링크)
        out.append({"title": html.unescape(title), "link": link, "guid": guid, "pub": _pubdate(pub), "desc": desc})
    return out


POST_ID = r"(?:nttId|not_ancmt_mgt_no|dataSid|[?&;]idx)=\d+"


def parse_html_list(markup: str, base: str) -> list[dict]:
    """게시판 목록 HTML → 피드와 같은 모양. RSS가 안 될 때 씀.
    표(<tr>) 게시판(행안부·거제시)과 목록(<li class="li1">) 게시판(통영시) 모두 — 글 번호 매개변수가 있는 링크만 글로 보고 첨부 내려받기는 뺌(11.21.)"""
    out, seen = [], set()
    rows = (re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", markup)
            or re.findall(r'(?is)<li[^>]*class="[^"]*li1[^"]*"[^>]*>(.*?)</li>', markup) or [markup])
    for row in rows:
        for href, label in re.findall(r'(?is)<a[^>]+href="([^"]*' + POST_ID + r'[^"]*)"[^>]*>(.*?)</a>', row):
            if "download" in href:
                continue
            href = re.sub(r";jsessionid=[^?]*", "", html.unescape(href))
            link = urljoin(base, href)
            strong = re.search(r"(?is)<strong[^>]*>(.*?)</strong>", label)   # 통영: 제목은 <strong>, 나머지는 고시번호·등록일
            title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", strong[1] if strong else label))).strip()
            if not title or link in seen:
                continue
            seen.add(link)
            d = re.search(r"(\d{4})[.-]\s?(\d{1,2})[.-]\s?(\d{1,2})", re.sub(r"<[^>]+>", " ", row)) if len(rows) > 1 else None
            out.append({"title": title, "link": link, "guid": link, "pub": date(int(d[1]), int(d[2]), int(d[3])).isoformat() if d else None,
                        "desc": ""})
    return out


def parse_any(raw: bytes, url: str) -> list[dict]:
    """RSS·Atom이면 그대로, 아니면(HTML 게시판 목록) 표에서 제목·링크·등록일."""
    head = raw[:600].lstrip().lower()
    if head.startswith(b"<?xml") or b"<rss" in head or b"<feed" in head:
        try:
            return parse_feed(raw)
        except ET.ParseError as e:   # RSS인데 깨졌으면 오류로 알림(HTML 목록으로 넘기면 '정상 0건'이 됨)
            raise ValueError(f"RSS를 읽지 못함: {e}") from None
    for enc in ("utf-8", "euc-kr"):
        try:
            return parse_html_list(raw.decode(enc), url)
        except UnicodeDecodeError:
            continue
    return parse_html_list(raw.decode("utf-8", "replace"), url)


def item_key(it: dict) -> str:
    """같은 글을 RSS·게시판 목록 양쪽에서 봐도 한 번만 — 행안부 글은 nttId."""
    link = it.get("link") or it.get("guid") or ""
    m = re.search(r"nttId=(\d+)", link)
    if m:
        return f"ntt:{m[1]}"
    g = re.search(r"(not_ancmt_mgt_no|dataSid|idx)=(\d+)", link)   # 지자체 게시판: 주소 뒤 쪽수 등이 달라도 같은 글(11.21.)
    return f"{urlsplit(link).netloc}:{g[1]}={g[2]}" if g else (it.get("guid") or link or it.get("title"))


def _pubdate(s: str) -> str | None:
    if not s:
        return None
    # 행안부 RSS는 'THU, 12 NOV 2026 16:00:00 KST' — KST를 모르면 시간대 없는 값이 돼 서버 시간(UTC)로 읽혀
    # 오후 3시 이후 글이 다음 날로 찍힘 → +0900으로 바꿔 읽음
    s2 = re.sub(r"\s(KST|Asia/Seoul)\s*$", " +0900", s.strip(), flags=re.I)
    try:
        dt = parsedate_to_datetime(s2)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt.astimezone(KST).date().isoformat()
    except (TypeError, ValueError):
        pass
    m = re.match(r"(\d{4})[-.](\d{1,2})[-.](\d{1,2})", s)
    return date(int(m[1]), int(m[2]), int(m[3])).isoformat() if m else None


def to_text(markup: str, cap: int = MAX_TEXT) -> str:
    """HTML → 줄 단위 본문(스크립트·스타일·메뉴 제거). 행안부 보도자료는 2026.4.부터 웹 본문(마크다운)이라 그대로 읽힘."""
    s = re.sub(r"(?is)<(script|style|nav|header|footer|noscript)[^>]*>.*?</\1>", " ", markup or "")
    s = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h\d)>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    lines = [re.sub(r"[ \t ]+", " ", l).strip() for l in s.splitlines()]
    return "\n".join(l for l in lines if l)[:cap]


def relevant(title: str) -> bool:
    return "특별재난지역" in title and "선포" in title


def _key(sc):
    return sorted((x["sigungu_code"], "*" if x["emd"] == "*" else ",".join(sorted(x["emd"]))) for x in sc)


def same_as(ev: dict, data: dict) -> dict | None:
    """이미 같은 날짜·같은 범위로 반영된 선포."""
    return next(({"id": x["id"], "date": x["date"], "type": x["type"]} for x in ev.get("declarations", [])
                 if x["date"] == data.get("date") and _key(x["scope"]) == _key(data.get("scope") or [])), None)


def _match(text: str, title: str, link: str, pub: str | None, events: dict, llm=None) -> list[dict]:
    from ai import declaration as ai_declaration
    out = []
    for eid, ev in events.items():
        try:
            d = ai_declaration.draft(text, ev, title, link, llm=llm)
        except ValueError:
            continue
        dt = d["data"].get("date")
        if not d["data"].get("scope") or not dt:
            continue
        if pub and abs((date.fromisoformat(dt) - date.fromisoformat(pub)).days) > 10:
            continue   # 게시일과 멀리 떨어진 선포일 — 다른 해·다른 재난일 가능성
        out.append({"event_id": eid, "event": ev.get("name", eid), "data": d["data"], "evidence": d["evidence"],
                    "dropped": d["dropped"], "method": d["method"], "same_as": same_as(ev, d["data"])})
    return out


def run(events: dict, llm=None, fetcher=None, now: datetime | None = None) -> dict:
    """피드를 한 번 훑어 새 선포 글을 승인 대기함에 넣음. 피드 오류는 기록만 하고 넘어감."""
    now = now or datetime.now(KST)
    local_fetch = fetcher or fetch_local
    fetcher = fetcher or fetch
    with _lock:
        s = load_state()
        seen = set(s["seen"]); new = []
        for url in feeds():
            st = {"at": now.isoformat(timespec="seconds"), "ok": False, "items": 0, "error": None}
            try:
                items = parse_any(fetcher(url), url)
                st.update(ok=True, items=len(items))
            except Exception as e:   # noqa: BLE001 — 네트워크·형식 오류
                st["error"] = f"{type(e).__name__}: {str(e)[:120]}"
                s["feeds"][url] = st
                continue
            s["feeds"][url] = st
            for it in items:
                k = item_key(it)
                if k in seen:
                    continue
                seen.add(k); s["seen"].append(k)
                if not relevant(it["title"]):
                    continue
                body = to_text(html.unescape(it["desc"]))
                if len(body) < 200 and it["link"]:   # 요약만 있는 피드 — 원문 페이지에서 본문
                    try:
                        page = to_text(fetcher(it["link"]).decode("utf-8", "replace"), cap=200_000)
                        i = page.find(it["title"][:12])   # 메뉴 글자를 건너뛰고 제목부터(게시판 본문 페이지)
                        body = page[i if i > 0 else 0:][:MAX_TEXT]
                    except Exception:  # noqa: BLE001
                        pass
                text = f"{it['title']}\n{body}"[:MAX_TEXT]
                m = _match(text, it["title"], it["link"], it["pub"], events, llm)
                s["next_id"] = s.get("next_id") or len(s["inbox"]) + 1   # 정리 뒤에도 번호가 겹치지 않게
                rec = {"id": f"W{s['next_id']:04d}", "title": it["title"], "link": it["link"], "pub": it["pub"],
                       "found_at": now.isoformat(timespec="seconds"), "feed": url, "text": text,
                       "status": "pending" if any(not x["same_as"] for x in m) else "applied" if m else "new_event",
                       "matches": m}
                s["inbox"].append(rec); new.append(rec["id"]); s["next_id"] += 1
        s["feeds"] = {u: v for u, v in s["feeds"].items() if u in feeds()}   # 설정에서 뺀 피드의 옛 상태는 지움(11.13.)
        # 지자체 게시판(11.21.) — 재난 관련 제목만 '지자체 공고 확인'으로. AI 초안·반영은 하지 않음(운영자가 원문을 공고 읽기로)
        lf = s.setdefault("local_feeds", {})
        for url in local_feeds():
            st = {"at": now.isoformat(timespec="seconds"), "ok": False, "items": 0, "error": None}
            try:
                items = parse_any(local_fetch(url), url)
                st.update(ok=True, items=len(items))
            except Exception as e:   # noqa: BLE001
                st["error"] = f"{type(e).__name__}: {str(e)[:120]}"
                lf[url] = st
                continue
            lf[url] = st
            for it in items:
                k = item_key(it)
                if k in seen:
                    continue
                seen.add(k); s["seen"].append(k)
                if not relevant_local(it["title"]):
                    continue
                s["next_id"] = s.get("next_id") or len(s["inbox"]) + 1
                rec = {"id": f"W{s['next_id']:04d}", "title": it["title"], "link": it["link"], "pub": it["pub"],
                       "found_at": now.isoformat(timespec="seconds"), "feed": url, "text": it["title"],
                       "status": "local", "kind": "local", "matches": []}
                s["inbox"].append(rec); new.append(rec["id"]); s["next_id"] += 1
        s["local_feeds"] = {u: v for u, v in lf.items() if u in local_feeds()}
        # 승인 대기함은 최근 300건까지 — 오래된 '반영됨·넘김·새 재난 후보'부터 정리(승인 대기는 남김)
        if len(s["inbox"]) > 300:
            keep_ids = {r["id"] for r in s["inbox"] if r["status"] == "pending"}
            rest = [r for r in s["inbox"] if r["id"] not in keep_ids][-(300 - len(keep_ids)):]
            s["inbox"] = sorted([r for r in s["inbox"] if r["id"] in keep_ids] + rest, key=lambda r: r["id"])
        s["last_run"] = now.isoformat(timespec="seconds")
        save_state(s)
    return {"new": new, "feeds": s["feeds"], "local_feeds": s["local_feeds"], "last_run": s["last_run"]}


def inbox(events: dict) -> dict:
    """승인 대기함 — 반영됐는지(같은 선포가 이제 데이터에 있는지)는 볼 때마다 다시 확인."""
    s = load_state()
    for rec in s["inbox"]:
        for m in rec["matches"]:
            ev = events.get(m["event_id"])
            m["same_as"] = same_as(ev, m["data"]) if ev else m.get("same_as")
        if rec["status"] == "pending" and rec["matches"] and all(m["same_as"] for m in rec["matches"]):
            rec["status"] = "applied"
    order = {"pending": 0, "local": 1, "new_event": 2, "applied": 3, "dismissed": 4}
    items = sorted(s["inbox"], key=lambda r: (r["pub"] or "", r["found_at"]), reverse=True)   # 최신 글 먼저
    items.sort(key=lambda r: order.get(r["status"], 9))                                        # 승인 대기 맨 위
    return {"items": items, "feeds": s["feeds"], "local_feeds": s.get("local_feeds", {}), "last_run": s["last_run"], "interval_min": interval(),
            "pending": sum(r["status"] == "pending" for r in s["inbox"]),
            "local": sum(r["status"] == "local" for r in s["inbox"])}


def dismiss(item_id: str, who: str) -> dict:
    with _lock:
        s = load_state()
        rec = next((r for r in s["inbox"] if r["id"] == item_id), None)
        if not rec:
            raise ValueError(f"없는 항목이에요: {item_id}")
        rec["status"], rec["dismissed_by"] = "dismissed", who
        save_state(s)
    return rec


def interval() -> int:
    try:
        return max(0, int(os.environ.get("DECL_WATCH_MIN", "30")))
    except ValueError:
        return 30


def start_background(get_events, get_llm, log=print) -> threading.Thread | None:
    """서버 시작 때 한 번 호출 — DECL_WATCH_MIN 분마다 run(). 0이면 끔."""
    mins = interval()
    if not mins:
        return None

    def loop():
        time.sleep(20)   # 서버가 다 뜬 뒤 첫 확인
        while True:
            try:
                r = run(get_events(), get_llm())
                if r["new"]:
                    log(f"[선포 감지] 새 글 {len(r['new'])}건: {', '.join(r['new'])}")
            except Exception as e:  # noqa: BLE001
                log(f"[선포 감지] 실패: {e}")
            time.sleep(mins * 60)

    t = threading.Thread(target=loop, name="decl-watch", daemon=True)
    t.start()
    return t
