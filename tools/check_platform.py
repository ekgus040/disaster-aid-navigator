"""민관협력 플랫폼(네이버클라우드) 연결 확인 — 키 값은 출력하지 않는다.

실행: mvp 폴더에서 `python tools/check_platform.py`
"""
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))

from ai import explain, intake  # noqa: E402
from ai.clova import ClovaOCR, ClovaStudio, Sens  # noqa: E402
from match import Profile, load_kb, match  # noqa: E402


def line(ok, name, msg):
    print(f"[{'OK' if ok else ('--' if ok is None else 'X ')}] {name}: {msg}")


def main():
    print("== 재난지원 내비게이터 · 플랫폼 연결 확인 ==")
    programs, events = load_kb()
    studio = ClovaStudio()
    if not studio.available():
        line(None, "CLOVA Studio", ".env에 CLOVA_STUDIO_KEY 없음")
    else:
        try:
            ans = studio.chat("한 단어로만 답해.", "안녕?", max_tokens=10)
            line(True, "CLOVA Studio 연결", f"{studio.model} 응답 '{ans.strip()[:20]}'")
            r = intake.parse("통영 광도면에 사는데 1층 거실까지 물이 찼어요. 월세로 살고 가족은 세 명이에요",
                             events["EV-2026-08-GN-RAIN"]["areas"], llm=studio)
            line(r["method"] != "rule", "AI 말로 입력", " / ".join(r["summary"]) + (f" (버림: {r['dropped']})" if r["dropped"] else ""))
            res = {x.program_id: x for x in match(Profile("48310", "고현동", "주택", "침수", {"is_resident": True}),
                                                    "EV-2026-08-GN-RAIN", date(2026, 8, 22))}["D02"]
            e = explain.explain({"status": res.status, "reasons": res.reasons, "deadline": res.deadline}, programs["D02"], llm=studio)
            line(e["by"] == "CLOVA Studio", "AI 쉬운 설명", f"[{e['by']}] {e['text']}")
            if e.get("rejected"):
                print(f"     ↳ 차단된 AI 답: {e['rejected']}\n     ↳ 차단 사유: {e.get('reason')}")
        except Exception as ex:  # noqa: BLE001
            line(False, "CLOVA Studio", f"{type(ex).__name__}: {str(ex)[:200]}")
    ocr = ClovaOCR()
    img = ROOT.parent / "통영+거제호우피해납세자세정지원안내.png"
    if not ocr.available():
        line(None, "CLOVA OCR", ".env에 CLOVA_OCR_URL·CLOVA_OCR_SECRET 없음")
    elif img.exists():
        try:
            lines = ocr.read_lines(img)
            line(bool(lines), "CLOVA OCR", f"{len(lines)}줄 인식 — 첫 줄 '{lines[0][:30] if lines else ''}'")
            from ai import notice
            c = notice.compare(notice.extract(lines, llm=studio if studio.available() else None))
            f = c["fields"]
            line(c["status"] != "검증 실패", "AI 공고 구조화",
                 f"{c['status']} — {f.get('issuer')} / {', '.join(f.get('regions') or [])} / {f.get('item')} / "
                 f"{f.get('original')} → {f.get('new')} (추출: {f.get('method')}, 원문 일치: {f.get('verified_fields')})")
            if c["status"] == "검증 실패":
                print("     ↳ OCR 원문: " + " | ".join(lines))
        except Exception as ex:  # noqa: BLE001
            line(False, "CLOVA OCR", f"{type(ex).__name__}: {str(ex)[:200]}")
    from engine.crisis import CrisisClient
    cc = CrisisClient()
    if not cc.available():
        line(None, "위기 데이터(NIA)", ".env에 CRISIS_API_URL·CRISIS_API_KEY 없음 (사무국 발급 대기)")
    else:
        try:
            evs = cc.fetch()
            line(True, "위기 데이터(NIA)", f"이벤트 {len(evs)}건 수신")
        except Exception as ex:  # noqa: BLE001
            line(False, "위기 데이터(NIA)", f"{type(ex).__name__}: {str(ex)[:200]}")
    from engine.riskzone import RiskZoneClient, for_area, load
    if not RiskZoneClient().available():
        line(None, "재해위험지구(재난안전데이터)", ".env에 SAFETYDATA_KEY 없음 (이용 승인 대기)")
    else:
        try:
            d = load()
            line(d["available"], "재해위험지구(재난안전데이터)",
                 d.get("message") or f"거제 {for_area(d, '48310')['in_sigungu']}곳 · 통영 {for_area(d, '48220')['in_sigungu']}곳 (허용 IP: 서버만 — PC에서는 실패가 정상)")
        except Exception as ex:  # noqa: BLE001
            line(False, "재해위험지구(재난안전데이터)", f"{type(ex).__name__}: {str(ex)[:200]}")
    s = Sens(dry_run=False)
    line(None if s.dry_run else True, "SENS 문자", "실발송 가능" if not s.dry_run else "키·발신번호 없음 → 미리보기 모드")
    print("\n키 값은 화면에 표시하지 않았어요.")


if __name__ == "__main__":
    main()
    if sys.platform.startswith("win"):
        input("\n엔터를 누르면 창이 닫혀요...")
