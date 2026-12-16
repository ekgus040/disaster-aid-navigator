"""CLOVA 실제 호출 점검 — AI ② 공고 빈칸 추출, ⑤ 피해 사진 점검(HCX-005 이미지 입력).

서버에서: cd /opt/navigator && venv/bin/python tools/clova_check.py
키 값은 출력하지 않는다. 결과는 data/clova_check.json에도 남긴다(증빙용).
"""
import base64
import io
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))

from PIL import Image  # noqa: E402

from ai import notice, photo  # noqa: E402
from ai.clova import ClovaStudio  # noqa: E402

out = {"at": datetime.now().isoformat(timespec="seconds")}
llm = ClovaStudio()
out["clova_studio_key"] = llm.available()
if not llm.available():
    print("CLOVA_STUDIO_KEY 없음 — .env 확인")
    sys.exit(1)

# ② 공고 빈칸 추출: 라벨('대상 세목')이 없는 공고 → 규칙이 세목을 못 찾고 HCX-005가 채움 → 원문 일치 검증
LINES = ["부산지방국세청 알림", "경상남도 통영시, 거제시 호우피해 납세자의 종합소득세 확정신고 무납부 고지분",
         "납부기한을 2026년 08월 31일에서 2026년 11월 02일로 연장합니다."]
try:
    f = notice.extract(LINES, llm=llm)
    out["notice"] = {"method": f["method"], "llm_error": f.get("llm_error"), "item": f["item"], "regions": f["regions"],
                     "original": f["original"], "new": f["new"], "verified_fields": f["verified_fields"]}
    print("② 공고 빈칸 추출:", f["method"], "| 세목:", f["item"], "| 검증:", f["verified_fields"])
except Exception as e:  # noqa: BLE001
    out["notice"] = {"error": f"{type(e).__name__}: {e}"}
    print("② 실패:", out["notice"]["error"])

# ⑤ 사진 점검: 이미지 입력 직접 호출(형식 2가지) → 성공한 형식으로 photo.check
img = Image.open(ROOT / "demo" / "sample_photo.jpg").convert("RGB")
img.thumbnail((2000, 2000))
buf = io.BytesIO()
img.save(buf, "JPEG", quality=85)
raw_b64 = base64.b64encode(buf.getvalue()).decode()
out["vision_tries"] = []
ok_prefix = None
for prefix in ("", "data:image/jpeg;base64,"):
    try:
        ans = llm.chat("사진에 보이는 것을 한 문장으로 말한다.", "이 사진을 설명해 줘.", max_tokens=80,
                       temperature=0.0, image_b64=prefix + raw_b64)
        out["vision_tries"].append({"prefix": bool(prefix), "ok": True, "answer": ans[:120]})
        print("⑤ 이미지 입력", "(data URI 접두어)" if prefix else "(base64)", "성공:", ans[:80])
        ok_prefix = prefix
        break
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"
        body = getattr(e, "read", None)
        if body:
            try:
                msg += " | " + e.read().decode("utf-8", "replace")[:300]
            except Exception:  # noqa: BLE001
                pass
        out["vision_tries"].append({"prefix": bool(prefix), "ok": False, "error": msg[:400]})
        print("⑤ 이미지 입력", "(data URI 접두어)" if prefix else "(base64)", "실패:", msg[:300])

if ok_prefix is not None:
    try:
        raw = llm.chat(photo.VISION, "피해 유형: 침수\n반드시 JSON 한 개로만 답한다. 피해가 안 보이면 "
                       '{"shot": "기타", "seen": [], "tip": "피해 부위가 보이게 다시 찍어 주세요"}', max_tokens=400, temperature=0.0, image_b64=raw_b64)
        out["vision_raw"] = raw[:400]
        print("⑤ 사진 점검 원답:", raw[:200].replace("\n", " "))
    except Exception as e:  # noqa: BLE001
        print("⑤ 사진 점검 원답 실패:", type(e).__name__, str(e)[:200])
    events = json.loads((ROOT / "kb" / "events.json").read_text(encoding="utf-8"))["events"][0]
    r = photo.check((ROOT / "demo" / "sample_photo.jpg").read_bytes(), "48220", events, "침수", llm=llm)
    out["photo_check"] = {"by": r["by"], "vision": r["vision"], "vision_error": r.get("vision_error")}
    print("⑤ 사진 점검 결과:", r["by"], r["vision"], "| 오류:", r.get("vision_error"))

(ROOT / "data").mkdir(exist_ok=True)
(ROOT / "data" / "clova_check.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print("\n저장: data/clova_check.json")
