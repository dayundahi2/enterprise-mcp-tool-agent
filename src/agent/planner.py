"""로컬 결정론적 Tool-Calling 플래너.

질문 분석 결과와 지금까지의 관찰(Tool 결과)을 보고 다음 Tool 호출을 고른다.
- 읽기 전용 조회(search_runbook → get_service_metrics → query_incident_history)를 먼저 수행
- 지표 이상이 질문의 주제와 다른 런북을 가리키면 해당 런북으로 적응형 재검색
- 변경이 필요하면 마지막에 create_action_draft로 사람 승인용 초안만 생성
- 최대 스텝(기본 4)을 넘지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .analyzer import RUNBOOK_TOPIC_QUERIES, RUNBOOK_TITLES, QueryAnalysis
from .tool_registry import ToolResult

DEFAULT_ACTION_BY_RUNBOOK = {
    "RB-01": "scale_out",
    "RB-02": "enable_rate_limit",
    "RB-03": "rollback_deploy",
    "RB-04": "enable_rate_limit",
    "RB-05": "scale_out",
    "RB-06": "scale_out",
}


@dataclass
class Observation:
    step: int
    tool: str
    arguments: dict
    result: ToolResult


@dataclass
class PlanState:
    query: str
    analysis: QueryAnalysis
    observations: list[Observation] = field(default_factory=list)
    max_steps: int = 4

    def results(self, tool: str) -> list[ToolResult]:
        return [o.result for o in self.observations if o.tool == tool]

    def last(self, tool: str) -> ToolResult | None:
        res = self.results(tool)
        return res[-1] if res else None

    def has(self, tool: str) -> bool:
        return any(o.tool == tool for o in self.observations)

    def count(self, tool: str) -> int:
        return sum(1 for o in self.observations if o.tool == tool)

    def search_called_after_metrics(self) -> bool:
        last_metrics_step = None
        for o in self.observations:
            if o.tool == "get_service_metrics":
                last_metrics_step = o.step
        if last_metrics_step is None:
            return False
        return any(o.tool == "search_runbook" and o.step > last_metrics_step for o in self.observations)


def build_incident_keyword(analysis: QueryAnalysis, final_runbook_id: str | None) -> str:
    if analysis.is_history_only:
        return analysis.query[:200]
    topic_query = RUNBOOK_TOPIC_QUERIES.get(final_runbook_id or analysis.primary_topic or "")
    if topic_query:
        prefix = analysis.service or ""
        return f"{prefix} {topic_query}".strip()[:200]
    return analysis.query[:200]


class LocalPlanner:
    name = "local-deterministic"

    def next_call(self, state: PlanState) -> tuple[str, dict] | None:
        if len(state.observations) >= state.max_steps:
            return None
        a = state.analysis

        # 1) 절차/런북만 묻는 질문
        if a.is_runbook_only:
            if not state.has("search_runbook"):
                return ("search_runbook", {"query": a.query, "top_k": 3})
            return None

        # 2) 지표만 묻는 질문
        if a.is_metrics_only:
            if a.service and not state.has("get_service_metrics"):
                return ("get_service_metrics", {"service_name": a.service, "window": a.window})
            return None

        # 3) 과거 이력만 묻는 질문
        if a.is_history_only:
            if not state.has("query_incident_history"):
                return (
                    "query_incident_history",
                    {"keyword": build_incident_keyword(a, a.primary_topic), "top_k": 3},
                )
            return None

        # 4) 등록되지 않은 서비스(payment-api 등): 스키마 검증이 거부하도록 실제 조회를 시도
        if a.unknown_service and not a.service:
            if not state.observations:
                return ("get_service_metrics", {"service_name": a.unknown_service, "window": a.window})
            return None

        # 5) 서비스명이 없는 일반 질문
        if not a.service:
            if not state.has("search_runbook"):
                return ("search_runbook", {"query": a.query, "top_k": 3})
            search = state.last("search_runbook")
            if search and search.ok:
                d = search.data
                if (
                    d.get("top_runbook_id")
                    and d.get("top_score", 0.0) >= 0.70
                    and d.get("top_coverage", 0.0) >= 0.50
                    and not state.has("query_incident_history")
                    and len(state.observations) < state.max_steps
                ):
                    return (
                        "query_incident_history",
                        {"keyword": build_incident_keyword(a, d.get("top_runbook_id")), "top_k": 3},
                    )
            return None

        # 6) 서비스가 있는 질문
        # 6a) 주제가 명시되지 않은 경우: 지표 먼저 조회해 이상 신호를 확인
        if not a.topics:
            if not state.has("get_service_metrics"):
                return ("get_service_metrics", {"service_name": a.service, "window": a.window})
            metrics_res = state.last("get_service_metrics")
            if metrics_res is None or not metrics_res.ok:
                return None
            m = metrics_res.data
            anomalies = m.get("anomalies") or []
            if not anomalies:
                if a.wants_history and not state.has("query_incident_history"):
                    return (
                        "query_incident_history",
                        {"keyword": build_incident_keyword(a, None), "top_k": 3},
                    )
                return None
            suggested = m.get("suggested_runbook_id")
            if not state.has("search_runbook"):
                query = RUNBOOK_TOPIC_QUERIES.get(suggested or "", a.query)
                return ("search_runbook", {"query": query, "top_k": 3})
            final_rb = state.last("search_runbook").data.get("top_runbook_id") if state.last("search_runbook").ok else suggested
            need_history = not state.has("query_incident_history")
            reserve_for_action = 1 if (a.wants_action and not state.has("create_action_draft")) else 0
            if need_history and len(state.observations) < state.max_steps - reserve_for_action:
                return (
                    "query_incident_history",
                    {"keyword": build_incident_keyword(a, final_rb), "top_k": 3},
                )
            if a.wants_action and not state.has("create_action_draft"):
                return ("create_action_draft", self._draft_args(a, final_rb, m))
            return None

        # 6b) 주제가 명시된 진단/조치 질문: 런북 → 지표 → (필요 시 적응형 재검색) → 이력 → 초안
        if not state.has("search_runbook"):
            return ("search_runbook", {"query": a.query, "top_k": 3})
        if not state.has("get_service_metrics"):
            return ("get_service_metrics", {"service_name": a.service, "window": a.window})
        metrics_res = state.last("get_service_metrics")
        if metrics_res is None or not metrics_res.ok:
            return None
        m = metrics_res.data
        anomalies = m.get("anomalies") or []
        anomaly_rb = m.get("suggested_runbook_id")

        # 질문 주제와 지표가 가리키는 런북이 다르면 지표 기준으로 한 번 더 검색한다.
        search_res = state.last("search_runbook")
        current_rb = search_res.data.get("top_runbook_id") if search_res and search_res.ok else None
        if (
            anomaly_rb
            and anomaly_rb != current_rb
            and not state.search_called_after_metrics()
            and len(state.observations) < state.max_steps
        ):
            return ("search_runbook", {"query": RUNBOOK_TOPIC_QUERIES.get(anomaly_rb, a.query), "top_k": 3})

        if not anomalies:
            return None

        latest_search = state.last("search_runbook")
        final_rb = (
            latest_search.data.get("top_runbook_id")
            if latest_search and latest_search.ok
            else anomaly_rb or a.primary_topic
        )
        if final_rb is None:
            final_rb = anomaly_rb or a.primary_topic

        reserve_for_action = 1 if (a.wants_action and not state.has("create_action_draft")) else 0
        if (
            not state.has("query_incident_history")
            and len(state.observations) < state.max_steps - reserve_for_action
        ):
            return (
                "query_incident_history",
                {"keyword": build_incident_keyword(a, final_rb), "top_k": 3},
            )
        if a.wants_action and not state.has("create_action_draft") and len(state.observations) < state.max_steps:
            return ("create_action_draft", self._draft_args(a, final_rb, m))
        return None

    # ------------------------------------------------------------------ draft
    def _draft_args(self, a: QueryAnalysis, final_rb: str | None, metrics_data: dict) -> dict:
        action_type = a.action_type_hint or DEFAULT_ACTION_BY_RUNBOOK.get(final_rb or "", "escalate_oncall")
        target = a.service or ""
        if action_type == "scale_out" and (
            final_rb == "RB-05" or "redis" in a.normalized or "캐시" in a.normalized
        ):
            target = "redis-cache"
        reason = build_draft_reason(a, final_rb, metrics_data, action_type)
        return {"action_type": action_type, "target": target, "reason": reason}


def build_draft_reason(
    analysis: QueryAnalysis, final_rb: str | None, metrics_data: dict, action_type: str
) -> str:
    anomalies = metrics_data.get("anomalies") or []
    pieces = []
    seen = set()
    for severity in ("critical", "warning"):
        for a in anomalies:
            msg = a.get("message", "")
            if a.get("severity") == severity and msg not in seen:
                seen.add(msg)
                pieces.append(msg)
            if len(pieces) >= 3:
                break
        if len(pieces) >= 3:
            break
    if not pieces:
        pieces = [a.get("message", "") for a in anomalies[:3] if a.get("message")]
    detail = "; ".join(pieces) if pieces else f"{analysis.service} 상태 확인 요청"
    rb_title = RUNBOOK_TITLES.get(final_rb or "", "관련 런북")
    service = metrics_data.get("service_name") or analysis.service or "unknown"
    window = metrics_data.get("window") or analysis.window
    reason = f"{service} {window} 이상 신호({detail}) → {rb_title} 대응 ({action_type})"
    return reason[:300]
