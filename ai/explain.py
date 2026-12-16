"""AI ② 근거 설명 — "왜 이 지원이 안내됐는지"를 쉬운 말로.

판정은 하지 않는다(규칙 엔진 결과를 설명만). CLOVA Studio에 지식베이스 사실만 넘기고,
답에 사실에 없는 숫자·날짜가 나오면 버리고 템플릿 설명으로 대체한다(금액·기한 오안내 0건 원칙).
"""
from __future__ import annotations

import re

SYSTEM = ("너는 재난 피해 주민에게 지원 제도를 설명하는 안내원이다. 아래 '사실'에 있는 내용만 쓴다. "
          "사실에 없는 금액·날짜·조건·기관·대상(나이, 소득 등)을 만들지 않는다. 지원 여부를 확정하지 말고 '해당할 수 있다'고 말한다. "
          "이 지원이 무엇이고 왜 안내됐는지만 쉬운 말로 2문장 이내로 쓴다. 신청 방법과 기한은 쓰지 않고 '신청'이라는 단어도 쓰지 않는다(시스템이 덧붙인다). "
          "위로나 안심시키는 말은 쓰지 않는다.")

# 사실과 어긋나기 쉬운 표현 — 나오면 답을 버린다
BANNED = [r"걱정\s*(?:마|하지)", r"쉽게\s*받", r"누구나", r"반드시\s*받", r"지급됩니다", r"확정",
          r"나이", r"연세", r"소득"]
# 확정처럼 들리는 끝맺음 → '해당할 수 있다'로 낮춤 (뜻은 그대로, 단정만 제거)
SOFTEN = [(r"받을\s*수\s*있습니다", "받을 수 있는 대상에 해당할 수 있어요"), (r"대상이\s*됩니다", "대상에 해당할 수 있어요"),
          (r"받을\s*수\s*있어요", "받을 수 있는 대상에 해당할 수 있어요"),
          (r"대상입니다", "대상에 해당할 수 있어요")]   # '반지하도 침수 지원 대상입니다'(11.18. 실서버)


def soften(answer: str) -> str:
    # 마크다운 굵게(**350만 원**)가 화면에 별표째 보이던 문제(12.12. 운영 서버) — 글자만 남김
    answer = re.sub(r"\*\*(.+?)\*\*", r"\1", answer).replace("**", "")
    for pat, rep in SOFTEN:
        answer = re.sub(pat, rep, answer)
    return answer


NO_APPLY = r"신청하지\s*않아도|신청\s*없이|따로\s*신청(?:하지|할\s*필요)\s*(?:않|없)|자동으로"
NEED_APPLY = r"따로\s*신청해|직접\s*신청해|신청해야"


def facts(result: dict, program: dict) -> str:
    lines = [f"지원 이름: {program['name']}", f"담당 기관: {program['agency']}", f"내용: {program['criteria']}",
             f"현재 상태: {result['status']}"]
    lines += [f"판정 이유: {r}" for r in result.get("reasons", [])]
    if result.get("deadline"):
        lines.append(f"기한: {result['deadline']}")
    srcs = [s.get("title") for s in program["verification"].get("sources", []) if s.get("title")]
    if srcs:
        lines.append(f"근거 자료: {srcs[0]}")
    return "\n".join(lines)


_DIGIT = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9}
_SMALL = {"십": 10, "백": 100, "천": 1000}
_BIG = {"만": 10 ** 4, "억": 10 ** 8}
# 고유어 날수 — '열흘 안에'처럼 숫자 없이 기한을 말하면 숫자 검사를 빠져나가던 문제(10.31. 점검)
_NATIVE_DAYS = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5, "엿새": 6, "이레": 7, "여드레": 8,
                "아흐레": 9, "열흘": 10, "보름": 15}
# 숫자·한자어 수사가 섞인 금액·수량: '삼백만 원', '350만 원', '3백만 원', '1억 원'
_KNUM = re.compile(r"[\d,일이삼사오육칠팔구십백천만억]+(?=\s*(?:원|명|세대|개월|년|일|퍼센트|%))")


def _kor_to_int(tok: str) -> int | None:
    """'삼백오십만' → 3500000, '350만' → 3500000, '3백만' → 3000000. 해석 못 하면 None."""
    total, section, num = 0, 0, None
    i = 0
    while i < len(tok):
        ch = tok[i]
        if ch.isdigit():
            j = i
            while j < len(tok) and (tok[j].isdigit() or tok[j] == ","):
                j += 1
            num = int(tok[i:j].replace(",", ""))
            i = j
            continue
        if ch in _DIGIT:
            num = _DIGIT[ch]
        elif ch in _SMALL:
            section += (num if num is not None else 1) * _SMALL[ch]
            num = None
        elif ch in _BIG:
            section += num or 0
            total += (section or 1) * _BIG[ch]
            section, num = 0, None
        else:
            return None
        i += 1
    return total + section + (num or 0)


