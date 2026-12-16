"""새 재난을 추가해 주민 화면에 판정이 나오기까지 — 운영자 입력 수와 서버 처리 시간 측정 (11.25.)

독립 채점 지적: '새 재난 추가에 걸리는 시간·비용이 제시되지 않음'
시나리오: 2022년 9월 태풍 힌남노(포항·경주) — 지식베이스(Layer 1)는 그대로 쓰고 Layer 2만 추가
  1) 새 재난 만들기(이름·종류·기간·시·군)  2) 선포 보도자료 붙여 넣기 → AI ⑥ 초안(키 없으면 규칙)
  3) 미리보기(새로 선포 범위에 들어간 지역)  4) 승인  5) 주민 판정
python tools/new_event_time.py  → 콘솔 요약 + tests/golden/new_event_time.md
데이터는 임시 파일에만 쓰고 끝나면 지움(운영 data/layer2_edits.json은 건드리지 않음)
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))

PRESS = ("정부는 9월 7일 태풍 힌남노로 큰 피해를 입은 경북 포항시와 경주시를 특별재난지역으로 우선 선포했다. "
         "이번 선포는 지자체의 자체 피해 조사 결과 선포 기준을 충족할 것으로 예상되는 지역을 대상으로 하며, "
         "특별재난지역으로 선포된 지역은 피해 복구비의 일부를 국비로 추가 지원받고, 피해 주민에게는 건강보험료 경감, "
         "전기·통신·도시가스 요금 감면 등 간접 지원이 추가로 주어진다.")


def run() -> dict:
    tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False).name
    os.unlink(tmp)
    os.environ.update(LAYER2_EDITS=tmp, ALLOW_OPEN_ADMIN="1")
    os.environ.pop("ADMIN_TOKEN", None)
    from fastapi.testclient import TestClient

    from app.server import app
    c = TestClient(app)
    t, steps = time.perf_counter(), []

    def step(name, inputs, fn):
        s = time.perf_counter(); r = fn(); steps.append((name, inputs, (time.perf_counter() - s) * 1000)); return r

    try:
        ev = {"name": "2022년 9월 태풍 힌남노 (포항·경주)", "hazard": "태풍", "start": "2022-09-05", "end": "2022-09-06",
              "areas": [{"sigungu_code": "47110", "sigungu": "포항시", "emd": []}, {"sigungu_code": "47130", "sigungu": "경주시", "emd": []}]}
        r = step("새 재난 만들기", 5, lambda: c.post("/api/admin/layer2/apply", json={"kind": "event", "data": ev, "approver": "측정"}))
        eid = r.json()["event_id"]
        d = step("선포 보도자료 붙여 넣기 → 초안", 1, lambda: c.post("/api/admin/layer2/draft", json={
            "event_id": eid, "text": PRESS, "title": "태풍 힌남노 특별재난지역 우선 선포", "url": "https://www.korea.kr/news/policyNewsView.do?newsId=148905736"})).json()
        dec = d["data"]
        dec.setdefault("source", {"title": "정책브리핑 힌남노 우선 선포", "url": "https://www.korea.kr/news/policyNewsView.do?newsId=148905736", "official": True})
        if d.get("missing"):   # 초안에서 빠진 칸은 운영자가 채움(입력 수에 더함)
            dec.update({"date": dec.get("date") or "2022-09-07", "type": dec.get("type") or "특별재난지역 우선 선포",
                        "scope": dec.get("scope") or [{"sigungu_code": "47110", "emd": "*"}, {"sigungu_code": "47130", "emd": "*"}]})
        pv = step("미리보기", 0, lambda: c.post("/api/admin/layer2/preview", json={"kind": "declaration", "event_id": eid, "data": dec})).json()
        step("승인", 1, lambda: c.post("/api/admin/layer2/apply", json={"kind": "declaration", "event_id": eid, "data": dec, "approver": "측정"}))
        res = step("주민 판정(포항 주택 침수)", 0, lambda: c.post("/api/analyze", json={
            "event_id": eid, "sigungu_code": "47110", "emd": "", "target": "주택", "damage_type": "침수", "as_of": "2022-09-08",
            "extra": {"is_resident": True, "is_owner": True, "household_size": 2}})).json()
        total = (time.perf_counter() - t) * 1000
        return {"steps": steps, "total_ms": total, "inputs": sum(s[1] for s in steps) + len(d.get("missing") or []),
                "draft_method": d.get("method"), "missing": d.get("missing") or [], "newly": pv.get("newly_in_zone"),
                "n_ok": sum(1 for x in res["results"] if x["status"] == "현재 확인 가능"), "n_all": len(res["results"]),
                "in_zone": res["zone"]["declared"]}
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def report(r: dict) -> str:
    rows = "\n".join(f"| {n} | {i} | {ms:,.0f} ms |" for n, i, ms in r["steps"])
    return (f"# 새 재난 추가 시간 측정 (태풍 힌남노 2022, Layer 2만 추가)\n\n"
            f"- 운영자 입력 {r['inputs']}칸(재난 이름·종류·시작·끝·시·군 5칸 + 보도자료 붙여 넣기 1번 + 승인 1번"
            f"{' + 초안에서 빠진 칸 ' + str(len(r['missing'])) + '개' if r['missing'] else ''}), 초안 방식: {r['draft_method']}\n"
            f"- 서버 처리 합계 {r['total_ms'] / 1000:.1f}초 — 승인 직후 주민 판정: 특별재난지역 {'포함' if r['in_zone'] else '아님'}, "
            f"현재 확인 가능 {r['n_ok']}건 / 전체 {r['n_all']}건\n"
            f"- 미리보기에서 새로 선포 범위에 들어간 지역: {', '.join(r['newly'] or [])}\n\n"
            f"| 단계 | 운영자 입력 | 서버 처리 |\n|---|---|---|\n{rows}\n\n"
            "지식베이스(지원 67개·조건·근거)는 재난마다 다시 만들지 않음 — 재난별로 바뀌는 선포·기한·추가 지원(Layer 2)만 입력. "
            "그 지역 조례 지원(지자체 자체 지원)은 지자체 공고 확인 뒤 별도로 추가해야 함(이 측정에는 없음)\n")


if __name__ == "__main__":
    r = run()
    text = report(r)
    (ROOT / "tests" / "golden" / "new_event_time.md").write_text(text, encoding="utf-8")
    print(text)
