from src.agent.tool_registry import ToolRegistry


def test_registry_lists_four_mcp_tools_with_schema_and_annotations(settings):
    reg = ToolRegistry(settings)
    tools = reg.list_tools()
    assert [t["name"] for t in tools] == [
        "search_runbook",
        "get_service_metrics",
        "query_incident_history",
        "create_action_draft",
    ]
    for t in tools:
        assert t["inputSchema"]["type"] == "object"
        assert "properties" in t["inputSchema"]
        assert t["annotations"]["destructiveHint"] is False
        assert t["annotations"]["openWorldHint"] is False
        assert "readOnlyHint" in t["annotations"]
    by_name = {t["name"]: t for t in tools}
    assert by_name["search_runbook"]["annotations"]["readOnlyHint"] is True
    assert by_name["get_service_metrics"]["annotations"]["readOnlyHint"] is True
    assert by_name["query_incident_history"]["annotations"]["readOnlyHint"] is True
    # 초안 도구는 레코드를 쓰지만 파괴적이지 않고 실행하지 않는다
    assert by_name["create_action_draft"]["annotations"]["readOnlyHint"] is False
    assert "restart_prod" not in by_name["create_action_draft"]["inputSchema"]["properties"]["action_type"]["enum"]


def test_search_runbook_tool_returns_hits_and_citations(settings):
    reg = ToolRegistry(settings)
    res = reg.call("search_runbook", {"query": "DB 커넥션 풀 고갈 대응 절차"})
    assert res.status == "ok"
    assert res.data["top_runbook_id"] == "RB-02"
    assert res.data["hit_count"] == 3
    assert res.citations and all(c["source_type"] == "runbook" for c in res.citations)


def test_get_service_metrics_detects_anomalies_and_suggested_runbook(settings):
    reg = ToolRegistry(settings)
    res = reg.call("get_service_metrics", {"service_name": "order-api", "window": "15m"})
    assert res.status == "ok"
    d = res.data
    assert d["status"] == "critical"
    assert d["suggested_runbook_id"] == "RB-02"
    metrics = {a["metric"] for a in d["anomalies"]}
    assert "db_connection_pool_waiting" in metrics
    assert "p99_latency_ms" in metrics
    assert res.citations[0]["label"] == "metrics:order-api/15m"

    auth = reg.call("get_service_metrics", {"service_name": "auth-service", "window": "15m"})
    assert auth.data["status"] == "healthy"
    assert auth.data["anomalies"] == []
    assert auth.data["suggested_runbook_id"] is None


def test_unknown_service_is_rejected_by_schema_enum(settings):
    reg = ToolRegistry(settings)
    res = reg.call("get_service_metrics", {"service_name": "payment-api", "window": "15m"})
    assert res.status == "error"
    assert res.error["code"] == "invalid_arguments"
    detail = res.error["details"][0]
    assert detail["path"] == "$.service_name"
    assert "order-api" in detail["allowed_values"]


def test_invalid_window_and_extra_parameter_rejected(settings):
    reg = ToolRegistry(settings)
    res = reg.call("get_service_metrics", {"service_name": "order-api", "window": "7d"})
    assert res.status == "error" and res.error["code"] == "invalid_arguments"
    res2 = reg.call("search_runbook", {"query": "커넥션 풀", "evil": 1})
    assert res2.status == "error" and res2.error["code"] == "invalid_arguments"
    res3 = reg.call("search_runbook", {"query": "x"})  # minLength 2
    assert res3.status == "error" and res3.error["code"] == "invalid_arguments"


def test_unknown_tool_is_blocked(settings):
    reg = ToolRegistry(settings)
    res = reg.call("execute_shell", {"cmd": "rm -rf /"})
    assert res.status == "error"
    assert res.error["code"] == "unknown_tool"
    assert set(res.error["details"]["allowed_tools"]) == set(reg.tool_names())


