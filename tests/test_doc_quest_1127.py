"""서류별 발급처 + 서류를 갖출수록 열리는 지원(11.27. 소상공인시장진흥공단 통영센터 현장 실무자 의견)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "engine"), str(ROOT)]

from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402

C = TestClient(server.app)


def _an(target, extra, sg="48310", emd="고현동"):
    r = C.post("/api/analyze", json={"sigungu_code": sg, "emd": emd, "target": target, "damage_type": "침수",
                                     "extra": extra, "as_of": "2026-08-22"})
    assert r.status_code == 200
    return r.json()


def test_business_quest_order_and_unlocks():
    q = _an("사업장", {"is_business": True})["doc_quest"]
    keys = [s["key"] for s in q]
    assert keys == ["사업자등록증", "소상공인 확인서", "피해 신고", "피해사실확인서", "재해 확인증"]
    by = {s["key"]: {p["id"] for p in s["programs"]} for s in q}
    assert {"G08D", "G08E"} <= by["재해 확인증"]          # 확인증 단계에서 정책자금이 열림
    assert "D03" in by["피해 신고"]                         # 소상공인 재난지원금: 사업자등록증·소상공인 확인서 + 신고
    assert not by["사업자등록증"] and not by["소상공인 확인서"]   # 미리 받아 둘 서류


def test_g08d_direct_vs_proxy_note():
    q = _an("사업장", {"is_business": True})["doc_quest"]
    g = next(p for s in q for p in s["programs"] if p["id"] == "G08D")
    assert "직접대출" in g["note"] and "대리대출" in g["note"] and "체납" in g["note"]


def test_issuer_online_flags():
    q = {s["key"]: s for s in _an("사업장", {"is_business": True})["doc_quest"]}
    assert q["소상공인 확인서"]["online"] and "sminfo.mss.go.kr" in q["소상공인 확인서"]["issuer"]
    assert "지자체" in q["재해 확인증"]["issuer"] and not q["재해 확인증"]["online"]


def test_program_doc_info_has_issuer():
    d = _an("사업장", {"is_business": True})
    g = next(r for r in d["results"] if r["program_id"] == "G08D")
    assert g["program"]["doc_info"][0]["key"] == "재해 확인증"


def test_house_has_no_business_docs():
    keys = [s["key"] for s in _an("주택", {"is_resident": True})["doc_quest"]]
    assert "소상공인 확인서" not in keys and "재해 확인증" not in keys
