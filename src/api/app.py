"""FastAPI 배포 서버.

엔드포인트:
- GET  /            내장 웹 데모 UI (질문 → Tool 호출 트레이스 시각화 + 조치안/근거)
- GET  /health      서버·데이터 상태
- GET  /tools       MCP 스타일 Tool 목록(JSON Schema 포함)
- POST /agent/run   에이전트 실행 {query}
- GET  /metrics     요청·Tool·가드레일 메트릭
- GET  /drafts      사람 승인 대기 조치 초안 목록(감사용)
- POST /mcp         MCP 호환 JSON-RPC 2.0 (initialize, tools/list, tools/call, ping)
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import Body, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator

from ..agent.orchestrator import AgentOrchestrator
from ..config import Settings

STATIC_DIR = Path(__file__).resolve().parent / "static"
MCP_PROTOCOL_VERSION = "2025-06-18"


class AgentRunRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000, description="운영·장애대응 자연어 질문")

    @field_validator("query")
    @classmethod
    def _strip_and_check(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("query must not be blank")
        return stripped


def create_app(settings: Settings | None = None, orchestrator: AgentOrchestrator | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    orch = orchestrator or AgentOrchestrator(settings=settings)

    app = FastAPI(
        title="enterprise-mcp-tool-agent",
        description="사내 운영·장애대응 MCP 스타일 Tool-Calling AI 에이전트 (HITL 승인 초안)",
        version="1.0.0",
    )
    app.state.orchestrator = orch

    @app.get("/", include_in_schema=False)
    def index() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(content=html)

    @app.get("/health")
    def health() -> dict:
        return orch.health()

    @app.get("/tools")
    def tools() -> dict:
        return orch.tools()

    @app.post("/agent/run")
    def agent_run(payload: AgentRunRequest) -> dict:
        return orch.run(payload.query)

    @app.get("/metrics")
    def metrics() -> dict:
        return orch.metrics_snapshot()

    @app.get("/drafts")
    def drafts() -> dict:
        items = orch.registry.list_drafts()
        return {"count": len(items), "drafts": items}

    # ---------------------------------------------------------------- MCP
    def _rpc_result(request_id, result) -> JSONResponse:
        return JSONResponse({"jsonrpc": "2.0", "id": request_id, "result": result})

    def _rpc_error(request_id, code: int, message: str, data=None, status_code: int = 200) -> JSONResponse:
        err: dict = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": err}, status_code=status_code)

    @app.post("/mcp")
    def mcp_endpoint(request: Request, body: dict = Body(...)) -> JSONResponse:
        if body.get("jsonrpc") != "2.0" or "method" not in body:
            return _rpc_error(body.get("id"), -32600, "Invalid Request", status_code=400)
        request_id = body.get("id")
        method = body.get("method")
        params = body.get("params") or {}

        if method == "initialize":
            return _rpc_result(
                request_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": "enterprise-mcp-tool-agent",
                        "version": "1.0.0",
                        "description": "Internal ops/incident-response tool-calling agent (read-only tools + HITL action drafts)",
                    },
                },
            )
        if method in ("notifications/initialized", "initialized"):
            return _rpc_result(request_id, {})
        if method == "ping":
            return _rpc_result(request_id, {})
        if method == "tools/list":
            return _rpc_result(request_id, {"tools": orch.registry.list_tools()})
        if method == "tools/call":
            if not isinstance(params, dict) or not params.get("name"):
                return _rpc_error(request_id, -32602, "Invalid params: 'name' is required")
            name = str(params["name"])
            arguments = params.get("arguments") or {}
            result = orch.registry.call(name, arguments)
            payload = result.data if result.ok else (result.error or {"code": "error"})
            return _rpc_result(
                request_id,
                {
                    "content": [
                        {"type": "text", "text": json.dumps(payload, ensure_ascii=False)}
                    ],
                    "structuredContent": payload,
                    "isError": not result.ok,
                },
            )
        return _rpc_error(request_id, -32601, f"Method not found: {method}", status_code=404)

    return app


app = create_app()
