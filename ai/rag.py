"""AI ⑦ 근거 찾아 답하기(RAG, 11.17.) — 주민 질문 → 근거 원문 검색 → LLM이 찾은 근거만 보고 답 → 가드.

흐름
1) 색인: 지원 제도 66개(조건·대상·서류·제한·근거 법령), 피해 입증 가이드(순서·신고서 칸·촬영·서류),
   재난별 선포·기한을 '근거 조각'으로 나눈다. 조각마다 출처(제목·링크)를 붙인다.
2) 검색: 키워드 검색(한글 2글자 단위 BM25 + 주민 말 → 제도 용어 바꿔 읽기)과
   CLOVA Studio 임베딩 v2(bge-m3, 키가 있을 때) 뜻 검색을 합쳐 상위 조각을 고른다.
3) 판정 붙이기: 주민의 조회 조건이 오면 판정 엔진 결과(확인 가능·추가 확인 필요 등)를 조각에 함께 붙인다.
   AI는 지원 여부를 정하지 않고 판정 엔진 결과를 그대로 전한다.
4) 생성: HCX-005가 찾은 조각만 보고 3문장 이내로 답하고 [1]처럼 출처 번호를 단다.
5) 가드: 조각에 없는 숫자·날짜, 확정 표현, 없는 출처 번호가 있으면 답을 버리고 근거 문장을 그대로 보여 준다.

키가 없거나 오류면 검색 결과의 근거 문장만 보여 준다(서비스는 멈추지 않음).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from collections import Counter
from pathlib import Path

from ai.explain import _numbers, soften

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "kb"
CACHE = ROOT / "data" / "rag_emb.json"

# 주민이 쓰는 말 → 제도 문서의 말 (검색 때 질문에 덧붙임)
SYNONYMS = {
    "세입자": "세입자 임차인 임대차 세대원 거주", "세 들어": "세입자 임차인", "월세": "세입자 임차인 임대료", "전세": "세입자 보증금 임차",
    "집주인": "소유자 주택 소유", "자가": "소유자 실거주", "내 집": "소유자 주택",
    "사진": "촬영 사진 증빙 복구 전", "찍": "촬영 사진", "증거": "증빙 촬영 사진 피해사실확인서",
    "칸": "신고서 서식 항목 체크", "체크": "신고서 간접지원 칸 체크", "어디에 적": "신고서 서식 항목",
    "언제까지": "기한 마감", "마감": "기한", "늦": "기한 지남 연장",
    "돈": "지원금 금액 재난지원금", "얼마": "금액 지원금 단가", "보상": "재난지원금 지원",
    "전기세": "전기요금 감면", "가스비": "도시가스요금 감면", "수도세": "상하수도요금 감면", "통신비": "통신 요금 감면",
    "건보료": "건강보험료 경감", "티비": "TV 수신료", "세금": "국세 지방세 유예 감면 납부기한",
    "물 찼": "침수", "물에 잠": "침수", "잠겼": "침수", "무너": "전파 반파 파손", "부서": "반파 파손",
    "가게": "사업장 소상공인", "장사": "소상공인 사업장", "회사": "중소기업 사업장", "대출": "융자 자금 대출",
    "서류": "준비 서류 제출 증명", "어디서": "담당 기관 신청 행정복지센터", "어디로": "담당 기관 신청",
    "냉장고": "가전제품 수리", "세탁기": "가전제품 수리", "마음": "심리 재난심리회복", "잠을 못": "심리 재난심리회복",
    "특별재난": "특별재난지역 선포", "선포": "특별재난지역 선포",
    "금이": "균열 소파 구조부", "금 갔": "균열 소파", "갈라": "균열 소파", "기울": "반파 구조부",
    "살 곳": "주거 공공임대 임시 구호 거주 곤란", "지낼": "주거 거주 임시 구호", "잘 곳": "주거 임시 구호",
    "차가": "자동차 차량", "차량": "자동차", "자동차": "자동차 차량", "떼": "발급", "발급": "발급 증명",
    "신고할": "피해신고서 신고", "신고서": "피해신고서 서식", "계좌": "지급 계좌", "가족 수": "가족 수 세대원 주민등록",
    "학비": "학자금 수업료 고등학생", "아이": "자녀 고등학생", "불안": "심리 재난심리회복", "우울": "심리 재난심리회복",
}
# 질문 유형 → 근거 종류 가중치(간단한 라우팅). 유형 말이 있으면 그 종류의 조각을 앞으로
INTENTS = [
    (r"언제|까지|기한|마감|며칠|늦", {"기한": 1.6}),
    (r"서류|떼|발급|준비물|증명서|확인서", {"준비 서류": 1.6}),
    (r"사진|찍|촬영", {"촬영 안내": 1.5, "입증 가이드": 1.3}),
    (r"칸|적어|적나|쓰나|기재|체크|어디에 써", {"신고서 칸": 1.5, "입증 가이드": 1.2}),
    (r"칸.{0,4}(어디|위치|몇 번)", {"F:layout": 2.0}),   # 칸 위치를 묻는 질문은 신고서 구성 조각
    (r"선포|특별재난|우리 동네", {"선포": 1.8}),
    # '반파가 뭐예요', '전파는 누가 정해요' — 지원 항목보다 피해 유형 뜻 조각을 앞으로(11.20. 실서버 점검: 근거를 못 찾던 질문)
    (r"(침수|반파|전파|유실|소파|파손|완파).*(뭐|뜻|정의|기준|누가|차이|어떻게 정|구분|판단|인정)", {"G:damage_types": 3.0}),
    (r"^(?!.*(세금|소득세|부가세|법인세|국세|지방세)).*신고(?!서)", {"pid:D01": 1.5}),   # 주민이 말하는 '신고'는 피해 신고
    # 피해 유형 + 금액 질문은 그 피해의 주택 지원부터(12.12. — '반파면 얼마?'에 긴급복지 생계비부터 답하던 문제)
    (r"(반파|전파|유실|무너|탔).*(얼마|금액|지원금)|(얼마|금액).*(반파|전파|유실)", {"pid:D02B": 1.8}),
    (r"(침수|물\s*(?:이\s*)?(?:찼|들어)|잠겼).*(얼마|금액|지원금)|(얼마|금액).*침수", {"pid:D02": 1.8}),
]
STOP = set("은 는 이 가 을 를 에 의 도 로 으로 에서 하고 해요 나요 인가요 있나요 되나요 받나요 어떻게 뭐 무엇 저 제 우리".split())


def _grams(s: str) -> list[str]:
    """한글은 2글자 단위, 영문·숫자는 단어 단위 — 형태소 분석기 없이 '세입자는'과 '세입자'를 맞추기 위함."""
    out = []
    for w in re.findall(r"[가-힣]+|[A-Za-z]+|\d+", s):
        if w in STOP:
            continue
        if re.fullmatch(r"[가-힣]+", w):
            out += [w[i:i + 2] for i in range(len(w) - 1)] or [w]
        else:
            out.append(w.lower())
    return out


def expand(q: str) -> str:
    return q + " " + " ".join(v for k, v in SYNONYMS.items() if k in q)


# ── 근거 조각 ──
def _src(s: dict) -> dict:
    return {"title": s.get("title", ""), "url": s.get("url")}


def won(n: int) -> str:
    """3500000 → '350만 원', 86100000 → '8,610만 원' (화면 표기와 같은 만 원 단위)."""
    return f"{n // 10000:,}만 원" if n % 10000 == 0 else f"{n:,}원"


def amount_text(p: dict, ev: dict | None = None) -> str | None:
    """지원 제도의 기준 금액 한 줄(12.12.) — 'AI 질문: 주택 침수 지원금은 얼마예요?'에 '지원 100%입니다'라고 답하던 문제.
    조건 문장 속 '지원 100%'(국비·지방비 부담 비율)를 금액으로 읽음 → 금액 표를 근거에 함께 붙임.
    지난 재난은 그 재난 당시 기준(Layer 2 amount_overrides)을 씀. 색인 글(검색)에는 넣지 않고 AI에게 주는 근거에만 붙임."""
    a, pid = p.get("amounts") or {}, p["id"]
    base = None
    if pid == "D02B" and a.get("unit_price_by_area"):
        r = a["unit_price_by_area"]
        base = (f"주택 연면적 구간별 단가 × 지원 {int(a['support_rate'] * 100)}%(별도 융자 60~70%) — 전파·유실 단가 {won(r[0]['전파·유실'])}({r[0]['area']})"
                f"~{won(r[-1]['전파·유실'])}({r[-1]['area']}), 반파는 그 절반")
    elif pid == "D03" and "소상공인" in a:
        base = f"업체당 소상공인 {won(a['소상공인'])}, 중소기업 {won(a['중소기업'])}"
    elif pid == "D05" and a.get("days"):
        base = f"1인 1일 {won(a['unit_price'])} × 가구원 수 × " + "·".join(f"{k} {v}일" for k, v in a["days"].items())
    elif "unit_price" in a:
        rate = a.get("support_rate", 1)
        base = f"{a.get('unit', '')}당 {won(a['unit_price'])}".strip() + (f" × 지원 {int(rate * 100)}%" if rate < 1 else "")
    elif a and all(isinstance(v, int) for v in a.values()):
        base = ", ".join(f"{k} {won(v)}" for k, v in a.items())
    elif a:
        base = ", ".join(f"{k} {v}" for k, v in a.items() if isinstance(v, str))
    ov = ((ev or {}).get("amount_overrides") or {}).get(pid)
    if ov:
        tag = "" if ov.get("verification", {}).get("status") == "verified" else " (보도 기준)"
        if "amount" in ov and ov["amount"] is None:
            return f"이 재난 당시 기준 금액 미확인 — {ov['basis']}"
        if "extra_by_damage" in ov and base:
            return f"{base} + 이 재난 당시 {ov['basis']}{tag}"
        return f"이 재난 당시 기준: {ov['basis']}{tag}"
    return f"{base} (기준 단가 — 최종 지급액은 시·군 조사로 확정)" if base else None


def build_chunks(programs: dict, events: dict, event_id: str | None = None) -> list[dict]:
    """근거 조각 목록. id는 정확도 측정(tools/rag_eval.py)에 쓰므로 바꾸지 않는다."""
    chunks = []
    ev_now = events.get(event_id) if event_id else None
    for pid, p in programs.items():
        app = p.get("application", {})
        docs = app.get("documents") or []
        basis = " · ".join(f"{b.get('law', '')} {b.get('article', '')}".strip() for b in p.get("basis", []))
        # 줄마다 한 가지(조건 / 신청 / 서류 / 제한 / 근거) — 근거 문장을 줄 단위로 골라 보여 주기 쉽게
        text = "\n".join([f"{p['name']}({p.get('category', '')}): {p.get('criteria', '')}",
                          f"신청 방법: {'따로 신청 안 함 — 피해 조사 후 지급' if app.get('via_report') else '피해 신고서에 체크하면 함께 처리(원스톱)' if app.get('method') == '원스톱' else app.get('method', '')} — 담당 {p.get('agency', '')}"]
                         + ([f"서류: {', '.join(docs)}"] if docs else [])
                         + [f"제한: {x}" for x in p.get("limits", [])]
                         + ([f"근거: {basis}"] if basis else []))
        srcs = [_src(s) for s in p.get("verification", {}).get("sources", [])][:2]
        chunks.append({"id": f"P:{pid}", "kind": "지원 제도", "program_id": pid, "title": p["name"], "text": text,
                       "areas": p.get("areas") or "*",   # 지자체 자체 지원(거제시 자동차세 면제 등)은 그 시·군 주민에게만(12.15.)
                       "amount_text": amount_text(p, ev_now),
                       "sources": srcs or [{"title": basis or p["name"], "url": None}]})
    g = json.loads((KB / "proof_guide.json").read_text(encoding="utf-8"))
    gs = g.get("sources", {})
    srcs = lambda keys: [_src(gs[k]) for k in keys if k in gs][:2]  # noqa: E731
    for s in g.get("steps", []):
        chunks.append({"id": f"G:{s['id']}", "kind": "입증 가이드", "title": s["title"],
                       "text": f"{s['title']}. {s.get('detail', '')} {s.get('basis_note', '')}", "sources": srcs(s.get("basis", []))})
    for i, f in enumerate(g.get("form_fields_always", [])):
        chunks.append({"id": f"F:{i}", "kind": "신고서 칸", "title": f"피해신고서 {f['field']}",
                       "text": f"피해신고서(별지 제1호서식) 칸 {f['field']}: {f['how']}. {f.get('why', '')}", "sources": srcs(f.get("basis", []))})
    allf = [f["field"] for f in g.get("form_fields_always", [])] + [f["field"] for f in g.get("form_fields_by_program", {}).values()]
    secs = {}
    for f in allf:
        sec = f.split(" — ")[0].split(" ", 1)
        secs.setdefault(f.split(" — ")[0] if " — " in f else f.split(".")[0] + ".", []).append(f.split(" — ")[-1])
    chunks.append({"id": "F:layout", "kind": "신고서 칸", "title": "피해신고서 칸 위치(구성)",
                   "text": "자연재난 피해신고서(별지 제1호서식)는 '1. 피해자 정보', '2. 피해 내용', '3. 간접 지원', '4. 확인 사항' 순서. "
                           "간접지원 칸은 3번 '간접 지원'에 있고 도시가스·자동차·공공주택·위기가족 등 7가지를 예·아니오로 고름. 전기·통신 등 공공요금·보험료 감면은 신고서 끝 개인정보 제3자 제공 동의에 서명하면 함께 처리. 칸별: "
                           + " / ".join(f"{k} {', '.join(v)}" for k, v in secs.items()),
                   "sources": srcs(["FORM1", "REG12"])})
    for pid, f in g.get("form_fields_by_program", {}).items():
        nm = programs.get(pid, {}).get("name", pid)
        chunks.append({"id": f"F:{pid}", "kind": "신고서 칸", "title": f"피해신고서 {f['field']}", "program_id": pid,
                       "text": f"피해신고서(별지 제1호서식) 칸 {f['field']}: {f['how']} — {nm}을 받으려면 체크·기재", "sources": srcs(f.get("basis", []))})
    pg = g.get("photo_guide", {})
    chunks.append({"id": "PH:common", "kind": "촬영 안내", "title": "피해 사진 찍는 법",
                   "text": f"피해 사진 촬영 방법. {pg.get('_note', '')} " + " ".join(pg.get("common", [])), "sources": srcs(["REG9", "FORM1"])})
    for k, v in pg.items():
        if isinstance(v, dict) and v.get("shots"):
            chunks.append({"id": f"PH:{k}", "kind": "촬영 안내", "title": f"{k} 피해 사진 찍는 법",
                           "text": f"{k} 피해 촬영. {v.get('definition', '')} " + " ".join(v["shots"]), "sources": srcs(v.get("basis") or ["FORM1"])})
    defs = [(k, v["definition"]) for k, v in pg.items() if isinstance(v, dict) and v.get("definition") and k != "사업장"]
    if defs:
        chunks.append({"id": "G:damage_types", "kind": "입증 가이드", "title": "피해 유형(침수·반파·전파·유실·소파) 뜻과 누가 정하는지",
                       "text": "피해 유형은 주민이 정하지 않고, 피해 신고 뒤 시·군·구 담당 공무원이 현장을 확인(피해사실 확인)해 정해요. "
                               "사진은 참고자료로 쓰여요. 소파(금 간 정도의 파손)는 지진 피해일 때만 재난지원금 대상이에요. 뜻: "
                               + " / ".join(f"{k} — {d}" for k, d in defs),
                       "sources": srcs(["ANNEX1"])})
    for i, d in enumerate(g.get("documents", [])):
        chunks.append({"id": f"D:{i}", "kind": "준비 서류", "title": d["doc"].split(" — ")[0],
                       "areas": d.get("areas") or "*",
                       "text": f"준비 서류({d.get('level', '')}): {d['doc']}", "sources": srcs(d.get("basis", []))})
    for eid, ev in events.items():
        if event_id and eid != event_id:
            continue
        names = {c: a.get("sigungu", c) for c, a in ev.get("areas", {}).items()}
        for dcl in ev.get("declarations", []):
            where = ", ".join(f"{names.get(s['sigungu_code'], s['sigungu_code'])} {'전역' if s['emd'] == '*' else '·'.join(s['emd'])}"
                              for s in dcl.get("scope", []))
            chunks.append({"id": f"E:{eid}:{dcl['id']}", "kind": "선포", "title": f"{ev['name']} {dcl['type']}",
                           "text": f"{ev['name']} — {dcl['date']} {dcl['type']}: {where}. {dcl.get('criteria', '')}",
                           "sources": [_src(s) for s in dcl.get("verification", {}).get("sources", [])][:2]})
        names_p = {pid: p["name"] for pid, p in programs.items()}
        for dl in ev.get("deadlines") or []:
            if not dl.get("date"):
                continue
            ap = dl.get("applies_to", {}).get("sigungu_code", "*")
            where = "전체 지역" if ap == "*" else ", ".join(names.get(c, c) for c in (ap if isinstance(ap, list) else [ap]))
            nm = names_p.get(dl.get("program_id"), dl.get("program_id", ""))
            chunks.append({"id": f"E:{eid}:{dl['id']}", "kind": "기한", "title": f"{nm} 기한 ({where})", "program_id": dl.get("program_id"),
                           "areas": "*" if ap == "*" else (ap if isinstance(ap, list) else [ap]),
                           "text": f"{nm} 기한 {dl['date']} — {dl.get('rule', '')} ({where}, {ev['name']})\n근거: {dl.get('verification', {}).get('basis', '')}",
                           "sources": [_src(x) for x in dl.get("verification", {}).get("sources", []) if x.get("url")][:2]
                           or [_src(x) for x in dl.get("verification", {}).get("sources", [])][:1]})
    return chunks


# ── 키워드 검색(BM25) ──
class Keyword:
    def __init__(self, chunks: list[dict]):
        self.docs = [Counter(_grams(c["title"] + " " + c["title"] + " " + c["text"])) for c in chunks]   # 제목 2배
        self.len = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.len) / max(len(self.len), 1)
        df = Counter(t for d in self.docs for t in d)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + .5) / (f + .5)) for t, f in df.items()}

    def scores(self, q: str) -> list[float]:
        qt = Counter(_grams(expand(q)))
        out = []
        for d, ln in zip(self.docs, self.len):
            s = 0.0
            for t, qf in qt.items():
                f = d.get(t)
                if f:
                    s += self.idf.get(t, 0) * f * 2.2 / (f + 1.2 * (.25 + .75 * ln / self.avg))
            out.append(s)
        return out


# ── 뜻 검색(CLOVA Studio 임베딩 v2, 캐시) ──
class Embedder:
    def __init__(self, client):
        self.client = client
        self.cache: dict[str, list[float]] = {}
        try:
            self.cache = json.loads(CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        self.lock = threading.Lock()

    @staticmethod
    def key(text: str) -> str:
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    def vec(self, text: str) -> list[float]:
        k = self.key(text)
        if k not in self.cache:
            self.cache[k] = self.client.embed(text)
        return self.cache[k]

    def warm(self, texts: list[str]) -> int:
        """색인 조각을 미리 임베딩(첫 호출 때 한 번, 이후 캐시). 실패하면 거기서 멈춤 — 키워드 검색은 계속 동작."""
        done = 0
        for t in texts:
            try:
                with self.lock:
                    self.vec(t)
                done += 1
            except Exception:  # noqa: BLE001
                break
        self.save()
        return done

    def save(self):
        try:
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(json.dumps(self.cache), encoding="utf-8")
        except OSError:
            pass

    def ready(self, texts: list[str]) -> bool:
        return all(self.key(t) in self.cache for t in texts)


def _cos(a: list[float], b: list[float]) -> float:
    na = math.sqrt(sum(x * x for x in a)) or 1
    nb = math.sqrt(sum(x * x for x in b)) or 1
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


class Index:
    def __init__(self, chunks: list[dict], embedder: Embedder | None = None):
        self.chunks = chunks
        self.kw = Keyword(chunks)
        self.emb = embedder
        self.texts = [c["title"] + "\n" + c["text"] for c in chunks]

    def mode(self) -> str:
        return "뜻+키워드" if self.emb and self.emb.ready(self.texts) else "키워드"

    def search(self, q: str, k: int = 4, program_ids: set[str] | None = None, sigungu: str | None = None) -> list[tuple[dict, float]]:
        kw = self.kw.scores(q)
        for pat, w in INTENTS:
            if re.search(pat, q):
                kw = [x * w.get(c["id"], w.get(f"pid:{c.get('program_id')}", w.get(c["kind"], 1))) for x, c in zip(kw, self.chunks)]
        # 질문 속 두 낱말이 붙어서 그대로 나오면(예: '피해 신고') 가산 — 낱글자 조각만 맞는 짧은 조각이 앞서는 것을 줄임
        words = [w for w in re.findall(r"[가-힣A-Za-z]+", q) if w not in STOP]
        pairs = [re.sub(r"(은|는|이|가|을|를|도)$", "", a) + b[:2] for a, b in zip(words, words[1:])]
        if pairs:
            flat = [re.sub(r"\s+", "", c["title"] + c["text"]) for c in self.chunks]
            kw = [x * (1 + .25 * sum(p in f for p in pairs if len(p) >= 3)) for x, f in zip(kw, flat)]
        # 다른 시·군에만 해당하는 조각(기한·지자체 지원·서류)은 뺌. 키워드 점수만 0으로 하면 뜻 검색 점수로 다시 올라와
        # 통영 주민에게 '거제시 세무과에 제출'이라고 답하던 문제(12.15.) → 합친 점수에서도 뺌
        away = [bool(sigungu) and c.get("areas") not in (None, "*") and sigungu not in c["areas"] for c in self.chunks]
        kw = [0.0 if x else s for s, x in zip(kw, away)]
        top = max(kw) or 1
        score = [s / top for s in kw]
        if self.emb and self.emb.ready(self.texts):
            try:
                qv = self.emb.client.embed(q)
                cs = [_cos(qv, self.emb.cache[self.emb.key(t)]) for t in self.texts]
                score = [.5 * a + .5 * max(0.0, (c - .3) / .7) for a, c in zip(score, cs)]
            except Exception:  # noqa: BLE001 — 뜻 검색이 안 되면 키워드만
                pass
        # 이 주민의 결과에 있는 지원은 조금 앞으로(같은 점수면 내 지원부터)
        # 내 결과에 없는 지원(예: 공무원이 아닌데 '공무원 재난부조금')은 뒤로 — 2020 태풍 '반파면 얼마?'에 공무원 지원부터 답하던 문제(12.12.)
        if program_ids:
            score = [s * (1.15 if c.get("program_id") in program_ids else .6 if c.get("kind") == "지원 제도" else 1)
                     for s, c in zip(score, self.chunks)]
        score = [0.0 if x else s for s, x in zip(score, away)]
        order = sorted(range(len(score)), key=lambda i: -score[i])[:k]
        return [(self.chunks[i], round(score[i], 3)) for i in order if score[i] > 0]


# ── 답 만들기 ──
SYSTEM = ("너는 재난 피해 주민의 질문에 답하는 안내원이다. 아래 [근거 번호] 조각에 있는 내용만으로 답한다. "
          "근거에 답이 없으면 '근거 자료에서 찾지 못했어요. 행정복지센터에 물어보세요.'라고만 쓴다. "
          "금액·날짜·기관·조건은 근거에 있는 그대로만 쓰고 새로 만들지 않는다. "
          "지원을 받을 수 있다고 확정하지 않는다. [판정]이 있으면 그 결과를 그대로 전한다. "
          "쉬운 말로 3문장 이내. 각 문장 끝에 근거 번호를 [1]처럼 붙인다. 위로하는 말이나 '괜찮다·문제없다' 같은 안심 표현은 쓰지 않는다. "
          "사진·서류·기한처럼 주민이 할 일은 근거대로 전하고 줄이지 않는다. "
          "금액을 물으면 '기준 금액' 줄의 금액을 쓴다. '지원 100%·30%' 같은 비율은 금액이 아니라 지원 비율이다. "
          "합계를 물으면 '지금 확인된 것' 금액을 먼저 말하고, '조건이 맞으면' 금액은 어떤 조건인지와 함께 덧붙인다. "
          "굵게(**) 같은 꾸밈 기호는 쓰지 않는다.")
# 11.18. 실서버: "사진이 없어도 … 괜찮습니다" — 근거는 '사진은 참고자료'인데 주민이 사진을 안 남겨도 된다고 읽힘 → 안심 표현도 막음
CONFIRM = [r"확정", r"반드시\s*받", r"누구나", r"지급됩니다", r"받으실\s*수\s*있습니다", r"걱정\s*(?:마|하지)",
           r"괜찮(?:습니다|아요)", r"문제\s*(?:없습니다|없어요)", r"상관\s*(?:없습니다|없어요)"]
MIN_SCORE = 0.25   # 이보다 낮으면 관련 근거 없음(재난 지원과 상관없는 질문)


def verdict_line(r: dict) -> str:
    st = r["status"]
    why = "; ".join(x.replace("추가 확인: ", "") for x in r.get("reasons", []) if x.startswith("추가 확인"))[:120]
    dl = f", 기한 {r['deadline']}" if r.get("deadline") else ""
    # 이 주민 조건의 기준 금액(결과 화면과 같은 값, 지난 재난은 당시 기준) — 12.12.
    amt = f", 이 주민 조건의 기준 금액 {won(r['amount'])}({r.get('amount_basis', '')})" if r.get("amount") else ""
    return (f"[판정] 이 주민의 조건으로 판정 엔진 결과: {r['name']} — {st}{dl}{amt}"
            + (f" (확인할 것: {why})" if why and st != "현재 확인 가능" else ""))


def context(hits: list[tuple[dict, float]], verdicts: dict[str, dict]) -> str:
    parts = []
    for n, (c, _) in enumerate(hits, 1):
        v = verdicts.get(c.get("program_id")) if c.get("program_id") else None
        amt = f"\n기준 금액: {c['amount_text']}" if c.get("amount_text") and not (v and v.get("amount")) else ""
        parts.append(f"[{n}] ({c['kind']}) {c['title']}: {c['text'][:700]}{amt}" + (f"\n{verdict_line(v)}" if v else ""))
    return "\n\n".join(parts)


# '다 합치면 얼마예요?' — 판정 엔진 합계를 근거 조각으로(12.12.: 근거를 못 찾던 질문)
SUM_Q = r"합치|합하|합계|총액|총\s*(?:얼마|금액)|전부\s*(?:얼마|다\s*받|합)|모두\s*(?:얼마|합)|다\s*합|다\s*받으면"


def sum_chunk(s: dict) -> dict:
    items = [x for x in s.get("items", []) if x[1]]
    if not items:
        text = "이 주민 조건에서는 금액이 정해진 지원이 없어요 — 감면·유예·융자·안내 지원만 있어요."
    else:
        text = (f"이 주민 조건의 기준 금액 합계(결과 화면 요약과 같은 값): 지금 확인된 것 {won(s['confirmed'])}"
                + (f", '추가 확인 필요' 조건까지 맞으면 {won(s['if_eligible'])}" if s["if_eligible"] > s["confirmed"] else "")
                + ". 금액이 있는 지원: " + ", ".join(f"{n} {won(a)}" for n, a in items)
                + ". 금액은 규정·고시상 기준 단가이고 최종 지급액은 시·군 조사로 확정돼요.")
    return {"id": "SUM", "kind": "내 결과 합계", "title": "이 조건의 기준 금액 합계", "text": text,
            "sources": [{"title": "판정 엔진 결과(내 조건) — 결과 화면 요약과 같은 합계", "url": None}]}


# '서울에서도 쓸 수 있나요?' — 안내 지역을 묻는 질문에 엉뚱한 근거(긴급복지·상속세)가 나오던 문제(12.15.)
AREA_Q = (r"(?:서울|부산|대구|인천|광주|대전|울산|세종|경기도?|강원도?|충청[남북]도|충[남북]|전라[남북]도|전[남북]|경상[남북]도|경[남북]|제주도?)\s*"
          r"(?:에서도?|도|은|는|사람|주민)[^?]{0,12}(?:되나|돼|쓸\s*수|쓰나|이용|가능|안내|나오|받)"
          r"|(?:다른|어느|어떤|무슨)\s*(?:지역|도시|시·군|동네)(?:에서도?|도|은|는|까지)?\s*(?:되나|돼|쓸\s*수|쓰나|이용|안내|서비스|지원하)"
          r"|전국(?:에서|적|도|\s*어디)")


def asks_area(q: str, ev: dict) -> bool:
    """안내 지역 질문인지 — '서울 사는데 통영 집이 잠겼어요'처럼 안내 지역을 함께 말하면 아님."""
    return bool(re.search(AREA_Q, q)) and not any(
        re.sub(r"(?<=..)[시군구]$", "", a.get("sigungu", "")) in q for a in ev.get("areas", {}).values() if a.get("sigungu"))


def area_chunk(ev: dict) -> dict:
    names = "·".join(a.get("sigungu", c) for c, a in ev.get("areas", {}).items())
    return {"id": "AREA", "kind": "안내 지역", "title": "지금 안내하는 지역",
            "text": f"지금 안내하는 재난은 {ev['name']}이고, 안내 지역은 {names}{'이에요' if (ord(names[-1]) - 0xAC00) % 28 else '예요'}. 그 밖의 지역 피해는 아직 안내하지 않아요. "
                    "다른 지역에서 피해를 입었다면 피해가 난 곳의 읍·면·동 행정복지센터나 국민안전24에 문의하세요.",
            "sources": [{"title": f"이 서비스의 안내 범위 — {ev['name']}", "url": None}]}


def why_blocked(ans: str, ctx: str, question: str, n_hits: int) -> str | None:
    allowed = _numbers(ctx) | _numbers(question)
    allowed |= {x.lstrip("0") for x in allowed}
    cites = {int(x) for x in re.findall(r"\[(\d+)\]", ans)}
    nums = _numbers(re.sub(r"\[\d+\]", "", ans))
    bad = [x for x in nums if x not in allowed and x.lstrip("0") not in allowed]
    if bad:
        return f"근거에 없는 숫자 {bad}"
    for p in CONFIRM:
        m = re.search(p, ans)
        if m and not re.search(p, ctx):
            return f"확정 표현 '{m.group(0)}'"
    if "찾지 못했" not in ans:
        if not cites:
            return "출처 번호 없음"
        if any(c < 1 or c > n_hits for c in cites):
            return f"없는 출처 번호 {sorted(cites)}"
    return None


def _best_sentence(text: str, q: str) -> str:
    """질문 낱말이 가장 많이 겹치는 문장(제목만 있는 짧은 문장은 피함)."""
    sents = [x.strip() for x in re.split(r"\n|(?<=[.다요])\s+", text) if len(x.strip()) > 15] or [text]
    qg = set(_grams(expand(q)))
    best = max(sents, key=lambda x: len(qg & set(_grams(x))) + min(len(x), 120) / 240)
    return best[:180] + ("…" if len(best) > 180 else "")


LABEL = {"현재 확인 가능": "확인 가능", "추가 확인 필요": "추가 확인 필요", "조건 변경 시 재확인": "선포 확대 시 해당"}


# AI 답을 못 쓸 때 근거 문장만 덩그러니 나오던 문제(11.18. 실서버 점검) — 무엇인지 한 줄 먼저
FALLBACK = "정확한 답을 만들지 못해 관련 근거를 그대로 보여 드려요. 내 경우는 행정복지센터에 확인해 주세요.\n"


def extractive(hits: list[tuple[dict, float]], verdicts: dict[str, dict], q: str) -> str:
    """AI 답을 쓰지 않을 때 — 근거 문장을 그대로. 내 판정이 붙은 지원을 먼저 보여 줌."""
    top = list(enumerate(hits[:3], 1))
    top.sort(key=lambda x: 0 if verdicts.get(x[1][0].get("program_id")) else 1)
    lines = []
    for n, (c, _) in top[:2]:
        sent = re.sub(r"^(준비 서류\([^)]*\)|피해신고서\(별지 제1호서식\) 칸)\s*:?\s*", "", _best_sentence(c["text"], q))
        line = sent if c["title"][:6] in sent else f"{c['title']} — {sent}"
        v = verdicts.get(c.get("program_id")) if c.get("program_id") else None
        lines.append(f"{line} [{n}]" + (f" (내 조건 판정: {LABEL.get(v['status'], v['status'])})" if v else ""))
    return "\n".join(lines)


def answer(question: str, index: Index, llm=None, verdicts: dict[str, dict] | None = None, k: int = 4,
           sigungu: str | None = None, summary: dict | None = None, event: dict | None = None) -> dict:
    verdicts = verdicts or {}
    if event and asks_area(question, event):   # 정해진 답이라 AI를 부르지 않음
        c = area_chunk(event)
        return {"retrieval": index.mode(), "answer": c["text"] + " [1]", "by": "안내 지역(정해진 답)",
                "sources": [{"n": 1, "kind": c["kind"], "title": c["title"], "snippet": c["text"][:180], "source": c["sources"][0]["title"],
                             "url": None, "verdict": None, "id": c["id"]}]}
    hits = index.search(question, k=k, program_ids=set(verdicts), sigungu=sigungu)
    if summary is not None and re.search(SUM_Q, question):
        hits = [(sum_chunk(summary), 1.0)] + hits[:k - 1]
    src = [{"n": n, "kind": c["kind"], "title": c["title"], "snippet": _best_sentence(c["text"], question),
            "source": (c["sources"] or [{}])[0].get("title"), "url": (c["sources"] or [{}])[0].get("url"),
            "verdict": verdicts.get(c.get("program_id"), {}).get("status") if c.get("program_id") else None, "id": c["id"]}
           for n, (c, _) in enumerate(hits, 1)]
    base = {"retrieval": index.mode(), "sources": src}
    if not hits or hits[0][1] < MIN_SCORE:
        return {**base, "sources": [], "answer": "재난 지원·피해 신고와 관련된 질문에 답할 수 있어요. 예: 세입자도 받나요?", "by": "검색 결과 없음"}
    ctx = context(hits, verdicts)
    if llm is not None:
        try:
            ans = soften(llm.chat(SYSTEM, f"{ctx}\n\n질문: {question}", max_tokens=300, temperature=0.0).strip())
            ans = re.sub(r"[ \t]*\[판정\]", "", ans).strip()   # 근거에 붙인 표시가 답에 그대로 나오던 문제(12.15.)
            reason = why_blocked(ans, ctx, question, len(hits)) if ans else "빈 답"
            if not reason:
                if "찾지 못했" in ans:   # 답을 못 찾았다면서 관련 없는 근거 4개를 붙이던 문제(11.20. 실서버 점검)
                    return {**base, "sources": [], "answer": ans, "by": f"근거 검색({index.mode()}) + CLOVA Studio — 근거 없음"}
                return {**base, "answer": ans, "by": f"근거 검색({index.mode()}) + CLOVA Studio"}
            return {**base, "answer": FALLBACK + extractive(hits, verdicts, question), "by": "근거 문장(AI 답 가드 차단)", "blocked": reason}
        except Exception as e:  # noqa: BLE001
            return {**base, "answer": FALLBACK + extractive(hits, verdicts, question), "by": f"근거 문장({type(e).__name__})"}
    return {**base, "answer": extractive(hits, verdicts, question), "by": f"근거 문장(검색: {index.mode()})"}
