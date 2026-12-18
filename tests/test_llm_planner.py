import json

from src.agent.analyzer import analyze_query
from src.agent.llm_planner import HybridLLMPlanner
from src.agent.planner import PlanState
from src.agent.tool_registry import ToolRegistry
from src.config import Settings


class FakeClient:
    def __init__(self, response=None, exc=None):
        self.response = response
        self.exc = exc
        self.calls = []

    def chat(self, messages):
        self.calls.append(messages)
        if self.exc:
            raise self.exc
        return self.response


def _state(query: str) -> PlanState:
    a = analyze_query(query)
    return PlanState(query=a.query, analysis=a, max_steps=4)


def test_resolved_planner_falls_back_to_local_without_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    s = Settings.from_env()
    s.llm_provider = "auto"
    s.openai_api_key = ""
    assert s.resolved_planner == "local-deterministic"
    s.openai_api_key = "sk-test"
    assert s.resolved_planner == "openai-compatible"
    s.llm_provider = "local"
    assert s.resolved_planner == "local-deterministic"
    s.llm_provider = "openai"
    s.openai_api_key = ""
    assert s.resolved_planner == "local-deterministic"


def test_hybrid_planner_uses_valid_llm_tool_call(settings):
    reg = ToolRegistry(settings)
    client = FakeClient(
        response=json.dumps(
            {"tool": "get_service_metrics", "arguments": {"service_name": "order-api", "window": "15m"}}
        )
    )
    planner = HybridLLMPlanner(reg, client=client)
    state = _state("order-api 응답이 갑자기 느려졌어. 원인 확인해줘.")
    call = planner.next_call(state)
    assert call == ("get_service_metrics", {"service_name": "order-api", "window": "15m"})
    assert planner.last_used_llm is True
    assert len(client.calls) == 1
    assert "Registered tools" in client.calls[0][0]["content"]


def test_hybrid_planner_falls_back_on_invalid_json(settings):
    reg = ToolRegistry(settings)
    planner = HybridLLMPlanner(reg, client=FakeClient(response="not json at all"))
    state = _state("order-api 응답이 갑자기 느려졌어. 원인 확인해줘.")
    call = planner.next_call(state)
    # 로컬 플래너의 첫 스텝(search_runbook)으로 폴백
    assert call[0] == "search_runbook"
    assert planner.last_used_llm is False
    assert planner.fallback_count == 1


def test_hybrid_planner_falls_back_on_unknown_tool_or_schema_error_or_destructive_args(settings):
    reg = ToolRegistry(settings)
    query = "order-api 응답이 갑자기 느려졌어. 원인 확인해줘."
    bad_suggestions = [
        json.dumps({"tool": "execute_shell", "arguments": {"cmd": "ls"}}),
        json.dumps({"tool": "get_service_metrics", "arguments": {"service_name": "payment-api"}}),
        json.dumps({"tool": "get_service_metrics", "arguments": {"service_name": "order-api", "evil": 1}}),
        json.dumps(
            {
                "tool": "create_action_draft",
                "arguments": {"action_type": "rollback_deploy", "target": "order-api", "reason": "drop table now"},
            }
        ),
    ]
    for suggestion in bad_suggestions:
        planner = HybridLLMPlanner(reg, client=FakeClient(response=suggestion))
        call = planner.next_call(_state(query))
        assert call[0] == "search_runbook", suggestion
        assert planner.last_used_llm is False
        assert planner.fallback_count == 1


def test_hybrid_planner_falls_back_on_client_error_or_final(settings):
    reg = ToolRegistry(settings)
    query = "order-api 응답이 갑자기 느려졌어. 원인 확인해줘."

    failing = HybridLLMPlanner(reg, client=FakeClient(exc=RuntimeError("network down")))
    call = failing.next_call(_state(query))
    assert call[0] == "search_runbook" and failing.last_used_llm is False

    final = HybridLLMPlanner(reg, client=FakeClient(response='{"final": true}'))
    assert final.next_call(_state(query)) is None
    assert final.last_used_llm is True


def test_hybrid_planner_without_client_is_pure_local(settings):
    reg = ToolRegistry(settings)
    planner = HybridLLMPlanner(reg, client=None)
    call = planner.next_call(_state("order-api 최근 15분 지표 보여줘."))
    assert call[0] == "get_service_metrics"
    assert planner.last_used_llm is False
