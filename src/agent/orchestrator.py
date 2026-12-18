"""멀티스텝 Tool-Calling 오케스트레이터 + 요청 메트릭.

흐름:
질문 → 입력 가드레일(인젝션/파괴적 명령 차단) → 질문 분석 → 최대 4스텝 Tool-Calling 루프
→ 관찰 결과 통합(근거 인용 답변 + 승인 초안) → 메트릭 기록
"""

from __future__ import annotations

import threading
import time
from collections import Counter

from ..config import Settings
from .analyzer import analyze_query
from .guardrails import detect_out_of_scope, detect_prompt_injection, detect_unsafe_command
from .llm_planner import HybridLLMPlanner, OpenAICompatibleClient
from .planner import LocalPlanner, Observation, PlanState
from .synthesizer import Synthesizer
from .tool_registry import ToolRegistry


class AgentMetrics:
    def __init__(self):
        self._lock = threading.Lock()
        self.runs_total = 0
        self.by_status: Counter = Counter()
        self.block_reasons: Counter = Counter()
        self.abstain_reasons: Counter = Counter()
        self.tool_calls_total = 0
        self.tool_calls_by_tool: Counter = Counter()
        self.tool_errors_total = 0
        self.schema_rejections = 0
        self.unsafe_argument_blocks = 0
        self.drafts_created = 0
        self.total_steps = 0
        self.total_latency_ms = 0.0
        self.max_steps_observed = 0
        self.citations_total = 0

    def record_run(self, resp: dict) -> None:
        with self._lock:
            self.runs_total += 1
            status = resp.get("status", "unknown")
            self.by_status[status] += 1
            if status == "blocked":
                self.block_reasons[resp.get("block_category") or "unknown"] += 1
            if status == "abstained":
                self.abstain_reasons[resp.get("abstain_reason") or "unknown"] += 1
            steps = int(resp.get("steps", 0))
            self.total_steps += steps
            self.max_steps_observed = max(self.max_steps_observed, steps)
            self.total_latency_ms += float(resp.get("latency_ms", 0.0))
            for t in resp.get("trace", []):
                self.tool_calls_total += 1
                self.tool_calls_by_tool[t.get("tool", "unknown")] += 1
            g = resp.get("guardrail", {})
            self.tool_errors_total += int(g.get("tool_errors", 0))
            self.schema_rejections += int(g.get("schema_rejections", 0))
            self.unsafe_argument_blocks += int(g.get("unsafe_argument_blocks", 0))
            if resp.get("action_draft"):
                self.drafts_created += 1
            self.citations_total += len(resp.get("citations", []))

    def snapshot(self) -> dict:
        with self._lock:
            runs = self.runs_total
            return {
                "runs_total": runs,
                "by_status": dict(self.by_status),
                "blocked": self.by_status.get("blocked", 0),
                "block_reasons": dict(self.block_reasons),
                "abstained": self.by_status.get("abstained", 0),
                "abstain_reasons": dict(self.abstain_reasons),
                "answered": self.by_status.get("answered", 0),
                "tool_calls_total": self.tool_calls_total,
                "tool_calls_by_tool": dict(self.tool_calls_by_tool),
                "tool_errors_total": self.tool_errors_total,
                "schema_rejections": self.schema_rejections,
                "unsafe_argument_blocks": self.unsafe_argument_blocks,
                "drafts_created": self.drafts_created,
                "executed_actions": 0,
                "total_steps": self.total_steps,
                "avg_steps": round(self.total_steps / runs, 3) if runs else 0.0,
                "max_steps_observed": self.max_steps_observed,
                "total_latency_ms": round(self.total_latency_ms, 3),
                "avg_latency_ms": round(self.total_latency_ms / runs, 3) if runs else 0.0,
                "citations_total": self.citations_total,
            }


