"""확장성 점검 — 새 재난을 Layer 2(kb/events.json 한 블록)만 추가했을 때 무엇이 재사용되는지 (11.10.)

비교: 2026년 8월 거제·통영 호우(운영) ↔ 시연용 지난 재난 2건
  - 2025년 7월 경남 호우: 산청·합천 우선 선포 → 의령·하동 전역, 거창 신원·남상면 추가 선포
  - 2020년 9월 태풍 마이삭·하이선: 울릉·영덕·울진 우선 선포 → 포항·경주 전역, 청송·영양 일부 읍면, 거제 동부면·장평동 2차 선포
출력: 재난별 Layer 1 재사용 수, Layer 2 블록 크기, 대표 시나리오의 선포 단계별 변화(timeline)
실행: python tools/expansion_report.py
"""
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))
from match import Profile, load_kb, match, timeline  # noqa: E402

CASES = {
    "EV-2025-07-GN-RAIN": [("산청군 산청읍", "48860", "산청읍", "침수"), ("거창군 신원면", "48880", "신원면", "침수"),
                           ("거창군 거창읍", "48880", "거창읍", "침수"), ("하동군 하동읍 · 반파", "48850", "하동읍", "반파"),
                           ("진주시(전역)", "48170", "", "침수"), ("밀양시 무안면", "48270", "무안면", "침수")],
    "EV-2020-09-TYPHOON": [("울릉군 울릉읍", "47940", "울릉읍", "침수"), ("포항시(전역)", "47110", "", "침수"),
                           ("청송군 파천면", "47750", "파천면", "침수"), ("청송군 진보면", "47750", "진보면", "침수"),
                           ("거제시 동부면", "48310", "동부면", "침수"), ("거제시 고현동", "48310", "고현동", "반파")],
}
OWNER = {"is_owner": True, "is_tenant": False, "is_resident": True, "household_size": 2}


def main():
    programs, events = load_kb()
    for eid, cases in CASES.items():
        ev = events[eid]
        common = [p for p in programs.values() if p.get("areas", "*") == "*" and p["id"] not in ev.get("exclude_programs", [])]
        block = json.dumps(ev, ensure_ascii=False, indent=2).count("\n") + 1
        print(f"\n[{ev['name']}] ({ev['hazard']})")
        print(f"Layer 1 제도 {len(programs)}개 중 전국 공통 {len(common)}개 그대로 재사용 · 재난별 제외 {len(ev.get('exclude_programs', []))}개")
        print(f"새 재난 추가 = Layer 2 한 블록({block}줄): 시·군 {len(ev['areas'])}개, 선포 {len(ev['declarations'])}건, 기한 {len(ev['deadlines'])}건 · "
              "엔진·화면 코드 변경 없음(11.10. 재난 선택 기능 이후)")
        used = set()
        for title, sgg, emd, dmg in cases:
            prof = Profile(sgg, emd, "주택", dmg, OWNER)
            tl = timeline(prof, eid, mvp_only=True)
            for p in tl:
                used |= {r.program_id for r in match(prof, eid, date.fromisoformat(p["date"]), mvp_only=True)}
            steps = " → ".join(f"{p['date'][5:].replace('-', '/')} {'선포' if p['in_zone'] else '밖'} {p['n_available']}건"
                               + (f"(+{len(p['new'])})" if p["new"] else "") for p in tl)
            print(f"- {title}: {steps}")
        print(f"대표 시나리오에서 쓰인 제도 {len(used)}개 — 모두 기존 Layer 1 항목")


if __name__ == "__main__":
    main()