def _numbers(s: str) -> set[str]:
    out = {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", s)}
    # 한글 수사가 들어간 금액·수량은 정수로 바꿔 함께 검사 — 숫자만 보던 검사를 '삼백만 원'이 통과하던 문제
    for m in _KNUM.finditer(s):
        tok = m.group(0)
        if tok.isdigit() or re.fullmatch(r"[\d,]+", tok):
            continue
        if not re.search(r"[\d십백천만억]", tok) and len(tok) < 2:
            continue  # '이 원'처럼 한 글자 수사는 문맥이 모호 — 건너뜀
        v = _kor_to_int(tok)
        if v is not None:
            out.add(str(v))
            out -= {d.replace(",", "") for d in re.findall(r"\d[\d,]*", tok)}  # '350만'의 350은 3500000으로 대체
    for w, v in _NATIVE_DAYS.items():
        if w in s:
            out.add(str(v))
    return out


def why_blocked(answer: str, fact_text: str) -> str | None:
    """차단 사유. None이면 통과: ① 숫자가 모두 사실 안에 ② 금지 표현 없음 ③ 신청 언급 없음(신청 방법은 규칙 문장으로만)."""
    allowed = _numbers(fact_text) | {n.lstrip("0") for n in _numbers(fact_text)}
    bad = [n for n in _numbers(answer) if n not in allowed and n.lstrip("0") not in allowed]
    if bad:
        return f"사실에 없는 숫자 {bad}"
    for b in BANNED:
        m = re.search(b, answer)
        if m and not re.search(b, fact_text):
            return f"금지 표현 '{m.group(0)}'"
    if re.search(r"신청", answer):
        return "신청 방법 언급 — 신청 방법은 규칙 문장으로만 안내"
    return None


def guard(answer: str, fact_text: str) -> bool:
    return why_blocked(answer, fact_text) is None


def template(result: dict, program: dict) -> str:
    """규칙 결과를 쉬운 문장으로 (키가 없거나 AI 답이 가드에 걸렸을 때)."""
    rs = result.get("reasons", [])
    m = next((re.match(r"피해 대상 '(.+)', 피해 유형 '(.+)' 일치", r) for r in rs if r.startswith("피해 대상")), None)
    w = next((re.match(r"대상 '(.+)' 일치", r) for r in rs if r.startswith("대상 '")), None)   # 고용위기 등(11.11.)
    s = f"{program['name']}: " + (f"{m[1]} {m[2]} 피해에 해당해서 안내됐어요." if m
                                  else f"{w[1]}에 해당해서 안내됐어요." if w else "입력한 조건에 해당해서 안내됐어요.")
    zin = next((re.match(r"(.+)\(.+\) 포함$", r) for r in rs if re.match(r".+\(.+\) 포함$", r)), None)
    zout = next((re.match(r"(.+) (선포|지정) 시 적용", r) for r in rs if re.match(r".+ (선포|지정) 시 적용", r)), None)
    if zin:
        s += f" 사는 곳(일하는 곳)이 {zin[1]}에 포함돼요." if "선제대응" in zin[1] else f" 사는 곳이 {zin[1]}에 포함돼요."
    elif zout:
        s += f" 이 지역이 {zout[1]}으로 {'다시 지정' if zout[2] == '지정' else '선포'}되면 받을 수 있어요."
    need = [r.replace("추가 확인: ", "") for r in rs if r.startswith("추가 확인")]
    if need:
        s += f" 다만 확인할 조건이 있어요: {', '.join(need)}."
    s += _how(program)
    if result.get("deadline"):
        s += f" 기한은 {result['deadline']}이에요."
    return s


def _how(program: dict) -> str:
    """신청 방법 한 문장 — 침수 지원금·세입자 보조·소상공인 지원금처럼 피해 신고 뒤 조사로 지급되는 지원(via_report)에
    '시·군·구에 따로 신청해요'라고 붙던 문제(12.12. 점검: 결과 카드의 '따로 신청 안 해요'와 반대)."""
    a = program["application"]
    if a.get("via_report"):
        return " 피해 신고서를 내면 시·군·구가 조사해 지급해요(따로 신청 안 해요)."
    if a.get("method") == "원스톱":
        return " 피해 신고하면 별도 신청 없이 처리돼요."
    return f" {program['agency']}에 따로 신청해요."


def _tail(result: dict, program: dict) -> str:
    """신청 방법·기한은 AI가 아니라 규칙으로 덧붙인다."""
    s = _how(program)
    if result.get("deadline"):
        s += f" 기한은 {result['deadline']}이에요."
    return s


def explain(result: dict, program: dict, llm=None) -> dict:
    f = facts(result, program)
    if llm is not None and getattr(llm, "available", lambda: True)():
        try:
            ans = soften(llm.chat(SYSTEM, f, temperature=0.0).strip())
            if ans and guard(ans, f):
                return {"text": ans + _tail(result, program), "by": "CLOVA Studio", "facts": f}
            return {"text": template(result, program), "by": "template(가드 차단)", "facts": f, "rejected": ans,
                    "reason": why_blocked(ans, f) if ans else "빈 답"}
        except Exception as e:  # 네트워크·키 오류 시 템플릿
            return {"text": template(result, program), "by": f"template({type(e).__name__})", "facts": f}
    return {"text": template(result, program), "by": "template", "facts": f}