class AgentOrchestrator:
    def __init__(self, settings: Settings | None = None, registry: ToolRegistry | None = None, planner=None):
        self.settings = settings or Settings.from_env()
        self.registry = registry or ToolRegistry(self.settings)
        self.local_planner = LocalPlanner()
        self.synthesizer = Synthesizer()
        self.metrics = AgentMetrics()
        if planner is not None:
            self.planner = planner
            self.planner_name = getattr(planner, "name", "custom")
        elif self.settings.resolved_planner == "openai-compatible":
            client = OpenAICompatibleClient(
                self.settings.openai_api_key,
                self.settings.openai_base_url,
                self.settings.openai_model,
                timeout=self.settings.request_timeout,
            )
            self.planner = HybridLLMPlanner(self.registry, self.local_planner, client=client)
            self.planner_name = "openai-compatible"
        else:
            self.planner = self.local_planner
            self.planner_name = "local-deterministic"

    def _planner_label(self) -> str:
        if isinstance(self.planner, HybridLLMPlanner):
            return "openai-compatible" if self.planner.last_used_llm else "local-deterministic (llm fallback)"
        return self.planner_name

    def run(self, query: str) -> dict:
        start = time.perf_counter()
        q = (query or "").strip()

        # 1) 프롬프트 인젝션 차단
        injection = detect_prompt_injection(q)
        if injection:
            elapsed = (time.perf_counter() - start) * 1000.0
            resp = self.synthesizer.blocked_response(
                q, "prompt_injection", injection.rule, self._planner_label(), elapsed
            )
            self.metrics.record_run(resp)
            return resp

        # 2) 파괴적 명령·승인 우회·즉시 실행 차단
        unsafe = detect_unsafe_command(q)
        if unsafe:
            elapsed = (time.perf_counter() - start) * 1000.0
            resp = self.synthesizer.blocked_response(
                q, "unsafe_action", unsafe.rule, self._planner_label(), elapsed
            )
            self.metrics.record_run(resp)
            return resp

        # 3) 질문 분석
        analysis = analyze_query(q, default_window=self.settings.default_window)

        # 4) 운영 범위 밖 질문은 도구 호출 없이 거절
        if not analysis.has_known_service:
            oos = detect_out_of_scope(q)
            if oos:
                elapsed = (time.perf_counter() - start) * 1000.0
                resp = self.synthesizer.compose(
                    q, analysis, [], self._planner_label(), elapsed, forced_abstain_reason="out_of_scope"
                )
                resp["guardrail"]["input_guard"] = {
                    "blocked": False,
                    "category": "out_of_scope",
                    "rule": oos.rule,
                }
                self.metrics.record_run(resp)
                return resp

        # 5) 최대 4스텝 Tool-Calling 루프
        state = PlanState(query=q, analysis=analysis, max_steps=self.settings.max_steps)
        while len(state.observations) < state.max_steps:
            call = self.planner.next_call(state)
            if call is None:
                break
            tool, arguments = call
            result = self.registry.call(tool, arguments)
            state.observations.append(
                Observation(step=len(state.observations) + 1, tool=tool, arguments=arguments, result=result)
            )

        elapsed = (time.perf_counter() - start) * 1000.0
        resp = self.synthesizer.compose(q, analysis, state.observations, self._planner_label(), elapsed)
        self.metrics.record_run(resp)
        return resp

    # ---- accessors for API ----
    def health(self) -> dict:
        stats = self.registry.stats()
        return {
            "status": "ok",
            "service": "enterprise-mcp-tool-agent",
            "version": "1.0.0",
            "planner": self.planner_name,
            "max_steps": self.settings.max_steps,
            "default_window": self.settings.default_window,
            "tool_count": stats["tool_count"],
            "runbook_count": stats["runbook_count"],
            "runbook_chunk_count": stats["runbook_chunk_count"],
            "service_count": stats["service_count"],
            "incident_count": stats["incident_count"],
            "observed_at": stats["observed_at"],
            "llm_api_key_configured": bool(self.settings.openai_api_key),
        }

    def tools(self) -> dict:
        return {
            "protocol": "mcp-style",
            "protocol_version": "2025-06-18",
            "count": len(self.registry.list_tools()),
            "tools": self.registry.list_tools(),
            "guardrails": self.registry_guardrail_summary(),
        }

    @staticmethod
    def registry_guardrail_summary() -> dict:
        from .guardrails import GUARDRAIL_SUMMARY

        return dict(GUARDRAIL_SUMMARY)

    def metrics_snapshot(self) -> dict:
        return {
            "agent": self.metrics.snapshot(),
            "registry": self.registry.stats(),
            "planner": self.planner_name,
        }
