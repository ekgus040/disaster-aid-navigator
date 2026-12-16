"""AI ⑦ 근거 검색 정확도 측정(11.17.) — 주민이 실제로 할 법한 질문 30개, 정답 근거 조각을 사람이 미리 정함.

hit@1: 첫 번째 근거가 정답 / hit@3: 상위 3개 안에 정답. 정답은 '이 질문에 답하려면 꼭 봐야 하는 조각' 중 하나.
실행: python tools/rag_eval.py [--check]   (--check: hit@3이 기준 미만이면 실패 — 자동 테스트에서 사용)
CLOVA_STUDIO_KEY가 있으면 임베딩 색인을 만든 뒤 '뜻+키워드'로도 측정한다.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from ai import rag  # noqa: E402
from match import load_kb  # noqa: E402

EV = "EV-2026-08-GN-RAIN"
TY, GJ = "48220", "48310"
# (질문, 시·군 코드 또는 None, 정답 조각 id 중 하나)
CASES = [
    ("세입자도 재난지원금 받나요?", TY, {"P:D02", "P:D04"}),
    ("월세 사는데 집이 물에 잠겼어요", TY, {"P:D02", "P:D04"}),
    ("집주인인데 안 살고 세 줬어요. 침수 지원금 받아요?", TY, {"P:D02", "P:D02B", "F:0"}),
    ("피해 신고 언제까지 해야 돼요?", TY, {"E:EV-2026-08-GN-RAIN:DL-REPORT-DEFAULT", "G:S2", "P:D01"}),
    ("거제 사는데 신고 기한 연장됐나요?", GJ, {"E:EV-2026-08-GN-RAIN:DL-REPORT-GEOJE-EXT", "E:EV-2026-08-GN-RAIN:DL-REPORT-GEOJE-SUPP"}),
    ("신고 기한 지났으면 아무것도 못 받나요?", TY, {"G:S2", "P:D01"}),
    ("사진이 없으면 어떻게 해요?", TY, {"G:S1", "PH:common"}),
    ("사진은 어떻게 찍어야 해요?", TY, {"PH:common", "PH:침수", "G:S1"}),
    ("벽에 금이 갔는데 뭘 찍어야 하나요", TY, {"PH:소파", "PH:반파"}),
    ("간접지원 칸이 어디예요?", TY, {"G:S3", "F:layout"}),
    ("신고서에 계좌번호도 적어야 해요?", TY, {"F:2"}),
    ("신고할 때 무슨 서류가 필요해요?", TY, {"D:0", "D:1", "P:D01", "D:4"}),
    ("피해사실확인서는 어디서 떼요?", TY, {"D:4"}),
    ("전기세도 감면되나요?", TY, {"P:S26"}),
    ("가스비 깎아 주나요", TY, {"P:S27"}),
    ("건보료 줄여 주나요?", TY, {"P:S33"}),
    ("TV 수신료도 면제돼요?", TY, {"P:S32"}),
    ("통신비 감면은 어떻게 받아요?", TY, {"P:S29", "F:S29"}),
    ("냉장고가 고장났어요", TY, {"P:G15"}),
    ("세금 내는 걸 미룰 수 있나요?", TY, {"P:G03", "P:G04", "P:T01"}),
    ("가게가 물에 잠겼는데 대출 받을 수 있나요", TY, {"P:G08D", "P:D03"}),
    ("소상공인 재난지원금 얼마예요?", TY, {"P:D03"}),
    ("집이 다 무너졌어요 지원 있나요", TY, {"P:D02B", "P:G01", "P:G02"}),
    ("살 곳이 없어요. 임시로 지낼 집 있나요?", TY, {"P:G01", "P:W01", "P:D05"}),
    ("너무 불안해서 잠을 못 자요", TY, {"P:N01"}),
    ("고등학생 아이 학비 지원 있어요?", TY, {"P:D06", "F:D06"}),
    ("차가 침수됐어요", TY, {"P:G16", "F:G16", "D:5", "P:L02"}),
    ("우리 동네도 특별재난지역이에요?", TY, {"E:EV-2026-08-GN-RAIN:DEC-1", "E:EV-2026-08-GN-RAIN:DEC-2"}),
    ("통영 전체가 특별재난지역 된 게 언제예요?", TY, {"E:EV-2026-08-GN-RAIN:DEC-2"}),
    ("가족 수는 어떻게 적어요?", TY, {"F:1"}),
]
# 조정에 쓰지 않은 질문(11.17. 튜닝 뒤 한 번만 측정) — 과적합 확인용
HOLDOUT = [
    ("반지하 방이 다 젖었어요. 받을 수 있는 거 있어요?", TY, {"P:D02", "P:D04", "P:D05"}),
    ("이재민 구호비는 하루에 얼마예요?", TY, {"P:D05"}),
    ("동의서는 몇 장 써야 해요?", TY, {"G:S4"}),
    ("공무원이 언제 확인하러 와요?", TY, {"G:S5"}),
    ("도시가스 칸에 뭘 적어요?", TY, {"F:S27", "P:S27"}),
    ("수도요금 감면도 따로 신청해야 하나요?", TY, {"P:G06"}),
    ("국민연금 못 내겠어요", TY, {"P:G07"}),
    ("사업자등록증도 내야 하나요?", TY, {"D:2"}),
    ("재해확인증은 왜 필요해요?", TY, {"D:3", "P:G08D", "P:G08C"}),
    ("거제시 재산세 감면돼요?", GJ, {"P:L01"}),
    ("집 고칠 돈 빌릴 수 있나요?", TY, {"P:G08A", "P:D02B"}),
    ("예비군 훈련 미룰 수 있어요?", TY, {"P:G19", "P:S37"}),
]


def run(index: rag.Index, cases=CASES) -> dict:
    h1 = h3 = 0
    miss = []
    for q, sgg, gold in cases:
        ids = [c["id"] for c, _ in index.search(q, k=3, sigungu=sgg)]
        h1 += bool(ids[:1] and ids[0] in gold)
        if set(ids) & gold:
            h3 += 1
        else:
            miss.append((q, ids))
    n = len(cases)
    return {"n": n, "hit1": h1, "hit3": h3, "miss": miss, "mode": index.mode()}


def main():
    programs, events = load_kb()
    chunks = rag.build_chunks(programs, events, EV)
    out = [run(rag.Index(chunks))]
    ho = run(rag.Index(chunks), HOLDOUT)
    from ai.clova import ClovaStudio
    llm = ClovaStudio()
    if llm.available():
        emb = rag.Embedder(llm)
        ix = rag.Index(chunks, emb)
        emb.warm(ix.texts)
        if emb.ready(ix.texts):
            out.append(run(ix))
    for r in out:
        print(f"[{r['mode']}] 질문 {r['n']}개 — hit@1 {r['hit1']}/{r['n']} ({r['hit1'] / r['n']:.0%}), hit@3 {r['hit3']}/{r['n']} ({r['hit3'] / r['n']:.0%})")
        for q, ids in r["miss"]:
            print(f"  놓침: {q} → {ids}")
    print(f"[홀드아웃·{ho['mode']}] 질문 {ho['n']}개 — hit@1 {ho['hit1']}/{ho['n']} ({ho['hit1'] / ho['n']:.0%}), hit@3 {ho['hit3']}/{ho['n']} ({ho['hit3'] / ho['n']:.0%})")
    for q, ids in ho["miss"]:
        print(f"  놓침: {q} → {ids}")
    if "--check" in sys.argv and out[0]["hit3"] / out[0]["n"] < 0.9:
        sys.exit(1)


if __name__ == "__main__":
    main()
