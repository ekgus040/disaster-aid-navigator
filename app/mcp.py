"""AI 에이전트 연계 — MCP(Model Context Protocol) 서버 (11.18., 2차 교류회 멘토 C '모두의 AI' 연계).

과기정통부 '모두의 AI'(KT 컨소시엄 등)는 공공기관 API를 MCP 도구로 바꿔 AI 에이전트에 연결한다.
이 모듈은 판정 엔진을 MCP 도구로 내놓는다 — 에이전트가 "통영 광도면 세입자 집이 잠겼어요"를 받으면
check_support를 불러 규정 기반 판정·기한·출처를 받아 답한다(판정은 LLM이 아니라 규칙 엔진).

전송: Streamable HTTP(POST /mcp, JSON-RPC 2.0, 응답은 application/json — 상태를 두지 않음). GET은 405(서버 푸시 없음).
개인정보: 도구 입력은 시·군·읍·면·동·피해 대상·유형·예/아니오 조건뿐이고, 요청 내용은 저장하지 않는다.
"""
from __future__ import annotations

import json
from typing import Any, Callable

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "disaster-navigator", "title": "재난지원 내비게이터", "version": "1.0"}
INSTRUCTIONS = (
    "재난 피해 주민이 받을 수 있는 정부·지자체 지원(재난지원금, 세금·공공요금 감면, 융자, 심리·가족 지원 등)을 "
    "규정·고시 원문 기반 규칙 엔진으로 판정한다. 순서: list_disasters로 재난과 지역 확인 → check_support로 판정 → "
    "필요하면 get_support_detail·search_evidence로 근거 확인. "
    "결과는 지급 결정이 아니며 최종 확정은 시·군·구 피해 조사로 이루어진다고 함께 알릴 것. 답에는 sources의 출처를 표시할 것. "
    "이름·주민등록번호·상세 주소(번지)·연락처 같은 개인정보는 도구에 넣지 말 것 — 필요하지도 않다."
)


class ToolError(Exception):
    """도구 실행 중 사용자 입력 문제 — 프로토콜 오류가 아니라 isError 결과로 돌려준다(에이전트가 고쳐서 다시 부를 수 있게)."""


def _ok(rid, result):
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _err(rid, code: int, msg: str):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}}


def handle(msg: Any, tools: list[dict], call: Callable[[str, dict], Any]) -> dict | None:
    """JSON-RPC 메시지 하나를 처리. 알림(id 없음)이면 None."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _err(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
    rid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:   # 알림(notifications/initialized 등) — 응답 없음
        return None
    if method == "initialize":
        want = params.get("protocolVersion")
        return _ok(rid, {"protocolVersion": want if want in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                         "capabilities": {"tools": {"listChanged": False}},
                         "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS})
    if method == "ping":
        return _ok(rid, {})
    if method == "tools/list":
        return _ok(rid, {"tools": tools})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in {t["name"] for t in tools}:
            return _err(rid, -32602, f"Unknown tool: {name}")
        if not isinstance(args, dict):
            return _err(rid, -32602, "arguments must be an object")
        try:
            out = call(name, args)
        except ToolError as e:
            return _ok(rid, {"content": [{"type": "text", "text": str(e)}], "isError": True})
        text = json.dumps(out, ensure_ascii=False, default=str)
        return _ok(rid, {"content": [{"type": "text", "text": text}], "structuredContent": out, "isError": False})
    return _err(rid, -32601, f"Method not found: {method}")


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


RO = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}


def tool_defs(conditions_desc: str) -> list[dict]:
    """도구 4개 — 모두 읽기 전용."""
    ev = {"type": "string", "description": "재난 ID(list_disasters의 id). 비우면 운영 중인 재난(2026년 8월 경남 집중호우)"}
    return [
        {"name": "list_disasters", "title": "재난 목록",
         "description": "판정할 수 있는 재난(자연재난·사회재난)과 재난별 대상 시·군·읍·면·동, 특별재난지역 선포 일정을 돌려준다.",
         "inputSchema": _schema({}, []), "annotations": {"title": "재난 목록", **RO}},
        {"name": "check_support", "title": "받을 수 있는 지원 판정",
         "description": ("피해 지역·대상·유형으로 받을 수 있는 지원을 판정한다. 상태는 '현재 확인 가능'·'추가 확인 필요'(조건을 더 알아야 함)·"
                         "'조건 변경 시 재확인'(특별재난지역 선포 확대 등). 신고·신청 기한(D-day), 신청 방법(피해 신고서로 함께 처리/따로 신청), "
                         "기준 금액, 출처를 함께 준다. 결과는 지급 결정이 아님."),
         "inputSchema": _schema({
             "event_id": ev,
             "sigungu": {"type": "string", "description": "시·군 이름 또는 코드. 예: 통영시, 통영, 48220"},
             "emd": {"type": "string", "description": "읍·면·동 이름(선택, 행정동 또는 법정동). 예: 광도면. 모르면 비움 — 특별재난지역 여부가 '추가 확인'이 될 수 있음"},
             "target": {"type": "string", "enum": ["주택", "사업장", "농어업"], "description": "피해 대상"},
             "damage_type": {"type": "string", "enum": ["침수", "반파", "전파", "유실", "파손", "해당없음"],
                             "description": "피해 유형(농어업은 '해당없음')"},
             "tenure": {"type": "string", "enum": ["소유자_실거주", "소유자_미거주", "세입자"],
                        "description": "주택 피해일 때 주거 형태(선택) — 침수 지원금은 실제 거주하는 소유자·세입자에게"},
             "household_size": {"type": "integer", "minimum": 1, "maximum": 30, "description": "가족 수(선택, 주민등록상 세대원)"},
             "business": {"type": "string", "enum": ["소상공인", "중소기업"], "description": "사업장 피해일 때 사업자 구분(선택, 기본 소상공인)"},
             "as_of": {"type": "string", "format": "date", "description": "기준일 YYYY-MM-DD(선택, 비우면 오늘)"},
             "conditions": {"type": "object", "description": conditions_desc},
         }, ["sigungu", "target", "damage_type"]),
         "annotations": {"title": "지원 판정", **RO}},
        {"name": "get_support_detail", "title": "지원 제도 자세히",
         "description": "지원 제도 하나(check_support의 program_id)의 대상·조건, 신청 방법·서류, 금액 기준, 근거 법령, 출처, 피해신고서에 표시할 칸을 돌려준다.",
         "inputSchema": _schema({"program_id": {"type": "string", "description": "예: D02, S29, G25"},
                                 "sigungu": {"type": "string", "description": "시·군 이름 또는 코드(선택) — 지역별 제한 안내"}},
                                ["program_id"]),
         "annotations": {"title": "지원 자세히", **RO}},
        {"name": "search_evidence", "title": "근거 원문 찾기",
         "description": ("질문과 관련된 근거 원문 조각(규정·고시·보도자료·지자체 공고·피해신고서 서식 안내)을 찾아 출처와 함께 돌려준다. "
                         "답을 만들지는 않는다 — 에이전트는 이 조각에 있는 내용만으로 답하고 근거를 표시할 것."),
         "inputSchema": _schema({"question": {"type": "string", "description": "예: 세입자도 침수 지원금을 받나요?"},
                                 "event_id": ev,
                                 "k": {"type": "integer", "minimum": 1, "maximum": 6, "description": "조각 수(기본 4)"}},
                                ["question"]),
         "annotations": {"title": "근거 찾기", **RO}},
    ]
