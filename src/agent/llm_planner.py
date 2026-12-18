"""선택적 OpenAI 호환 LLM 플래너.

- 기본은 API 키 없이 동작하는 로컬 결정론적 플래너(`planner.LocalPlanner`)다.
- `LLM_PROVIDER=openai`(또는 auto + OPENAI_API_KEY)일 때만 이 모듈이 다음 Tool 호출을 제안한다.
- LLM이 레지스트리에 없는 도구·스키마 위반 인자·파괴적 인자를 제안하거나 호출/파싱이 실패하면
  로컬 플래너의 결정으로 즉시 폴백한다. 모든 Tool 호출은 여전히 ToolRegistry의 JSON Schema와
  가드레일을 통과해야 하며, 답변 합성과 인용 검증은 로컬 Synthesizer가 담당한다.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from . import guardrails
from .planner import LocalPlanner, PlanState
from .schema_validator import validate as validate_json_schema


class LLMClientError(Exception):
    pass


class OpenAICompatibleClient:
    def __init__(self, api_key: str, base_url: str, model: str, timeout: int = 30):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def chat(self, messages: list[dict]) -> str:
        payload = {"model": self.model, "messages": messages, "temperature": 0}
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise LLMClientError(str(exc)) from exc
        try:
            return body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMClientError("unexpected LLM response shape") from exc


def _parse_json_object(text: str) -> dict:
    if not isinstance(text, str):
        raise ValueError("empty response")
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in response")
    obj = json.loads(text[start : end + 1])
    if not isinstance(obj, dict):
        raise ValueError("JSON is not an object")
    return obj


class HybridLLMPlanner:
    name = "openai-compatible"

    def __init__(self, registry, local_planner: LocalPlanner | None = None, client=None, max_obs_chars: int = 3000):
        self.registry = registry
        self.local_planner = local_planner or LocalPlanner()
        self.client = client
        self.max_obs_chars = max_obs_chars
        self.last_used_llm = False
        self.fallback_count = 0

    def _system_prompt(self) -> str:
        tools = json.dumps(self.registry.list_tools(), ensure_ascii=False)
        return (
            "You are an SRE operations tool-calling planner. Choose the SINGLE next tool call needed to answer the user.\n"
            "Rules:\n"
            "- Only use tools registered below; arguments MUST follow each tool's inputSchema exactly.\n"
            "- Never call destructive tools or put destructive commands (delete/drop/truncate/restart_prod) in arguments.\n"
            "- Read-only investigation comes first (search_runbook, get_service_metrics, query_incident_history).\n"
            "- Changes/rollbacks/notifications are never executed; only create_action_draft (human approval draft) is allowed.\n"
            "- If enough evidence is collected or no further tool is needed, return {\"final\": true}.\n"
            "- Reply with ONLY a JSON object: {\"tool\": <name>, \"arguments\": {...}} or {\"final\": true}.\n\n"
            f"Registered tools (MCP style):\n{tools}"
        )

    def _user_prompt(self, state: PlanState) -> str:
        a = state.analysis
        lines = [
            f"User query: {state.query}",
            f"Analysis: service={a.service}, unknown_service={a.unknown_service}, topics={a.topics}, "
            f"window={a.window}, wants_history={a.wants_history}, wants_action={a.wants_action}, intent={a.intent}",
            f"Steps used: {len(state.observations)} / max {state.max_steps}",
            "Observations so far:",
        ]
        for o in state.observations:
            r = o.result
            if r.ok:
                d = r.data
                if o.tool == "search_runbook":
                    excerpt = f"top={d.get('top_runbook_id')} score={d.get('top_score')} coverage={d.get('top_coverage')}"
                elif o.tool == "get_service_metrics":
                    excerpt = (
                        f"{d.get('service_name')}/{d.get('window')} status={d.get('status')} "
                        f"anomalies={[x.get('metric') for x in d.get('anomalies', [])]} "
                        f"suggested={d.get('suggested_runbook_id')}"
                    )
                elif o.tool == "query_incident_history":
                    excerpt = f"matches={[m.get('incident_id') for m in d.get('matches', [])]}"
                elif o.tool == "create_action_draft":
                    excerpt = f"{d.get('draft_id')} {d.get('action_type')} -> {d.get('target')} pending_approval"
                else:
                    excerpt = "ok"
            else:
                excerpt = f"error {r.error_code}: {(r.error or {}).get('message')}"
            lines.append(f"- step {o.step}: {o.tool}({json.dumps(o.arguments, ensure_ascii=False)}) -> {o.status}: {excerpt}")
        text = "\n".join(lines)
        return text[: self.max_obs_chars]

    def _ask(self, state: PlanState) -> dict:
        messages = [
            {"role": "system", "content": self._system_prompt()},
            {"role": "user", "content": self._user_prompt(state)},
        ]
        raw = self.client.chat(messages)
        return _parse_json_object(raw)

    def next_call(self, state: PlanState) -> tuple[str, dict] | None:
        self.last_used_llm = False
        candidate = self.local_planner.next_call(state)
        if self.client is None:
            return candidate
        try:
            suggestion = self._ask(state)
        except Exception:
            self.fallback_count += 1
            return candidate

        if suggestion.get("final") is True:
            self.last_used_llm = True
            return None

        tool = suggestion.get("tool")
        arguments = suggestion.get("arguments", {})
        if not isinstance(tool, str) or tool not in self.registry.tool_names():
            self.fallback_count += 1
            return candidate
        if not isinstance(arguments, dict):
            self.fallback_count += 1
            return candidate
        spec = self.registry.get_tool(tool)
        errors = validate_json_schema(arguments, spec.input_schema)
        if errors or guardrails.detect_destructive_arguments(arguments):
            self.fallback_count += 1
            return candidate
        self.last_used_llm = True
        return (tool, arguments)