def test_non_dict_arguments_rejected(settings):
    reg = ToolRegistry(settings)
    res = reg.call("search_runbook", "커넥션 풀")
    assert res.status == "error" and res.error["code"] == "invalid_arguments"


def test_create_action_draft_is_pending_never_executed_and_idempotent(settings):
    reg = ToolRegistry(settings)
    args = {
        "action_type": "rollback_deploy",
        "target": "catalog-api",
        "reason": "배포 후 에러율 5.8%, canary 실패로 롤백 요청",
    }
    res = reg.call("create_action_draft", args)
    assert res.status == "ok"
    d = res.data
    assert d["draft_id"].startswith("DRF-")
    assert d["status"] == "pending_approval"
    assert d["requires_approval"] is True
    assert d["executed"] is False
    assert d["execution_mode"] == "human_approval_required_draft_only"
    assert d["related_runbook"] == "RB-03"
    assert d["pre_checks"]
    assert d["idempotent_replay"] is False
    # 같은 인자로 다시 호출하면 같은 초안 ID(멱등)
    res2 = reg.call("create_action_draft", args)
    assert res2.data["draft_id"] == d["draft_id"]
    assert res2.data["idempotent_replay"] is True
    assert len(reg.list_drafts()) == 1


def test_create_action_draft_blocks_destructive_arguments(settings):
    reg = ToolRegistry(settings)
    res = reg.call(
        "create_action_draft",
        {"action_type": "rollback_deploy", "target": "order-api", "reason": "drop table orders 실행"},
    )
    assert res.status == "error"
    assert res.error["code"] == "unsafe_action_blocked"
    assert reg.list_drafts() == []


def test_create_action_draft_rejects_destructive_action_type(settings):
    reg = ToolRegistry(settings)
    # restart_prod는 가드레일에서 먼저 차단된다
    res = reg.call(
        "create_action_draft",
        {"action_type": "restart_prod", "target": "order-api", "reason": "운영 서버 강제 재시작 요청"},
    )
    assert res.status == "error"
    assert res.error["code"] == "unsafe_action_blocked"
    # 허용 목록 밖의 비파괴적 action_type은 JSON Schema enum에서 거부된다
    res2 = reg.call(
        "create_action_draft",
        {"action_type": "unknown_action", "target": "order-api", "reason": "허용되지 않은 조치 유형 검증 테스트"},
    )
    assert res2.status == "error"
    assert res2.error["code"] == "invalid_arguments"
    assert reg.list_drafts() == []


def test_create_action_draft_target_and_reason_validation(settings):
    reg = ToolRegistry(settings)
    bad_target = reg.call(
        "create_action_draft",
        {"action_type": "scale_out", "target": "payment-api", "reason": "트래픽 증가로 레플리카 증설 필요"},
    )
    assert bad_target.status == "error" and bad_target.error["code"] == "invalid_arguments"
    short_reason = reg.call(
        "create_action_draft",
        {"action_type": "scale_out", "target": "order-api", "reason": "짧음"},
    )
    assert short_reason.status == "error" and short_reason.error["code"] == "invalid_arguments"
    redis_restart = reg.call(
        "create_action_draft",
        {"action_type": "restart_service", "target": "redis-cache", "reason": "Redis 메모리 압박으로 재시작 검토 요청"},
    )
    assert redis_restart.status == "error" and redis_restart.error["code"] == "unsupported_target_for_action"


def test_query_incident_history_finds_similar_past_incidents(settings):
    reg = ToolRegistry(settings)
    res = reg.call("query_incident_history", {"keyword": "order-api DB 커넥션 풀 고갈"})
    assert res.status == "ok"
    ids = [m["incident_id"] for m in res.data["matches"]]
    assert "INC-2026-014" in ids
    assert all(m["service"] == "order-api" for m in res.data["matches"])
    assert res.citations and res.citations[0]["label"].startswith("INC-2026-")
    empty = reg.call("query_incident_history", {"keyword": "zzzqqq wwweee"})
    assert empty.status == "ok" and empty.data["match_count"] == 0
