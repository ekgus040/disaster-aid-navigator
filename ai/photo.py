"""AI ⑤ 피해 사진 기록 보조 — 피해 산정이 아니라 '복구 전 증거를 믿을 수 있게 남기기'.

하는 일
- 원본 해시(SHA-256)와 서버 수신 시각 기록 → 이후 편집 여부 확인 가능
- 사진 속 촬영 시각(EXIF)이 재난 기간 이후인지, 위치(GPS)가 신고 시·군 범위 안인지 확인
- 해상도 확인 (확대해도 균열·수위선이 보이는지)
- CLOVA Studio(HCX-005) 키가 있으면 사진 속 피해 부위·촬영 종류를 보고 '빠진 촬영'을 안내
하지 않는 일: 피해 등급·금액 판정, 공식 조사 대체. 좌표 원문은 돌려주지 않는다(범위 안/밖만).
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))

from PIL import ExifTags, Image

# 시·군 대략 범위(위도, 경도) — 섬 포함. 경계 판정이 아니라 '명백히 다른 곳' 걸러내기 용도.
# 두 범위가 겹치는 곳(경도 128.42~128.58)에서는 거제도 서쪽 견내량 해협(대략 경도 128.47)보다 서쪽만 통영으로 보고,
# 그 동쪽(거제 서해안·한산도 일대)은 사각형으로 가릴 수 없어 '확인 필요'로 둠(10.31. 점검)
STRAIT_LON = 128.47
LATE_DAYS = 30   # 재난 끝난 뒤 이보다 늦게 찍은 사진은 '확인 필요'
BBOX = {"48310": (34.70, 35.08, 128.42, 128.78),   # 거제시
        "48220": (34.55, 35.00, 128.08, 128.58)}   # 통영시


def _gps_deg(v) -> float:
    d, m, s = (float(x) for x in v)
    return d + m / 60 + s / 3600


def read_meta(img: Image.Image) -> dict:
    ex = img.getexif()
    out = {"taken": None, "gps": None, "device": None}
    sub = ex.get_ifd(0x8769) if ex else {}
    t = sub.get(36867) or ex.get(306)   # DateTimeOriginal, DateTime
    if t:
        try:
            taken = datetime.strptime(str(t).strip(), "%Y:%m:%d %H:%M:%S")
            # EXIF 시각은 기기 현지 시각. 오프셋(OffsetTimeOriginal)이 있으면 한국 시각으로 바꿈 — 없으면 한국 시각으로 봄
            off = sub.get(36881) or sub.get(36880)   # OffsetTimeOriginal, OffsetTime
            m = re.match(r"([+-])(\d{2}):?(\d{2})", str(off or "").strip())
            if m:
                tz = timezone((1 if m[1] == "+" else -1) * timedelta(hours=int(m[2]), minutes=int(m[3])))
                taken = taken.replace(tzinfo=tz).astimezone(KST).replace(tzinfo=None)
            out["taken"] = taken
        except ValueError:
            pass
    gps = ex.get_ifd(0x8825) if ex else {}
    if gps.get(2) and gps.get(4):
        lat, lon = _gps_deg(gps[2]), _gps_deg(gps[4])
        if gps.get(1) == "S":
            lat = -lat
        if gps.get(3) == "W":
            lon = -lon
        out["gps"] = (lat, lon)
    mk, md = ex.get(271), ex.get(272)
    out["device"] = " ".join(str(x) for x in (mk, md) if x) or None
    return out


VISION = ("너는 재난 피해 사진 촬영을 돕는 도우미다. 피해 정도나 금액은 절대 판단하지 않는다. "
          "사진에 보이는 것만 JSON으로 답한다: {\"shot\": \"전경|근접|수위선|가재도구|기타\", "
          "\"seen\": [보이는 피해 부위 최대 3개, 짧은 명사], \"tip\": \"신고용으로 더 찍으면 좋은 장면 한 문장\"}")


def check(data: bytes, sigungu_code: str, event: dict, damage_type: str = "침수", guide: dict | None = None,
          llm=None, now: datetime | None = None, crisis_events: list | None = None) -> dict:
    # 서버 시간대(UTC 등)와 무관하게 한국 시각으로 비교 — 서버가 UTC면 최근 9시간 사진이 '미래'로 나오던 문제(10.31. 점검)
    now = now or datetime.now(KST).replace(tzinfo=None)
    img = Image.open(io.BytesIO(data))
    meta = read_meta(img)
    start = date.fromisoformat(event["period"]["start"])
    end = date.fromisoformat(event["period"].get("end") or event["period"]["start"])
    checks = []

    def add(ok, title, detail):
        checks.append({"ok": ok, "title": title, "detail": detail})

    t = meta["taken"]
    if t is None:
        add(None, "촬영 시각 없음", "사진에 촬영 시각이 없어요. 휴대폰 기본 카메라로 찍은 원본을 올리거나, 이 화면에서 바로 촬영하세요. 서버 수신 시각은 기록됐어요.")
    elif t.date() < start:
        add(False, "재난 이전 사진", f"촬영 {t:%Y-%m-%d %H:%M} — 재난 시작({start}) 전이에요. 피해 사진으로 쓰기 어려워요.")
    elif t > now:
        add(False, "촬영 시각 이상", "촬영 시각이 현재보다 뒤예요. 기기 시간 설정을 확인하세요.")
    elif (t.date() - end).days > LATE_DAYS:   # 11.13. 2020년 태풍에 2025년 사진도 '확인'으로 나오던 문제
        add(None, "재난 한참 뒤 사진", f"촬영 {t:%Y-%m-%d} — 재난이 끝난 날({end})에서 {(t.date() - end).days}일 뒤예요. "
            "피해 직후 사진이 아니면 이번 재난 피해인지 확인이 어려울 수 있어요. 피해 직후 사진이 있으면 그걸 함께 남기세요.")
    else:
        add(True, "촬영 시각 확인", f"촬영 {t:%Y-%m-%d %H:%M} — 재난 시작({start}) 이후예요.")

    g = meta["gps"]
    if g is not None and sigungu_code not in BBOX:   # 위치 범위 자료가 없는 지역 — '불일치'로 단정하지 않음(11.13.)
        add(None, "촬영 위치 미확인", f"촬영 위치({g[0]:.3f}, {g[1]:.3f})는 기록됐지만, 이 지역은 위치 범위 자료가 없어 맞는지 확인하지 않았어요. "
            "도로명 번호판이 보이는 전경을 함께 남기세요.")
    elif g is None:
        add(None, "위치 정보 없음", "위치가 없는 사진이에요. 건물 전경을 찍을 때 도로명 번호판이 함께 보이게 찍으면 주소 확인에 도움이 돼요.")
    else:
        def _in(code):
            b = BBOX.get(code)
            return b is not None and b[0] <= g[0] <= b[1] and b[2] <= g[1] <= b[3]
        inside = _in(sigungu_code)
        others = [c for c in BBOX if c != sigungu_code and _in(c)]
        if inside and others and g[1] < STRAIT_LON:   # 견내량 서쪽 = 통영 본토(시가지·용남·광도)
            inside, others = sigungu_code == "48220", []
        name = event["areas"].get(sigungu_code, {}).get("sigungu", "")
        if inside and others:
            add(None, "촬영 위치 확인 필요", f"{name}과 이웃 시의 경계 부근이라 위치만으로는 {name}인지 가리기 어려워요. 도로명 번호판이 보이는 전경을 함께 남기세요.")
        else:
            add(inside, "촬영 위치 " + ("확인" if inside else "불일치"),
                f"{name} 범위 안에서 찍은 사진이에요." if inside else f"{name} 범위 밖에서 찍은 사진이에요. 피해 장소 사진이 맞는지 확인하세요.")

    if crisis_events is not None and g is not None and t is not None:
        from engine.crisis import photo_match
        hits = photo_match(crisis_events, g, t)
        if hits:
            e = hits[0]
            add(True, "홍수경보 영향범위 안",
                f"촬영 지점이 {e.name} {e.kind} 영향범위 안이고, 경보 발령({e.start:%m/%d %H:%M}) 이후에 찍혔어요. (민관협력 플랫폼 위기 데이터)")
        else:
            add(None, "홍수경보 이력 없음", "촬영 지점·시각에 해당하는 홍수경보 기록이 없어요. 피해가 없다는 뜻은 아니에요.")

    w, h = img.size
    add(max(w, h) >= 1200, "해상도 " + ("충분" if max(w, h) >= 1200 else "낮음"),
        f"{w}×{h}px — " + ("확대해도 균열·수위선을 알아볼 수 있어요." if max(w, h) >= 1200 else "균열·수위선이 흐릴 수 있어요. 원본 크기로 다시 올려 주세요."))

    vision, by, vision_error = None, "규칙", None
    if llm is not None and getattr(llm, "available", lambda: True)():
        try:
            buf = io.BytesIO()
            im = img.convert("RGB")
            im.thumbnail((2000, 2000))
            im.save(buf, "JPEG", quality=85)
            raw = llm.chat(VISION, f"피해 유형: {damage_type}\n반드시 JSON 한 개로만 답한다. 피해가 안 보이면 "
                                   '{"shot": "기타", "seen": [], "tip": "피해 부위가 보이게 다시 찍어 주세요"}', max_tokens=400, temperature=0.0,
                           image_b64=base64.b64encode(buf.getvalue()).decode())
            if "{" not in raw:
                raise ValueError("JSON 아님")
            v = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
            # 판정·금액 표현 — 한글 수사 금액('삼백만원', '3백만 원')·'완파'·'지원금 받' 등도 차단(10.31. 점검)
            if re.search(r"(?:\d[\d,]*[십백천만억]*|[일이삼사오육칠팔구십백천만억]{2,})\s*원|등급|전파|반파|완파|소파|유실|지원금|받을\s*수|보상",
                         json.dumps(v, ensure_ascii=False)):
                vision, vision_error = None, "판정·금액 표현 차단"   # 판정·금액을 말하면 버림
            else:
                vision, by = {"shot": v.get("shot"), "seen": v.get("seen", [])[:3], "tip": v.get("tip")}, "CLOVA Studio(HCX-005)"
        except Exception as e:  # noqa: BLE001 — AI가 실패해도 규칙 점검 결과는 그대로
            vision, vision_error = None, type(e).__name__ + (f": {e}" if isinstance(e, ValueError) else "")
    todo = []
    if guide:
        pg = guide.get("photo_guide", {})
        key = {"파손": "소파"}.get(damage_type, damage_type)   # 화면의 '파손' = 별표 1의 '소파'(입증 가이드와 같은 매핑)
        todo = (pg.get(key, {}).get("shots", []) + pg.get("common", []))[:6]
    return {"sha256": hashlib.sha256(data).hexdigest(), "received_at": now.isoformat(timespec="seconds"),
            "device": meta["device"], "checks": checks, "vision": vision, "by": by, "vision_error": vision_error, "shot_list": todo,
            "note": "피해 등급·금액은 판단하지 않아요. 공식 확인은 담당 공무원의 피해 조사로 해요."}
