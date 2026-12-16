"""읽기 순서 점검 — 결과 목록 '앞에서 K장만 읽는' 사용자가 핵심 지원을 얼마나 보는지 (11.10.)

홀드아웃 재평가(11.1.)의 디지털 저숙련 페르소나 6명(H01·H06·H07·H11·H17·H18)과 같은 조건으로
결과 목록의 카드 순서를 만들고, 기존 배치(감면 낱장)와 묶음 배치(공공요금·보험료 감면 한 장)를 비교한다.
AI 페르소나 응답이 아니라 카드 배치만 보는 구조 점검이다. 정답 항목은 재평가와 같은 규칙:
핵심 지원(재난지원금·복구비·세입자 보조) + 장기구호비 + 전기·가스·통신·TV·건보료 감면.
실행: python tools/read_order_check.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from fastapi.testclient import TestClient  # noqa: E402
from app.server import app  # noqa: E402

GJ, TY = "48310", "48220"
LOW = [("H01", GJ, "장승포동", "2026-08-23", "침수", "owner", 1, "주택 침수 재난지원금"),
       ("H06", GJ, "아주동", "2026-08-24", "침수", "tenant", 3, "주택 침수 재난지원금"),
       ("H07", GJ, "남부면", "2026-09-03", "전파", "owner", 2, "주택 복구비 지원·융자(전파·반파·유실)"),
       ("H11", TY, "산양읍", "2026-08-23", "침수", "owner", 2, "주택 침수 재난지원금"),
       ("H17", TY, "욕지면", "2026-09-05", "전파", "owner", 1, "주택 복구비 지원·융자(전파·반파·유실)"),
       ("H18", TY, "미수동", "2026-09-10", "반파", "tenant", 2, "세입자 보조")]
UTIL = ["전기요금 감면", "도시가스요금 감면", "유·무선 통신 서비스 요금 감면", "TV 수신료 면제", "국민건강보험료 경감"]
ORDER = ["현재 확인 가능", "추가 확인 필요", "조건 변경 시 재확인"]


def in_bundle(r):  # web/index.html의 inBundle과 같은 규칙
    return r["program"]["method"] == "원스톱" and r["program"]["category"] in ("공공요금", "사회보험")


def layout(results, bundle):  # web/index.html의 listGroup과 같은 배치
    out = []
    for s in ORDER:
        rs = [r for r in results if r["status"] == s]
        b = [r for r in rs if in_bundle(r)]
        if not bundle or len(b) < 2:
            out += [[r["name"]] for r in rs]
            continue
        rest = [r for r in rs if not in_bundle(r)]
        at = 1 if rest and rest[0]["program_id"] == "D01" else 0
        out += [[r["name"]] for r in rest[:at]] + [[r["name"] for r in b]] + [[r["name"]] for r in rest[at:]]
    return out


def main():
    c = TestClient(app)
    lays = {}
    for pid, sgg, emd, d, dmg, ten, hh, core in LOW:
        x = {"household_size": hh, "is_owner": ten == "owner", "is_tenant": ten == "tenant", "is_resident": True}
        r = c.post("/api/analyze", json={"sigungu_code": sgg, "emd": emd, "target": "주택", "damage_type": dmg,
                                         "as_of": d, "extra": x}).json()
        lays[pid] = ({"old": layout(r["results"], False), "new": layout(r["results"], True)}, [core, "이재민 장기구호비"] + UTIL)
    print("카드 수(기존 → 묶음):", ", ".join(f"{p} {v['old'].__len__()}→{v['new'].__len__()}" for p, (v, _) in lays.items()))
    for k in range(3, 11):
        row = []
        for key in ("old", "new"):
            hit = tot = 0
            for v, exp in lays.values():
                seen = {n for card in v[key][:k] for n in card}
                hit += sum(e in seen for e in exp)
                tot += len(exp)
            row.append(f"{hit}/{tot}")
        print(f"앞 {k}장만 읽을 때: 기존 {row[0]} → 묶음 {row[1]}")


if __name__ == "__main__":
    main()
