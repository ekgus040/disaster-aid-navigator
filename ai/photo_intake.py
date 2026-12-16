"""AI ⑤-2 사진으로 입력(11.18.) — 피해 사진 여러 장(최대 5장) → 입력 칸 후보 + 망가진 물건 목록.

2차 교류회: "사람이 작성해야 하는 부분이 너무 많다" → 사진 몇 장으로 피해 대상·피해 유형·침수 높이·망가진 물건을 채운다.
- 사진마다 HCX-005(이미지 입력)가 '보이는 것'만 JSON으로 → 여러 장을 합침(물건은 합집합, 침수 높이는 가장 높은 것)
- 판정·금액은 말하지 않음(반파·전파·지원금·보상 표현이 나오면 그 사진 결과를 버림). 반파·전파는 공무원 조사로 정해짐
- 칸은 '후보'로만 채우고 주민이 확인해야 조회. 물건은 공공 재난지원금이 물건별 보상이 아니므로,
  관련 지원(가전제품 수리 지원 등)과 피해 기록지·보험 청구용 목록으로만 연결
- 사진은 저장하지 않음(원본 지문·촬영 시각만 돌려줌 — 피해 기록지용)
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re

from PIL import Image

from ai.photo import read_meta

PLACES = {"주택", "상가·사업장", "차량", "농경지·시설", "기타"}
WATER = ["없음", "발목", "무릎", "허리", "가슴 이상"]          # 낮은 → 높은
ROOMS = {"거실", "방", "주방", "화장실", "현관", "지하", "매장", "창고", "마당", "기타"}
HOME_ROOMS, SHOP_ROOMS = {"거실", "방", "주방", "화장실", "현관"}, {"매장"}
STRUCT = {"벽 균열", "벽 무너짐", "지붕 파손", "천장 파손", "바닥 파손", "창문 파손", "담장 파손", "토사 유입"}
# 물건 → 관련 지원(판정이 아니라 '확인해 볼 지원' 연결)
ITEM_LINKS = [
    (r"냉장고|세탁기|건조기|텔레비전|TV|티비|에어컨|전자레인지|밥솥|정수기|컴퓨터|노트북|청소기|선풍기|보일러|가스레인지|인덕션|식기세척기", "G15"),
    (r"자동차|승용차|차량|오토바이|트럭", "G16"),
    (r"경운기|트랙터|이앙기|콤바인|농기계|관리기", "G12"),
]
VISION = ("너는 재난 피해 사진을 보고 입력을 돕는 도우미다. 피해 정도·등급·금액·지원 여부는 절대 판단하지 않는다. "
          "사진에 보이는 것만 JSON 한 개로 답한다: "
          '{"place": "주택|상가·사업장|차량|농경지·시설|기타", '
          '"rooms": [보이는 공간, 거실|방|주방|화장실|현관|지하|매장|창고|마당|기타 중], '
          '"flooded": true|false (바닥에 고인 물, 흙탕물, 벽·가구의 물 자국, 젖거나 진흙이 묻어 뒤틀린 가구·장판·벽지 중 하나라도 보이면 true), '
          '"water_mark": "없음|발목|무릎|허리|가슴 이상" (고인 물 높이나 벽의 물 자국 높이, 사람 기준. 높이를 모르겠으면 없음), '
          '"structure": [보이는 구조 피해, 벽 균열|벽 무너짐|지붕 파손|천장 파손|바닥 파손|창문 파손|담장 파손|토사 유입 중], '
          '"items": [물에 젖거나 망가진 물건 최대 8개, 짧은 일반 명사 예: 냉장고, 장판, 소파], '
          '"evidence": "판단 근거 한 문장"}')
# 판정·금액 표현 — '소파'는 가구 이름과 같아서 '소파 피해·판정'처럼 쓸 때만 막음
BANNED = re.compile(r"(?:\d[\d,]*[십백천만억]*|[일이삼사오육칠팔구십백천만억]{2,})\s*원|등급|전파|반파|완파|소파\s*(?:피해|판정|등급)|유실|지원금|받을\s*수|보상|지급")


def _shrink(data: bytes) -> tuple[str, dict, str]:
    img = Image.open(io.BytesIO(data))
    meta = read_meta(img)
    im = img.convert("RGB")
    im.thumbnail((1280, 1280))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return base64.b64encode(buf.getvalue()).decode(), meta, hashlib.sha256(data).hexdigest()


def _clean(v: dict) -> dict:
    items, dropped = [], 0
    for x in v.get("items") or []:
        x = str(x).strip()[:12]
        if BANNED.search(x):
            dropped += 1          # 판정·금액이 섞인 물건 이름은 뺌(사진 전체는 버리지 않음)
        elif x and x not in items:
            items.append(x)
    fl = v.get("flooded")
    return {"place": v.get("place") if v.get("place") in PLACES else "기타",
            "flooded": fl is True or str(fl).strip().lower() in ("true", "예", "yes"),
            "rooms": [r for r in (v.get("rooms") or []) if r in ROOMS][:4],
            "water_mark": v.get("water_mark") if v.get("water_mark") in WATER else "없음",
            "structure": [x for x in (v.get("structure") or []) if x in STRUCT][:4],
            "items": items[:8], "dropped": dropped}   # 근거 문장(evidence)은 화면에 쓰지 않으므로 버림


def read_one(data: bytes, llm) -> dict:
    b64, meta, sha = _shrink(data)
    out = {"sha256": sha, "taken_at": meta.get("taken") and str(meta.get("taken")), "seen": None, "error": None}
    if llm is None:
        return out
    try:
        raw = llm.chat(VISION, "반드시 JSON 한 개로만 답한다. 집 안(거실·방·주방·화장실)이면 place는 주택, 가게·사무실이면 상가·사업장이다. 피해가 안 보이면 flooded는 false, 나머지는 빈 값으로.",
                       max_tokens=400, temperature=0.0, image_b64=b64)
        if "{" not in raw:
            raise ValueError("JSON 아님")
        v = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
        out["seen"] = _clean(v)   # 장소·물 높이·구조는 정해진 값만 받고, 물건은 판정·금액 표현이 섞인 것만 뺌
        if out["seen"]["dropped"]:
            out["error"] = f"판정·금액 표현 {out['seen']['dropped']}개 뺌"
    except Exception as e:  # noqa: BLE001 — 한 장이 실패해도 나머지는 그대로
        out["error"] = type(e).__name__
    return out


def merge(per: list[dict], programs: dict) -> dict:
    seen = [p["seen"] for p in per if p.get("seen")]
    places = [s["place"] for s in seen if s["place"] != "기타"]
    place = max(set(places), key=places.count) if places else None
    rooms_all = {r for s in seen for r in s["rooms"]}
    if place is None and rooms_all & HOME_ROOMS:          # 모델이 '기타'로 답해도 거실·방·주방이 보이면 집(11.22. 실사용 테스트)
        place = "주택"
    elif place is None and rooms_all & SHOP_ROOMS:
        place = "상가·사업장"
    flooded = any(s.get("flooded") for s in seen)
    water = max((s["water_mark"] for s in seen), key=WATER.index, default="없음")
    rooms = sorted({r for s in seen for r in s["rooms"]})
    structure = sorted({x for s in seen for x in s["structure"]})
    items = []
    for s in seen:
        items += [x for x in s["items"] if x not in items]
    suggest, why = {}, []
    if place in ("주택", "상가·사업장"):
        suggest["target"] = "주택" if place == "주택" else "사업장"
        why.append(f"사진 속 장소: {place}")
    if water != "없음" or flooded:                        # 물 흔적이 보이면 구조 피해보다 침수가 먼저(호우 피해 대부분)
        suggest["damage_type"] = "침수"
        why.append((f"물 자국 높이: {water}" if water != "없음" else "물에 잠긴 흔적이 보여요") + (f" ({', '.join(rooms)})" if rooms else ""))
        if structure:
            why.append(f"보이는 구조 피해: {', '.join(structure)}")
    elif structure:
        suggest["damage_type"] = "파손"
        why.append(f"보이는 구조 피해: {', '.join(structure)} — 반파·전파 여부는 공무원 현장 조사로 정해져요")
    links = []
    for it in items:
        for pat, pid in ITEM_LINKS:
            if re.search(pat, it) and pid in programs and not any(l["program_id"] == pid for l in links):
                links.append({"program_id": pid, "name": programs[pid]["name"], "because": it})
    return {"suggest": suggest, "why": why, "water_mark": water, "rooms": rooms, "structure": structure, "items": items[:12],
            "links": links, "flooded": flooded, "n_read": len(seen), "n": len(per)}


def intake(images: list[bytes], programs: dict, llm=None) -> dict:
    per = [read_one(d, llm) for d in images]
    out = merge(per, programs)
    out["photos"] = [{"sha256": p["sha256"], "taken_at": p["taken_at"], "read": bool(p["seen"]), "error": p["error"]} for p in per]
    out["by"] = "CLOVA Studio(HCX-005 이미지)" if llm is not None else "AI 키 없음 — 촬영 시각만"
    out["note"] = "사진은 저장하지 않아요. 칸은 후보로만 채우니 맞는지 확인해 주세요. 피해 정도·금액은 공무원 조사로 정해져요."
    return out
