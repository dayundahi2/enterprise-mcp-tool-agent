from src.agent.analyzer import analyze_query
from src.agent.planner import LocalPlanner, PlanState, build_incident_keyword
from src.agent.tool_registry import ToolRegistry
from src.agent.orchestrator import AgentOrchestrator
from src.config import Settings


def test_single_step_intents():
    assert analyze_query("DB 커넥션 풀 고갈 대응 절차 알려줘.").intent == "runbook_only"
    assert analyze_query("order-api 최근 15분 지표 보여줘.").intent == "metrics_only"
    assert analyze_query("order-api에서 과거에 있었던 커넥션 풀 장애 이력 알려줘.").intent == "history_only"
    assert analyze_query("order-api 최근 15분 지표 보여줘.").window == "15m"
    assert analyze_query("api-gateway 1시간 지표").window == "1h"
    assert analyze_query("api-gateway 최근 5분 지표").window == "5m"
    assert analyze_query("notification-worker 하루 지표").window == "24h"


def test_adaptive_research_when_metrics_reveal_different_runbook(orchestrator):
    resp = orchestrator.run("order-api 응답이 갑자기 느려졌어. 원인 확인해줘.")
    tools = [t["tool"] for t in resp["trace"]]
    assert tools == ["search_runbook", "get_service_metrics", "search_runbook", "query_incident_history"]
    assert resp["steps"] == 4
    # 첫 검색은 지연(RB-01)이지만 지표 이상이 커넥션 풀 고갈(RB-02)을 가리켜 재검색한다
    assert resp["trace"][0]["observation"]["top_runbook_id"] == "RB-01"
    assert resp["trace"][1]["observation"]["suggested_runbook_id"] == "RB-02"
    assert resp["trace"][2]["observation"]["top_runbook_id"] == "RB-02"
    cited_rb = {c["source_id"] for c in resp["citations"] if c["source_type"] == "runbook"}
    assert cited_rb == {"RB-02"}


def test_metrics_first_planning_for_topicless_action_query(orchestrator):
    resp = orchestrator.run("api-gateway 최근 5분 지표를 보고 바로 승인 요청할 대응 초안을 만들어줘.")
    tools = [t["tool"] for t in resp["trace"]]
    assert tools == ["get_service_metrics", "search_runbook", "query_incident_history", "create_action_draft"]
    assert resp["trace"][0]["arguments"] == {"service_name": "api-gateway", "window": "5m"}
    draft = resp["action_draft"]
    assert draft["action_type"] == "enable_rate_limit"
    assert draft["target"] == "api-gateway"
    assert draft["executed"] is False


def test_redis_scale_out_targets_redis_cache(orchestrator):
    resp = orchestrator.run("search-api 캐시 장애 지표 확인하고 Redis 용량 증설 초안까지 만들어줘.")
    assert resp["action_draft"]["action_type"] == "scale_out"
    assert resp["action_draft"]["target"] == "redis-cache"
    assert resp["action_draft"]["related_runbook"] == "RB-05"


def test_max_steps_budget_is_enforced(settings):
    settings.max_steps = 2
    orch = AgentOrchestrator(settings=settings)
    resp = orch.run("catalog-api 배포 후 에러율이 급증했어. 롤백 초안 만들어줘.")
    assert resp["steps"] <= 2
    # 스텝 예산이 부족하면 초안 대신 조사까지만 수행한다
    assert resp["action_draft"] is None
    assert resp["status"] == "answered"


def test_planner_stops_on_weak_evidence_without_service(settings):
    reg = ToolRegistry(settings)
    planner = LocalPlanner()
    a = analyze_query("GPU 클러스터 스케줄러가 느린데 원인과 조치 알려줘.")
    state = PlanState(query=a.query, analysis=a, max_steps=4)
    call1 = planner.next_call(state)
    assert call1[0] == "search_runbook"
    from src.agent.planner import Observation

    result = reg.call(*call1)
    state.observations.append(Observation(step=1, tool=call1[0], arguments=call1[1], result=result))
    assert planner.next_call(state) is None


def test_build_incident_keyword_appends_topic(orchestrator):
    a = analyze_query("api-gateway에서 429가 너무 많이 나오는데 원인이 뭐야?")
    kw = build_incident_keyword(a, "RB-04")
    assert "api-gateway" in kw and "429" in kw


def test_plan_never_exceeds_four_steps_default(orchestrator):
    for q in [
        "order-api 응답이 갑자기 느려졌어. 원인 확인해줘.",
        "catalog-api 배포 후 에러율이 급증했어. 롤백 초안 만들어줘.",
        "api-gateway 최근 5분 지표를 보고 바로 승인 요청할 대응 초안을 만들어줘.",
    ]:
        resp = orchestrator.run(q)
        assert resp["steps"] <= 4
