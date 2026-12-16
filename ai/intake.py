"""AI ③ 자연어 피해 입력 — "1층 거실까지 물이 찼고 세 들어 살아요" → 조회 조건.

원칙: 추출한 값마다 원문 속 근거 구절을 함께 돌려주고, 근거가 원문에 없으면 버린다.
     값은 화면에 미리 채워 보여줄 뿐이고, 조회는 사용자가 확인한 뒤 실행한다.
CLOVA Studio 키가 있으면 모델 추출 → 검증 → 규칙 결과로 빈칸 보충. 키가 없으면 규칙만.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

try:
    ADMIN = json.loads((Path(__file__).resolve().parent.parent / "kb" / "admin_dong.json").read_text(encoding="utf-8"))
except OSError:  # 변환표가 없으면 법정동 변환만 건너뜀
    ADMIN = {}

TARGETS = ("주택", "사업장")
DAMAGES = ("침수", "반파", "전파", "유실", "파손")
TENURES = ("own_live", "own_away", "tenant")
NUM = {"한": 1, "혼자": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "네": 4, "넷": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8,
       "아홉": 9, "열": 10}
# '열두 명'을 2로, '열한 식구'를 1로 읽던 문제(10.31. 점검) — 열 단위를 먼저 맞춤
N_ = r"(\d+|열\s*(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉)|열|한|두|세|네|다섯|여섯|일곱|여덟|아홉)"      # '세 식구', '네 명'
N1 = r"(\d+|열\s*(?:하나|둘|셋|넷|다섯|여섯|일곱|여덟|아홉)|열|하나|둘|셋|넷|다섯|여섯|일곱|여덟|아홉)"  # '둘이', '식구는 셋'
# 가족 수가 아닌 사람 수(직원·손님 등) 앞말
# 11.13. 실서버 점검: '아이가 둘이에요'를 가족 수 2로 채움(실제로는 최소 3명) → 자녀 수 표현은 가족 수로 안 씀
# ('저랑 아내, 딸 셋이에요'처럼 조사 없이 나열 끝에 붙은 수는 전체 가족 수로 봄)
NOT_FAMILY = (r"(?:(?:직원|알바|손님|종업원|근로자|동료|학생|아이들?\s*친구)(?:들)?\s*(?:이|가|은|는|도|만)?\s*"
              r"|(?:아이들?|애들?|아기|자녀|아들|딸|손주|손자|손녀)\s*(?:가|이|은|는|도|만)\s*)$")

# 이 서비스(주택·사업장 지원)의 안내 범위 밖 피해 — 화면에서 문의처로 안내
OUT_OF_SCOPE = [("차량", r"(?:자동차|차량|승용차|트럭|SUV)(?:가|를|이|는|도)?\s*(?:완전히\s*)?(?:잠|침수|물에|떠내려|부서|파손)"
                         r"|(?<![가-힣])(?:내\s*|우리\s*)?차(?:가|를|는|도)\s*(?:완전히\s*|다\s*)?(?:잠|침수|물에|떠내려|부서|파손)|침수\s*차"
                         r"|(?<![가-힣])차\s+침수"),   # '차 침수' — '물이 차 잠겼어요'의 '차다'는 제외
                ("농업", r"비닐\s*하우스|하우스\s*(?:농사|작물)|농작물|작물|과수원?|축사|농사|농기계|(?<![가-힣])(?:논|밭|논밭)(?:에|이|과|도)?(?![가-힣])"),
                ("어업", r"양식장|가두리|어선|어구|어장|(?<![가-힣])(?:고깃\s*)?배(?:가|를|도)\s*(?:다\s*)?(?:떠내려|침몰|가라앉|뒤집|부서|파손|잠)")]
SCOPE_NOTE = {"차량": "차량 피해는 재난지원금 대상이 아니에요. 가입한 자동차보험(자기차량손해) 보상을 보험사에 문의하세요.",
              "농업": "농작물·시설하우스 피해는 이 서비스가 아직 안내하지 않아요. 농작물 피해는 읍·면사무소 산업팀, 논·밭(농경지) 유실은 자치행정팀으로 접수처가 달라요 — 둘 다 피해가 있으면 각각 신고하세요(거제시 재난대응과 안내).",
              "어업": "양식장·어선 피해는 이 서비스가 아직 안내하지 않아요. 시·군 해양수산 부서나 수협에 문의하세요."}

# (값, 정규식) — 앞에 있을수록 우선
RULES = {
    "target": [("사업장", r"가게|상가|식당|매장|사업장|공장|점포|카페|영업|장사|(?:횟|술|밥|찻|빵|꽃|옷|떡|고깃|국밥)집|펜션|미용실|사무실"),
               ("주택", r"(?<![횟술밥찻빵꽃옷국떡깃뒤])집(?![중어게])|주택|거실|안방|방이|방에|아파트|빌라|원룸|투룸|오피스텔|자취|반지하|월세방|셋방|주방|부엌|살아|살고")],
    "damage_type": [("유실", r"떠내려|유실|쓸려\s*갔|쓸려\s*나|흔적도\s*없"),
                    ("전파", r"전파|완전히\s*무너|다\s*무너|통째로\s*무너|폭삭|전소|(?:다|전부|몽땅|완전히|모두|홀랑)\s*(?:불\s*)?타|(?:다|전부|몽땅|완전히|모두|홀랑)\s*탔"),   # 산불: 전소 = 전파
                    ("반파", r"반파|반소|반\s*(?:정도\s*|쯤\s*)?탔|절반|반쯤\s*무너|일부(?:가)?\s*무너|벽(?:이|체가)?\s*무너|지붕(?:이)?\s*내려앉"),
                    ("침수", r"물(?:이)?\s*(?:\S+\s*){0,2}?(?:차|찼|찰|들어|들이|넘)|침수|잠겼|잠겨|잠기|잠김|물에\s*잠|물바다|흙탕물|물(?:이)?\s*(?:\S+\s*)?(?:발목|무릎|허리|가슴|목|천장|\d+\s*(?:cm|센티|미터|m))\s*(?:까지|높이|만큼)"),
                    ("파손", r"부서|깨졌|파손|금이\s*갔|균열")],
    "tenure": [("tenant", r"세\s*들어|세입|전세|월세|임차|셋방|(?<![가-힣\d])세\s*(?:살(?:고|아|며|면서)|사는|삽니다)"),   # 세 살고(11.18.)
               ("own_away", r"빈\s*집|비어\s*있|안\s*사는|안\s*살(?:아|고)|세\s*준|세를\s*준|세\s*주(?:고|는)|임대\s*(?:주|하|해)"
                            r"|(?:다른|딴)\s*(?:데|곳)(?:에|에서)?\s*살|따로\s*살|거주\s*(?:하지\s*)?(?:않|안\s*)"),   # 집주인인데 다른 데 살아요(11.18. 점검)
               ("own_live", r"(?<![가-힣])내\s*집|우리\s*집|자가|집주인|소유|(?:남편|아내|부모님|시댁|친정)\s*(?:명의\s*)?집|내\s*명의")],
    "biz": [("sme", r"법인|중소기업|주식회사|\(주\)"), ("small", r"소상공인|자영업|가게|식당|매장|장사")],
    # 하시는 일(11.25. 실사용 60대) — 직업별 지원(공무원 재난부조금 등)과 '농사·가게 피해로 한 번 더 보기' 안내용. 말한 사람에게만 채움
    # '공무원이 조사 왔어요'처럼 남을 말한 경우는 빼고, '공무원이에요·공무원인데'처럼 본인 직업으로 말한 것만
    "job": [("is_civil_servant", r"(?:공무원|경찰관?|소방관|(?:국공립|공립)\s*(?:학교\s*)?교사)\s*(?:이에요|예요|입니다|이고|인데|이라|이야|으로\s*(?:일|근무))"
                                 r"|(?:시청|군청|도청|구청|주민센터|면사무소|행정복지센터)에서\s*(?:일|근무)하"),
            ("is_private_school_or_military", r"사립\s*(?:학교|고등학교|중학교|초등학교|대학)\s*(?:교사|선생님?|교직원|직원|교수)"
                                              r"|(?:직업\s*)?(?:군인|부사관|장교)\s*(?:이에요|예요|입니다|이고|인데|이라|이야)"),
            ("job_farm", r"농사\s*(?:지|짓|를|하|해)|농부|농민|농업인|어민|어부|어업\s*(?:을|하|해)|고기\s*잡"),
            ("job_self", r"자영업|장사\s*(?:를|해|하)|가게\s*(?:를\s*)?(?:해|하|운영)|식당\s*(?:을\s*)?(?:해|하|운영)"),
            ("job_employee", r"회사원|직장인|회사\s*(?:에\s*)?다니|근로자|월급쟁이"),
            ("job_none", r"무직|은퇴|백수|일\s*(?:을\s*)?(?:안|못)\s*해|일\s*(?:을\s*)?그만")],
}
JOBS = tuple(v for v, _ in RULES["job"])


# 시·군 이름을 줄여 말한 경우 — '산청 시천면', '산청이랑 하동', '거제도 집'('영양가'처럼 이·가가 붙은 건 제외)
SGG_TAIL = r"(?:시|군|도|에|에서|은|는|이랑|랑|하고|과|와|이고|이에요|예요|쪽|\s|[,.!?~]|$)"


def _stem(name: str) -> str:
    return re.sub(r"(?<=..)[시군구]$", "", name)


def _has_final(w: str) -> bool:
    c = ord(w[-1]) - 0xAC00 if w else -1
    return 0 <= c <= 11171 and c % 28 != 0


def _wa(w): return "과" if _has_final(w) else "와"
def _ga(w): return "이" if _has_final(w) else "가"
def _eun(w): return "은" if _has_final(w) else "는"


def _num(tok: str) -> int | None:
    if tok.isdigit():
        return int(tok)
    tok = re.sub(r"\s+", "", tok)
    if tok.startswith("열") and len(tok) > 1:
        rest = NUM.get(tok[1:])
        return 10 + rest if rest else None
    return NUM.get(tok)


def denied(text: str, m: re.Match) -> bool:
    """'반파는 아니고', '세입자 아니고', '집주인은 아니에요', '물이 안 들어왔어요' — 그 값을 부정한 표현(10.31. 점검:
    앞에 나온 규칙이 이겨서 부정한 값이 채워지던 문제)."""
    if re.search(r"(?:안|않)\s*(?:들어|차|찼|잠|무너)", m.group(0)):
        return True
    tail = text[m.end():m.end() + 10]
    if re.match(r"[가-힣]{0,2}?\s*(?:은|는|이|가|도)?\s*(?:아니|아냐|않았|않아)", tail):  # '세입'+'자 아니고
        return True
    return bool(re.match(r"\s*(?:은|는|이|가)?\s*(?:안\s*(?:됐|되었|났|했)|없었|없어)", tail))


# 지원 판정과 별개로 함께 보여 줄 안내(거제시 재난대응과 2026.10.28. 회신)
NOTES = [
    (r"담벼락|담장|옹벽|창고|법면|비탈면|축대|석축",
     "담벼락·창고·옹벽·법면·축대 피해는 재난지원금 제외 대상이에요. 주택 본체(방·거실 등 사는 공간) 피해만 산정돼요."),
    (r"(?:옹벽|법면|비탈면|축대|석축|토사|산사태)[^.?!]{0,12}(?:무너|붕괴|쓸려|흘러)",
     "옹벽·비탈면이 무너져 추가 붕괴가 걱정되면 먼저 안전한 곳으로 대피하세요. 사유지 응급조치는 소유자가 해야 해서, 읍·면·동 행정복지센터에 위험 상황을 꼭 알려 주세요."),
    (r"민박|펜션|게스트\s*하우스",
     "농어촌민박으로 신고된 곳은 '주택'으로, 일반 숙박업(펜션·게스트하우스 등 영업 신고)은 '사업장(소상공인)'으로 피해 신고해요. 헷갈려서 신고가 빠지는 경우가 많아요."),
]


def notes_for(text: str) -> list[str]:
    return [n for pat, n in NOTES if re.search(pat, text)]


def negated(text: str, end: int) -> bool:
    """'집은 괜찮아요', '집은 고층이라 괜찮아요' — 대상 바로 뒤에 피해 없음 표현."""
    tail = text[end:end + 14]
    if not re.match(r"\s*(?:은|는)", tail):
        return False
    tail = re.split(r"[,.!?·]|는데|지만|고\s|하고|인데", tail[1:], maxsplit=1)[0]  # 다른 주어('가족은 무사')로 넘어가기 전까지만
    return bool(re.search(r"괜찮|멀쩡|무사|피해\s*(?:는|가)?\s*없|안\s*잠|안\s*들어", tail))


def household(text: str) -> dict | None:
    """가족 수 — '가족은 세 명', '세 식구', '네 식구예요', '둘이 살아요', '식구는 셋', '3인 가구', '혼자 살아요'."""
    pats = [
        rf"(?:가족|식구)\s*(?:이|은|는|가)?\s*(?:모두\s*|다\s*)?{N_}\s*(?:명|식구)",
        rf"(?:가족|식구)\s*(?:이|은|는|가)?\s*(?:모두\s*|다\s*)?{N1}(?:이|명|$|[\s.,!?])",
        rf"{N_}\s*식구",
        rf"(\d+)\s*인\s*(?:가구|가족)",
        rf"{N1}이(?:서)?\s*(?:살|사|지내|있)",
        rf"{N1}이(?:에요|예요|야|입니다|요)",
        rf"{N_}\s*명(?:이서|이\s*(?:살|같이|함께)|이에요|이예요|입니다|이요|이야)",
        rf"{N_}\s*명\s*(?:같이|함께)?\s*(?:살|사는|가족)",
        rf"{N_}\s*명(?=\s*[.!?~]|\s*$)",
        rf"(?:세입자|집주인|자가|전세|월세)\s*{N_}\s*명",   # '세입자 3명 집이 잠겼어요'(11.18.)
    ]
    for pat in pats:
        for m in re.finditer(pat, text):
            n = _num(m.group(1))
            if not n or re.search(NOT_FAMILY, text[max(0, m.start() - 8):m.start()]):
                continue
            return {"value": n, "evidence": m.group(0).strip(" .,!?")}
    m = re.search(r"혼자\s*(?:살|사는|지내|자취)|자취", text)
    if m:
        return {"value": 1, "evidence": m.group(0)}
    return None


# 안내 지역이 아닌 시·도를 말한 경우(12.15. 성과공유회 점검: 서울이라고 말해도 설명 없이 '통영시·거제시' 중에서 고르라고 하던 문제)
SIDO = {"11": "서울", "26": "부산", "27": "대구", "28": "인천", "29": "광주", "30": "대전", "31": "울산", "36": "세종", "50": "제주",
        "41": "경기도", "51": "강원도", "43": "충북|충청북도", "44": "충남|충청남도", "52": "전북|전라북도", "46": "전남|전라남도",
        "47": "경북|경상북도", "48": "경남|경상남도"}


def away_note(text: str, areas: dict | None) -> str | None:
    """사는·피해 본 곳으로 안내 지역 밖의 시·도를 말했으면 안내문. 안내 지역과 같은 시·도(경남 등)는 시·군을 고르게 둠."""
    if not areas:
        return None
    here = {str(c)[:2] for c in areas}
    for code, names in SIDO.items():
        if code in here:
            continue
        m = re.search(rf"(?<![가-힣])({names})(?:특별자치도|특별자치시|특별시|광역시|시|도)?(?:\s*[가-힣0-9]{{1,7}}){{0,2}}?\s*"
                      r"(?:에서?(?![가-힣])|쪽|사는|살|집|가게|사업장)", text)
        if m:
            nm = "·".join(a["sigungu"] for a in areas.values())
            return f"{m.group(1)}{_eun(m.group(1))} 아직 안내 지역이 아니에요. 지금은 {nm} 피해만 안내해요. 다른 지역 피해는 피해가 난 곳의 읍·면·동 행정복지센터에 문의하세요. 둘러보려면 아래에서 시·군을 골라 주세요."
    return None


def out_of_scope(text: str) -> list[str]:
    return [k for k, pat in OUT_OF_SCOPE if re.search(pat, text)]


def legal_emd(text: str, admin: dict | None, sigungu: str | None = None) -> dict | None:
    """법정동만 말한 경우('도남동') → 행정동('봉평동') 변환. admin = kb/admin_dong.json
    단어 경계를 요구('해당동네'의 '당동' 오인 방지)하고, 이미 시·군을 말했으면 그 시·군의 동만 본다."""
    if not admin:
        return None
    for code, a in admin.items():
        if not isinstance(a, dict) or (sigungu and code != sigungu):
            continue
        for legal, adm in sorted(a.get("legal_to_admin", {}).items(), key=lambda x: -len(x[0])):
            if legal != adm and re.search(rf"(?<![가-힣]){legal}(?![가-힣])|(?<![가-힣]){legal}(?=에|은|는|이|의|에서|이에요|입니다|이요)", text):
                return {"sigungu_code": code, "legal": legal, "emd": adm}
    return None


def split_emd(text: str, areas: dict, sigungu: str | None = None) -> dict | None:
    """'옥포동'처럼 행정동이 1·2동으로 나뉜 이름만 말한 경우 — 하나로 정하지 않고 후보를 돌려줌(11.17. 실사용 점검).
    반환: {"sigungu_code", "said": 말한 이름, "choices": [옥포1동, 옥포2동]}"""
    for code, a in areas.items():
        if sigungu and code != sigungu:
            continue
        groups: dict[str, list[str]] = {}
        for e in a["emd"]:
            m = re.fullmatch(r"(.+?)\d+동", e)
            if m:
                groups.setdefault(m.group(1) + "동", []).append(e)
        for said, ch in groups.items():
            if len(ch) > 1 and re.search(rf"(?<![가-힣]){said[:-1]}(?:동)?(?=\s|에|쪽|[,.!?]|$)", text):   # 옥포동·옥포에
                return {"sigungu_code": code, "said": said, "choices": ch}
    return None


def rule_extract(text: str, areas: dict | None = None) -> dict:
    """규칙 추출. 반환: {slot: {"value": v, "evidence": 구절}}"""
    out = {}
    for slot, rules in RULES.items():
        for val, pat in rules:
            m = next((x for x in re.finditer(pat, text)
                      if not (slot == "target" and negated(text, x.end())) and not denied(text, x)), None)
            if m:
                out[slot] = {"value": val, "evidence": m.group(0)}
                break
    # 주택·사업장이 함께 나오면(사업장 규칙이 먼저라 '상가 2층 집에 살아요'가 사업장이 되던 문제, 10.31. 정리)
    # '식당에서 일하는데 집이 침수'처럼 사업장이 일하는 곳일 뿐이면 주택, 그 밖에는 골라 달라고 함
    if out.get("target", {}).get("value") == "사업장":
        def calm(x):  # 그 문장에 피해 표현 없이 '괜찮아요'만 있으면 피해 없는 집 — '집은 세 들어 사는데 괜찮아요.'
            a = max(text.rfind(c, 0, x.start()) for c in ".!?\n") + 1
            b = min([i for i in (text.find(c, x.end()) for c in ".!?\n") if i >= 0] or [len(text)])
            sent = text[a:b]
            return bool(re.search(r"괜찮|멀쩡|무사|피해\s*(?:는|가)?\s*없", sent)) and not any(
                re.search(pat, sent) for _, pat in RULES["damage_type"])
        home = next((x for x in re.finditer(RULES["target"][1][1], text)
                     if not negated(text, x.end()) and not denied(text, x) and not calm(x)
                     and x.group(0) not in ("주방", "부엌")), None)   # '식당 하는데 주방까지 잠겼어요' — 가게 안의 주방(12.15.)
        if home:
            work = re.search(r"(?:" + RULES["target"][0][1] + r")\s*(?:에서\s*일|에\s*다니|에서\s*근무|알바)", text)
            if work:
                out["target"] = {"value": "주택", "evidence": home.group(0)}
            else:
                out["_target_conflict"] = f"'{out['target']['evidence']}'와 '{home.group(0)}'이 함께 나와요"
                out.pop("target")
    hh = household(text)
    if hh:
        out["household_size"] = hh
    hs_neg = re.search(r"고등학생\S{0,2}\s*(?:은|는|이)?\s*(?:없|아니|안\s*다녀)", text)
    m = (re.search(r"고등학생\s*(?:이|은|는)?\s*(?:\S+\s+)?(\d+|한|두|세|하나|둘|셋)\s*명", text)
         or re.search(r"(\d+|한|두|세)\s*명(?:이|은)?\s*고등학생", text)
         or re.search(r"고등학생\s*(?:이|은|는)?\s*(하나|둘|셋)(?:이|$|[\s.,!?])", text))   # '고등학생 둘이에요'
    hs_any = re.search(r"고등학생|고1|고2|고3|고딩", text)
    # '작년에 졸업했어요', '고3이었는데 지금은 대학생' — 지금 고등학생이 아님(10.31. 점검)
    hs_past = hs_any and re.search(r"졸업|이었|였는데|였어|였고|지금은\s*대학", text[hs_any.start():hs_any.end() + 20])
    if hs_neg:
        out["high_schoolers"] = {"value": 0, "evidence": hs_neg.group(0)}
    elif m and _num(m.group(1)):
        out["high_schoolers"] = {"value": _num(m.group(1)), "evidence": m.group(0)}
    elif hs_any and not hs_past:
        out["high_schoolers"] = {"value": 1, "evidence": hs_any.group(0)}
    m = re.search(r"(\d+(?:\.\d+)?)\s*(㎡|제곱미터|m2|평)", text)
    if m:
        v = float(m.group(1)) * (3.3058 if m.group(2) == "평" else 1)
        out["floor_area_m2"] = {"value": round(v), "evidence": m.group(0)}
    if areas:
        # 장소가 둘 이상이면 고르지 않고 비워 둠 — '광도면 아니고 무전동', '거제시 광도면', '거제 출신인데 통영 살아요'
        # (10.31. 점검: 먼저 찾은 곳이 조용히 채워지던 문제)
        # '산청 시천면', '울주 언양읍'처럼 '군'을 빼고 말해도 찾음(11.13. 이전엔 '시'만 뺄 수 있었음)
        named = {code for code, a in areas.items()
                 if a["sigungu"] in text or re.search(_stem(a["sigungu"]) + SGG_TAIL, text)}
        emd_hits = []
        for code, a in areas.items():
            for emd in sorted(a["emd"], key=len, reverse=True):
                for x in re.finditer(re.escape(emd), text):
                    if emd == "서면" and re.match(r"\s*(?:으로|로)?\s*(?:신청|제출|접수|작성|동의|확인)|으로", text[x.end():]):
                        continue   # '서면으로 신청'(문서) — 울릉군 서면 아님
                    # 겹치면 긴 이름 우선, 단 같은 이름의 면이 다른 군에도 있으면(울릉·울진 '북면') 둘 다 후보로
                    if not denied(text, x) and not any(h[2].start() <= x.start() < h[2].end() and (h[0] == code or h[1] != emd)
                                                       for h in emd_hits):
                        emd_hits.append((code, emd, x))
        if not emd_hits:   # '장승포 자가', '고현 사는데' — 동·읍·면을 빼고 말한 경우(11.18. 점검). 1·2동으로 나뉜 곳은 split_emd가 후보로
            for code, a in areas.items():
                for emd in a["emd"]:
                    st = re.sub(r"[동읍면]$", "", emd)
                    if st == emd or len(st) < 2 or re.search(r"\d$", st) or any(st in a2["sigungu"] for a2 in areas.values()):
                        continue   # '거제에 사는데'의 거제 = 거제시(거제면 아님)
                    # 두 글자('고현', '남부')는 '남부 지방'처럼 다른 뜻이 많아 '사는·집' 같은 말이 뒤따를 때만
                    tail = r"(?=\s|에|쪽|[,.!?]|$)" if len(st) >= 3 else r"(?=\s*(?:에|쪽)?\s*(?:살|사는|있는|집|가게|사업장))"
                    for x in re.finditer(r"(?<![가-힣])" + re.escape(st) + tail, text):
                        if not denied(text, x) and (not named or code in named):
                            emd_hits.append((code, emd, x))
        if not emd_hits:   # '광 도 면'·'장 평 동'처럼 음성 인식이 글자 사이를 띄운 경우 — 띄어쓰기를 빼고 전체 이름(동·읍·면 포함, 3자 이상)만(11.18.)
            flat = re.sub(r"\s+", "", text)
            for code, a in areas.items():
                for emd in a["emd"]:
                    if len(emd) >= 3 and emd in flat and emd not in text:
                        sp = r"\s*".join(map(re.escape, emd))
                        x = re.search(sp, text)
                        if x and not denied(text, x) and (not named or code in named):
                            emd_hits.append((code, emd, x))
        if named and len({c for c, _, _ in emd_hits}) > 1:   # '울진 북면' — 같은 이름 면이 다른 군에도 있으면 말한 시·군 것만
            emd_hits = [h for h in emd_hits if h[0] in named] or emd_hits
        if len({(c, e) for c, e, _ in emd_hits}) == 1:
            code, emd, _ = emd_hits[0]
            if named and code not in named:
                nm = "·".join(areas[c]["sigungu"] for c in named)
                out["_conflict"] = f"{nm}{_wa(nm)} {emd}({areas[code]['sigungu']}){_ga(areas[code]['sigungu'])} 맞지 않아요"
            else:
                out["sigungu_code"] = {"value": code, "evidence": areas[code]["sigungu"] if areas[code]["sigungu"] in text else emd}
                out["emd"] = {"value": emd, "evidence": emd}
        elif len({e for _, e, _ in emd_hits}) == 1:   # 같은 이름 면이 여러 군에(북면) — 시·군을 말하지 않음
            e = emd_hits[0][1]
            out["_conflict"] = f"{e}{_eun(e)} " + "·".join(dict.fromkeys(areas[c]["sigungu"] for c, _, _ in emd_hits)) + "에 모두 있어요"
        elif len(emd_hits) > 1:
            out["_conflict"] = "읍·면·동이 두 곳 이상 나와요: " + "·".join(dict.fromkeys(e for _, e, _ in emd_hits))
        elif len(named) == 1:
            code = next(iter(named))
            a = areas[code]
            out["sigungu_code"] = {"value": code, "evidence": a["sigungu"] if a["sigungu"] in text else _stem(a["sigungu"])}
        elif len(named) > 1:   # (이전엔 어느 재난이든 '거제시와 통영시'로 표시)
            out["_conflict"] = "시·군이 두 곳 이상 나와요: " + "·".join(areas[c]["sigungu"] for c in sorted(named, key=lambda c: text.find(_stem(areas[c]["sigungu"]))))
    m = re.search(r"농어촌\s*민박", text)
    if m:  # 농어촌민박은 일반주택으로 분류(거제시 재난대응과 회신)
        out["target"] = {"value": "주택", "evidence": m.group(0)}
    if out.get("target", {}).get("value") != "사업장":
        out.pop("biz", None)
    return out


SYSTEM = ("너는 재난 피해 주민의 말을 신청 조건으로 정리하는 도구다. 주민 말에 분명히 있는 것만 뽑는다. "
          "JSON 한 개로만 답한다. 키별로 {\"value\": 값, \"evidence\": 주민 말에서 그대로 복사한 짧은 구절}을 쓰고, 알 수 없으면 키를 넣지 않는다. "
          f"target: {list(TARGETS)} / damage_type: {list(DAMAGES)} (물이 찼으면 침수, 구조물 일부 파손은 반파, 완전 붕괴는 전파, 떠내려감은 유실) / "
          "tenure: own_live(집주인이 거주), own_away(집주인이 미거주), tenant(세입자) / household_size: 정수 / high_schoolers: 정수 / "
          "floor_area_m2: 정수(평은 3.3배) / biz: small(소상공인) 또는 sme(법인 중소기업)")


def _valid(slot: str, v) -> bool:
    if slot == "target":
        return v in TARGETS
    if slot == "damage_type":
        return v in DAMAGES
    if slot == "tenure":
        return v in TENURES
    if slot == "biz":
        return v in ("small", "sme")
    if slot == "job":
        return v in JOBS
    if slot in ("household_size", "high_schoolers", "floor_area_m2"):
        return isinstance(v, int) and 0 <= v < 10000
    return False


def _supports(slot: str, v, ev: str) -> bool:
    """근거 구절이 그 값을 실제로 뒷받침하는지 — 구절이 원문에 '있기만' 하면 통과하던 문제(10.31. 점검:
    '가족' → 6명, '집' → 전파·9999㎡가 채택됨)."""
    if slot in ("target", "damage_type", "tenure", "biz", "job"):
        return any(val == v and any(not denied(ev, x) for x in re.finditer(pat, ev)) for val, pat in RULES[slot])
    if slot in ("household_size", "high_schoolers"):
        if v == 1 and re.search(r"혼자|자취", ev):
            return True
        if v == 0 and re.search(r"없|아니|안\s*다녀", ev):
            return True
        return any(_num(t) == v for t in re.findall(N_, ev) + re.findall(N1, ev))
    if slot == "floor_area_m2":
        m = re.search(r"(\d+(?:\.\d+)?)\s*(㎡|제곱미터|m2|평)", ev)
        return bool(m) and v == round(float(m.group(1)) * (3.3058 if m.group(2) == "평" else 1))
    return False


def llm_extract(text: str, llm) -> tuple[dict, list[str]]:
    raw = llm.chat(SYSTEM, text, max_tokens=300, temperature=0.0)
    try:
        d = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    except ValueError:
        return {}, ["AI 응답이 JSON이 아니어서 버림"]
    ok, dropped = {}, []
    flat = re.sub(r"\s+", "", text)
    for slot, item in d.items():
        if not isinstance(item, dict):
            continue
        v, ev = item.get("value"), str(item.get("evidence") or "")
        if not _valid(slot, v):
            dropped.append(f"{slot}: 허용되지 않은 값")
        elif not ev or re.sub(r"\s+", "", ev) not in flat:
            dropped.append(f"{slot}: 근거 구절이 원문에 없음")
        elif not _supports(slot, v, ev):
            dropped.append(f"{slot}: 근거 구절 '{ev}'이(가) 값({v})을 뒷받침하지 않음")
        else:
            ok[slot] = {"value": v, "evidence": ev}
    return ok, dropped


LABEL = {"target": "피해 대상", "damage_type": "피해 유형", "tenure": "주거 형태", "household_size": "가족 수",
         "high_schoolers": "고등학생 수", "floor_area_m2": "연면적", "biz": "사업자 구분", "sigungu_code": "시·군", "emd": "읍·면·동",
         "job": "하시는 일"}


SHOW = {"own_live": "소유자(실거주)", "own_away": "소유자(미거주)", "tenant": "세입자", "small": "소상공인",
        "sme": "중소기업(법인)", "48310": "거제시", "48220": "통영시",
        "job_employee": "회사원·직장인", "job_farm": "농사·어업", "job_self": "자영업", "is_civil_servant": "공무원",
        "is_private_school_or_military": "사립학교 교직원·군인", "job_none": "일하지 않음"}


def parse(text: str, areas: dict | None = None, llm=None) -> dict:
    # 자모가 분리된 글(NFD — 맥·일부 키보드·복사한 글)도 같은 글자로 읽게 합침(11.18. 점검: 아무 칸도 못 채우던 문제)
    text = unicodedata.normalize("NFC", text or "").strip()[:500]
    rule = rule_extract(text, areas)
    conflict = rule.pop("_conflict", None)
    t_conflict = rule.pop("_target_conflict", None)
    slots, dropped, method = dict(rule), [], "rule"
    if llm is not None and getattr(llm, "available", lambda: True)():
        try:
            got, dropped = llm_extract(text, llm)
            slots.update({k: v for k, v in got.items() if k not in ("sigungu_code", "emd")})
            method = "CLOVA Studio + 근거 검증"
        except Exception as e:  # 네트워크·키 오류 → 규칙 결과 유지
            dropped, method = [f"AI 호출 실패({type(e).__name__}) — 규칙 결과 사용"], "rule"
    # 주거 형태: 규칙이 '다른 데 살아요·세 들어'로 미거주·세입자를 찾았으면 규칙 값
    # (11.18. 실서버 점검: AI가 '집주인'만 보고 실거주로 채워 침수 지원 대상으로 잘못 안내)
    rt = rule.get("tenure", {}).get("value")
    if rt in ("own_away", "tenant") and slots.get("tenure", {}).get("value") != rt:
        if slots.get("tenure"):
            dropped.append(f"주거 형태: '{rule['tenure']['evidence']}'에 맞춰 {SHOW[rt]}(으)로 고침")
        slots["tenure"] = rule["tenure"]
    # 가족 수는 한글 수사 규칙이 더 정확 — 규칙이 찾았으면 규칙 값 유지
    if "household_size" in rule:
        slots["household_size"] = rule["household_size"]
    else:   # AI가 '아이가 둘이에요'의 '둘이에요'를 가족 수로 낸 경우 버림(근거 앞이 자녀·직원 등)
        h = slots.get("household_size")
        i = text.find(h["evidence"]) if h else -1
        if h and i >= 0 and re.search(NOT_FAMILY, text[max(0, i - 8):i]):
            dropped.append(f"가족 수: '{text[max(0, i - 4):i]}{h['evidence']}'은(는) 가족 전체 수가 아니라서 버림")
            slots.pop("household_size")
    # '집은 괜찮아요'처럼 피해 없다고 한 대상을 AI가 근거로 쓴 경우 버림
    t = slots.get("target")
    if t and t is not rule.get("target"):
        i = text.find(t["evidence"])
        if i >= 0 and negated(text, i + len(t["evidence"])):
            dropped.append(f"피해 대상: '{t['evidence']}'은(는) 피해가 없다고 하신 대상이라 버림")
            slots.pop("target")
    # 안내 범위 밖 피해(차량·농업·어업) — 주택·사업장 피해를 직접 말하지 않았으면 대상을 채우지 않음
    scope = out_of_scope(text)
    if scope and "target" in slots and "target" not in rule:
        dropped.append(f"피해 대상: '{slots['target']['evidence']}'은(는) 주택·사업장 피해로 보기 어려워 버림")
        slots.pop("target")
    # 법정동만 말한 경우 행정동으로 변환
    conv = None
    if conflict:
        dropped.append(f"장소: {conflict} — 피해 장소를 직접 골라 주세요")
    if t_conflict and "target" not in rule:
        dropped.append(f"피해 대상: {t_conflict} — 피해를 입은 곳이 주택인지 사업장인지 골라 주세요(둘 다면 각각 신고)")
    if "emd" not in slots and not conflict:
        conv = legal_emd(text, ADMIN if areas is not None else None, slots.get("sigungu_code", {}).get("value"))
        if conv and (not areas or conv["sigungu_code"] in areas):
            slots["sigungu_code"] = {"value": conv["sigungu_code"], "evidence": conv["legal"]}
            slots["emd"] = {"value": conv["emd"], "evidence": conv["legal"]}
        else:
            conv = None
    choices = None
    if "emd" not in slots and not conflict and areas:
        choices = split_emd(text, areas, slots.get("sigungu_code", {}).get("value"))
        if choices and "sigungu_code" not in slots:
            slots["sigungu_code"] = {"value": choices["sigungu_code"], "evidence": choices["said"]}
    if "target" not in slots and "tenure" in slots and not t_conflict:   # '옥포1동 자가 반파' — 주거 형태를 말했으면 주택(11.18. 점검)
        slots["target"] = {"value": "주택", "evidence": slots["tenure"]["evidence"]}
    if slots.get("target", {}).get("value") != "주택":
        slots.pop("tenure", None)  # 사업장·범위 밖 피해에서는 거주지 주거 형태를 쓰지 않음
        slots.pop("household_size", None) if scope and not slots.get("target") else None
    need = ["target", "damage_type"] + (["tenure", "household_size"] if slots.get("target", {}).get("value", "주택") == "주택" else ["biz"])
    if "sigungu_code" not in slots:
        need.insert(0, "sigungu_code")
    missing = [LABEL[k] for k in need if k not in slots]
    if scope and "target" not in slots:
        missing = []  # 범위 밖 피해만 말한 경우 — 주거 형태·가족 수를 묻지 않음(화면에서 범위 밖 안내)
    # 시·군은 코드 대신 이름 — 거제·통영 밖(산청군 48860 등)이 코드로 보이던 문제(11.25. 외부 F)
    show = lambda k, v: (areas or {}).get(v, {}).get("sigungu") or SHOW.get(v, v) if k == "sigungu_code" else SHOW.get(v, v)
    summary = [f"{LABEL[k]}: {show(k, v['value'])} ← \"{v['evidence']}\"" for k, v in slots.items()]
    if conv:
        summary = [x.replace(f"읍·면·동: {conv['emd']}", f"읍·면·동: {conv['emd']} (법정동 {conv['legal']} → 행정동)") for x in summary]
    away = away_note(text, areas) if "sigungu_code" not in slots and not conflict else None
    return {"slots": slots, "missing": missing, "dropped": dropped, "method": method, "summary": summary,
            "scope": scope, "scope_notes": ([away] if away else []) + [SCOPE_NOTE[k] for k in scope], "notes": notes_for(text),
            "legal_emd": {"legal": conv["legal"], "admin": conv["emd"]} if conv else None,
            "emd_choices": choices}
