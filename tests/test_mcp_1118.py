"""AI 에이전트 연계 — MCP 서버(11.18., 2차 교류회 멘토 C '모두의 AI' 연계)."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from fastapi.testclient import TestClient  # noqa: E402

from app.server import app  # noqa: E402

C = TestClient(app)


def rpc(method, params=None, rid=1):
    body = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        body["params"] = params
    return C.post("/mcp", json=body)


def call(name, args):
    r = rpc("tools/call", {"name": name, "arguments": args}).json()["result"]
    return r, r.get("structuredContent")


class Protocol(unittest.TestCase):
    def test_initialize(self):
        r = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}).json()
        self.assertEqual(r["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", r["result"]["capabilities"])
        self.assertIn("개인정보", r["result"]["instructions"])

    def test_unknown_version_falls_back(self):
        r = rpc("initialize", {"protocolVersion": "1999-01-01"}).json()
        self.assertEqual(r["result"]["protocolVersion"], "2025-06-18")

    def test_notification_202_and_get_405(self):
        self.assertEqual(C.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code, 202)
        self.assertEqual(C.get("/mcp").status_code, 405)

    def test_errors(self):
        self.assertEqual(rpc("nope").json()["error"]["code"], -32601)
        self.assertEqual(C.post("/mcp", content=b"{bad", headers={"Content-Type": "application/json"}).json()["error"]["code"], -32700)
        self.assertEqual(rpc("tools/call", {"name": "rm_rf", "arguments": {}}).json()["error"]["code"], -32602)

    def test_tools_read_only(self):
        tools = rpc("tools/list").json()["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], ["list_disasters", "check_support", "get_support_detail", "search_evidence"])
        for t in tools:
            self.assertTrue(t["annotations"]["readOnlyHint"])
            self.assertFalse(t["inputSchema"]["additionalProperties"])   # 개인정보 칸을 받을 자리가 없음


class Tools(unittest.TestCase):
    def test_check_support_matches_app(self):
        _, d = call("check_support", {"sigungu": "통영", "emd": "광도면", "target": "주택", "damage_type": "침수",
                                      "tenure": "세입자", "household_size": 3, "as_of": "2026-09-05"})
        app_r = C.post("/api/analyze", json={"sigungu_code": "48220", "emd": "광도면", "target": "주택", "damage_type": "침수",
                                             "as_of": "2026-09-05", "extra": {"is_owner": False, "is_tenant": True,
                                                                              "is_resident": True, "household_size": 3}}).json()
        self.assertEqual(d["summary"]["base_amount_confirmed"], app_r["plan"]["cash_total_confirmed"])
        self.assertEqual(d["summary"]["available"],
                         sum(1 for x in app_r["results"] if x["status"] == "현재 확인 가능" and x["program_id"] != "D01"))
        self.assertTrue(d["special_disaster_zone"]["declared"])
        self.assertFalse(d["stored"])
        self.assertTrue(all(r["sources"] for r in d["results"] if r["verified"] and r["status"] == "현재 확인 가능"))

    def test_input_errors_are_tool_errors(self):
        r, _ = call("check_support", {"sigungu": "부산", "target": "주택", "damage_type": "침수"})
        self.assertTrue(r["isError"])
        r, _ = call("check_support", {"sigungu": "통영", "target": "주택", "damage_type": "침수", "conditions": {"name": "홍길동"}})
        self.assertTrue(r["isError"])
        self.assertIn("쓸 수 있는 키", r["content"][0]["text"])
        r, _ = call("check_support", {"sigungu": "통영", "emd": "없는동", "target": "주택", "damage_type": "침수"})
        self.assertTrue(r["isError"])

    def test_detail_and_search(self):
        _, d = call("get_support_detail", {"program_id": "g25"})
        self.assertEqual(d["program_id"], "G25")
        self.assertIn("위기가족", d["report_form_field"]["field"])
        _, s = call("search_evidence", {"question": "세입자도 침수 지원금 받나요?", "k": 3})
        self.assertTrue(s["hits"] and all(h["sources"] is not None for h in s["hits"]))

    def test_list_disasters(self):
        _, d = call("list_disasters", {})
        ids = [x["id"] for x in d["disasters"]]
        self.assertIn("EV-2026-08-GN-RAIN", ids)
        self.assertIn("EV-2025-03-YN-FIRE", ids)
