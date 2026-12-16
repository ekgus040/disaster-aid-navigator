"""정답셋 대비 매칭 정확도 측정.

python tools/accuracy.py            → 콘솔 요약 + tests/golden/report.md
python tools/accuracy.py --check    → 위와 같고, 하나라도 틀리면 종료 코드 1(자동 테스트·배포에서 병합·배포를 막음, 11.12.)
정답셋(tests/golden/scenarios.json)은 규정·고시·공식 자료로 사람이 작성한 기대 결과.
정확도 = 통과한 확인 항목 수 / 전체 확인 항목 수, 시나리오 일치율 = 모든 항목이 맞은 시나리오 비율.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))
from match import Profile, match, plan  # noqa: E402


def run(path: Path = ROOT / "tests" / "golden" / "scenarios.json") -> dict:
    gold = json.loads(path.read_text(encoding="utf-8"))
    rows, total, passed = [], 0, 0
    for sc in gold["scenarios"]:
        p = sc["profile"]
        prof = Profile(p["sigungu_code"], p["emd"], p["target"], p["damage_type"], p["extra"])
        d = date.fromisoformat(sc["as_of"])
        res = {r.program_id: r for r in match(prof, gold["event"], d)}
        pl = plan(prof, gold["event"], d) if res else {"cash": [], "cash_total_confirmed": 0}
        cash = {i["id"]: i["amount"] for i in pl["cash"]}
        checks = []
        e = sc["expect"]
        if e.get("empty"):
            checks.append(("결과 없음", not res, f"{len(res)}건"))
        for pid, st in e.get("include", {}).items():
            got = res[pid].status if pid in res else "없음"
            checks.append((f"{pid} = {st}", got == st, got))
        for pid in e.get("exclude", []):
            checks.append((f"{pid} 제외", pid not in res, res[pid].status if pid in res else "제외"))
        for pid, amt in e.get("cash", {}).items():
            checks.append((f"{pid} 금액 {amt:,}", cash.get(pid) == amt, f"{cash.get(pid):,}" if cash.get(pid) else "없음"))
        for pid in e.get("no_cash", []):
            checks.append((f"{pid} 금액 합산 안 함", pid not in cash, f"{cash[pid]:,}" if pid in cash else "없음"))
        for pid, dl in e.get("deadline", {}).items():
            got = res[pid].deadline if pid in res else None
            checks.append((f"{pid} 기한 {dl}", got == dl, got))
        for pid, v in e.get("deadline_verified", {}).items():
            got = res[pid].deadline_verified if pid in res else None
            checks.append((f"{pid} 기한 {'공식 확인' if v else '보도 기준'}", got is v, got))
        if "cash_total_confirmed" in e:
            checks.append((f"확정 합계 {e['cash_total_confirmed']:,}", pl["cash_total_confirmed"] == e["cash_total_confirmed"],
                           f"{pl['cash_total_confirmed']:,}"))
        ok = sum(c[1] for c in checks)
        total += len(checks)
        passed += ok
        rows.append({"id": sc["id"], "desc": sc["desc"], "ok": ok == len(checks),
                     "fails": [(c[0], c[2]) for c in checks if not c[1]], "n": len(checks)})
    return {"status": gold["status"], "scenarios": len(rows), "scenario_pass": sum(r["ok"] for r in rows),
            "checks": total, "check_pass": passed, "rows": rows}


def report(r: dict) -> str:
    acc = r["check_pass"] / r["checks"] * 100
    sc = r["scenario_pass"] / r["scenarios"] * 100
    lines = [f"# 매칭 정확도 리포트 (정답셋 상태: {r['status']})", "",
             f"- 확인 항목 정확도: {r['check_pass']}/{r['checks']} = {acc:.1f}%",
             f"- 시나리오 일치율: {r['scenario_pass']}/{r['scenarios']} = {sc:.1f}%", "",
             "| ID | 시나리오 | 결과 |", "|---|---|---|"]
    for row in r["rows"]:
        res = "일치" if row["ok"] else "불일치: " + "; ".join(f"{a} (실제 {b})" for a, b in row["fails"])
        lines.append(f"| {row['id']} | {row['desc']} | {res} |")
    if r["status"] != "reviewed":
        lines += ["", "정답셋은 아직 외부 검토 전이라, 이 수치는 '규정 해석이 엔진에 맞게 구현됐는지'까지만 보여줌."]
    return "\n".join(lines) + "\n"


DEMO = [("2025년 7월 호우(경남) — 시연", "scenarios_2025.json"), ("2020년 9월 태풍 마이삭·하이선 — 시연", "scenarios_2020.json"),
        ("2025년 3월 영남 산불(사회재난) — 시연", "scenarios_2025_fire.json")]   # 11.25. 산불 정답셋 12건


if __name__ == "__main__":
    fails = 0
    r = run()
    fails += sum(not row["ok"] for row in r["rows"])
    text = report(r)
    (ROOT / "tests" / "golden" / "report.md").write_text(text, encoding="utf-8")
    print(text.split("\n| ID")[0])
    for row in r["rows"]:
        if not row["ok"]:
            print(" ✗", row["id"], row["desc"], row["fails"])
    # 시연 재난 정답셋(11.10.) — 운영 재난 수치와 섞지 않고 따로 표시
    demo = []
    for title, fn in DEMO:
        d = run(ROOT / "tests" / "golden" / fn)
        demo.append(f"## {title}\n\n" + report(d).split("\n", 2)[2])
        print(f"[{title}] 확인 항목 {d['check_pass']}/{d['checks']}, 시나리오 {d['scenario_pass']}/{d['scenarios']}")
        fails += sum(not row["ok"] for row in d["rows"])
        for row in d["rows"]:
            if not row["ok"]:
                print(" ✗", row["id"], row["desc"], row["fails"])
    (ROOT / "tests" / "golden" / "report_demo.md").write_text("# 시연 재난 정확도 리포트\n\n" + "\n".join(demo), encoding="utf-8")
    if "--check" in sys.argv and fails:
        print(f"정확도 하락: 틀린 시나리오 {fails}건")
        sys.exit(1)
