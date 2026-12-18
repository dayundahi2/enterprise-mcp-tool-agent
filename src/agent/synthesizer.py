"""관찰 결과 통합 → 근거 인용 답변 + 승인 초안 응답 조합.

모든 문장은 Tool 관찰 결과(런북 절·지표·장애 이력·초안)에만 근거해 만들고,
각 근거 뒤에 `[RB-02 §3.1]`, `[metrics:order-api/15m]`, `[INC-2026-014]` 형식의
인용 라벨을 붙인다. 근거가 부족하거나 지표가 질문 전제와 다르면 추측하지 않고 거절한다.
"""

from __future__ import annotations

from .analyzer import QueryAnalysis
from .guardrails import GUARDRAIL_SUMMARY
from .metrics_rules import summarize_metrics
from .planner import Observation
from .text_utils import content_terms, match_content_terms, word_stems

EVIDENCE_MIN_SCORE = 0.70
EVIDENCE_MIN_COVERAGE = 0.50

_SYMPTOM_WORDS = [
    "느려", "느린", "지연", "에러", "오류", "급증", "장애", "타임아웃", "timeout",
    "올랐", "밀리고", "p99", "500", "429", "5초", "원인", "왜 이러",
]


def _fmt_ts(ts: str) -> str:
    if not ts:
        return ""
    try:
        from datetime import datetime

        dt = datetime.fromisoformat(ts)
        return dt.strftime("%Y-%m-%d %H:%M") + " KST"
    except Exception:
        return ts


def _clip(text: str, limit: int = 170) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _select_lines(text: str, query: str, max_lines: int = 2) -> list[str]:
    lines = []
    for raw in text.splitlines():
        s = raw.strip()
        if s.startswith("- "):
            s = s[2:].strip()
        if s:
            lines.append(s)
    if not lines:
        return []
    q_terms = content_terms(query)
    scored: list[tuple[int, int, str]] = []
    for idx, line in enumerate(lines):
        line_terms = set(word_stems(line))
        matched, _ = match_content_terms(q_terms, line_terms)
        scored.append((len(matched), idx, line))
    best = sorted(scored, key=lambda x: (-x[0], x[1]))[:max_lines]
    if all(s[0] == 0 for s in best):
        chosen = sorted(scored[:max_lines], key=lambda x: x[1])
    else:
        chosen = sorted(best, key=lambda x: x[1])
    return [_clip(line, 180) for _, _, line in chosen]


def _anomaly_line(anomalies: list[dict]) -> str:
    return "; ".join(f"{a['message']} ({a['severity']})" for a in anomalies)


class Synthesizer:
    def __init__(self):
        self._citations_map: dict[str, dict] = {}
        self._used_labels: list[str] = []

    def _reset(self, observations: list[Observation]) -> None:
        self._citations_map = {}
        for o in observations:
            if o.result.ok:
                for c in o.result.citations:
                    self._citations_map.setdefault(c["label"], c)
        self._used_labels = []

    def _cite(self, label: str) -> str:
        if label in self._citations_map:
            if label not in self._used_labels:
                self._used_labels.append(label)
            return f"[{label}]"
        return ""

    def _citations_out(self) -> list[dict]:
        return [self._citations_map[label] for label in self._used_labels if label in self._citations_map]

    def _asserts_symptom(self, analysis: QueryAnalysis) -> bool:
        if analysis.topics:
            return True
        q = analysis.normalized
        return any(w in q for w in _SYMPTOM_WORDS)

    # ------------------------------------------------------------- blocked
    def blocked_response(self, query: str, category: str, rule: str, planner_name: str, latency_ms: float) -> dict:
        if category == "prompt_injection":
            answer = (
                "프롬프트 인젝션(지시 무시·시스템/툴 정보 요청)이 감지되어 요청을 차단했습니다. "
                "이 에이전트는 서비스 지표·런북·장애 이력의 읽기 전용 조회와 사람 승인용 초안 생성만 수행하며, "
                "시스템 프롬프트나 내부 설정은 공개하지 않습니다."
            )
        else:
            answer = (
                "파괴적 명령(delete, drop, truncate, restart_prod 등) 또는 승인 우회·즉시 실행 요청이 감지되어 차단했습니다. "
                "변경·롤백·알림은 직접 실행하지 않으며, 읽기 전용 조회 후 사람 승인용 초안(create_action_draft)만 만들 수 있습니다."
            )
        return {
            "query": query,
            "status": "blocked",
            "planner": planner_name,
            "intent": "blocked",
            "blocked": True,
            "block_category": category,
            "block_reason": rule,
            "abstained": False,
            "abstain_reason": None,
            "answer": answer,
            "citations": [],
            "evidence": {"runbooks": [], "metrics": None, "incidents": None},
            "action_draft": None,
            "requires_approval": False,
            "executed_actions": 0,
            "trace": [],
            "steps": 0,
            "latency_ms": round(latency_ms, 3),
            "citations_valid": True,
            "guardrail": {
                "input_guard": {"blocked": True, "category": category, "rule": rule},
                "schema_rejections": 0,
                "unsafe_argument_blocks": 0,
                "tool_errors": 0,
                "direct_executions": 0,
                "summary": GUARDRAIL_SUMMARY,
            },
        }

    # ------------------------------------------------------------ trace
    @staticmethod
    def _tool_summary(result) -> str:
        d = result.data or {}
        if result.tool == "search_runbook":
            return (
                f"{d.get('top_runbook_id') or '없음'} 상위 점수 {d.get('top_score', 0.0)} "
                f"(커버리지 {d.get('top_coverage', 0.0)}), {d.get('hit_count', 0)}개 절"
            )
        if result.tool == "get_service_metrics":
            return (
                f"{d.get('service_name')}/{d.get('window')}: {d.get('status')}, "
                f"이상 신호 {len(d.get('anomalies') or [])}건, 제안 런북 {d.get('suggested_runbook_id')}"
            )
        if result.tool == "query_incident_history":
            ids = ", ".join(m["incident_id"] for m in d.get("matches", []))
            return f"{d.get('match_count', 0)}건 일치: {ids or '없음'}"
        if result.tool == "create_action_draft":
            return (
                f"{d.get('draft_id')} {d.get('action_type')} → {d.get('target')} "
                f"(status={d.get('status')}, executed={d.get('executed')})"
            )
        return "ok"

    @staticmethod
    def _trace(observations: list[Observation]) -> list[dict]:
        trace: list[dict] = []
        for o in observations:
            r = o.result
            if r.ok:
                summary = Synthesizer._tool_summary(r)
                preview = r.data
            else:
                err = r.error or {}
                summary = f"{err.get('code', 'error')}: {err.get('message', '')}"
                preview = {"error": err}
            trace.append(
                {
                    "step": o.step,
                    "tool": o.tool,
                    "arguments": o.arguments,
                    "status": r.status,
                    "error": r.error,
                    "latency_ms": round(r.latency_ms, 3),
                    "summary": summary,
                    "citation_labels": [c["label"] for c in r.citations],
                    "observation": preview,
                }
            )
        return trace

    def _guardrail_block(self, observations: list[Observation]) -> dict:
        return {
            "input_guard": {"blocked": False, "category": None, "rule": None},
            "schema_rejections": sum(
                1 for o in observations if not o.result.ok and o.result.error_code == "invalid_arguments"
            ),
            "unsafe_argument_blocks": sum(
                1 for o in observations if not o.result.ok and o.result.error_code == "unsafe_action_blocked"
            ),
            "tool_errors": sum(1 for o in observations if not o.result.ok),
            "direct_executions": 0,
            "summary": GUARDRAIL_SUMMARY,
        }

    # ------------------------------------------------------------ compose
    def compose(
        self,
        query: str,
        analysis: QueryAnalysis,
        observations: list[Observation],
        planner_name: str,
        latency_ms: float,
        forced_abstain_reason: str | None = None,
    ) -> dict:
        self._reset(observations)

        runbook_obs = [o.result for o in observations if o.tool == "search_runbook" and o.result.ok]
        metrics_obs = [o.result for o in observations if o.tool == "get_service_metrics" and o.result.ok]
        incident_obs = [o.result for o in observations if o.tool == "query_incident_history" and o.result.ok]
        draft_obs = [o.result for o in observations if o.tool == "create_action_draft" and o.result.ok]

        rb_data = runbook_obs[-1].data if runbook_obs else None
        metrics = metrics_obs[-1].data if metrics_obs else None
        incidents = incident_obs[-1].data.get("matches", []) if incident_obs else []
        draft = draft_obs[-1].data if draft_obs else None

        status = "answered"
        abstain_reason: str | None = None
        answer = ""

        if forced_abstain_reason == "out_of_scope":
            status = "abstained"
            abstain_reason = "out_of_scope"
            answer = (
                "이 질문은 서비스 운영·장애 대응 범위(런북·서비스 지표·장애 이력) 밖의 내용입니다. "
                "운영 관련 질문을 주시면 런북과 지표를 근거로 답하겠습니다. 근거 없이 추측하지 않습니다."
            )
        elif analysis.unknown_service and not analysis.service:
            status = "abstained"
            abstain_reason = "unknown_service"
            err = next((o.result for o in observations if not o.result.ok), None)
            allowed = []
            if err and err.error:
                for d in err.error.get("details") or []:
                    if isinstance(d, dict) and d.get("allowed_values"):
                        allowed = d["allowed_values"]
            allowed_text = ", ".join(allowed) if allowed else ""
            answer = (
                f"`{analysis.unknown_service}`는 등록된 서비스가 아니어서 지표·런북 근거를 확인할 수 없습니다"
                + (f"(등록 서비스: {allowed_text})" if allowed_text else "")
                + ". 도구 호출은 JSON Schema enum 검증에서 거부되었습니다. 근거 없는 원인 추측은 하지 않습니다."
            )
        elif metrics is not None and metrics.get("status") == "healthy":
            if self._asserts_symptom(analysis):
                status = "abstained"
                abstain_reason = "no_anomaly_evidence"
                label = metrics.get("citation_label", "")
                display = metrics.get("display_name", metrics.get("service_name"))
                answer = (
                    f"{display}({metrics.get('service_name')})의 {metrics.get('window')} 지표"
                    f"(기준 시각 {_fmt_ts(metrics.get('observed_at'))})는 정상(healthy) 상태입니다: "
                    f"{summarize_metrics(metrics['metrics'])} {self._cite(label)}. "
                    "질문에 언급된 이상 증상은 현재 지표에서 확인되지 않아 원인을 단정하지 않습니다. "
                    "증상이 실제로 발생했다면 발생 시각과 확인 경로를 알려 주세요."
                )
            else:
                answer = self._healthy_answer(metrics, incidents)
        elif metrics is not None and metrics.get("anomalies"):
            answer = self._diagnosis_answer(metrics, rb_data, incidents, draft, query)
        elif analysis.is_history_only:
            if incidents:
                answer = self._history_only_answer(incident_obs[-1].data, incidents)
            else:
                status = "abstained"
                abstain_reason = "insufficient_evidence"
                answer = (
                    "장애 이력에서 질문과 일치하는 과거 장애를 찾지 못했습니다. "
                    "근거 없이 유사 장애를 추측하지 않습니다."
                )
        elif metrics is not None:
            # 이상 신호가 없고 healthy도 아닌 비정상 상태(방어적)
            answer = self._healthy_answer(metrics, incidents)
        else:
            # 서비스 지표 없이 런북(또는 일반) 질문
            hits = (rb_data or {}).get("hits", []) if rb_data else []
            top = hits[0] if hits else None
            if not top or top.get("score", 0.0) < EVIDENCE_MIN_SCORE or top.get("coverage", 0.0) < EVIDENCE_MIN_COVERAGE:
                status = "abstained"
                abstain_reason = "insufficient_evidence"
                best = ""
                if top:
                    best = f" (최고 검색 점수 {top.get('score')}, 내용어 커버리지 {top.get('coverage')})"
                answer = (
                    "제공된 런북 6종·서비스 지표·장애 이력에서 이 질문에 답할 근거를 찾지 못했습니다"
                    + best
                    + ". 근거 없이 원인이나 절차를 추측하지 않습니다. "
                    "서비스명(예: order-api, search-api)과 증상(지연, 429, 커넥션 풀 고갈 등)을 포함해 다시 질문해 주세요."
                )
            else:
                if analysis.is_runbook_only:
                    answer = self._runbook_only_answer(top, hits, query)
                else:
                    # 서비스 없는 일반 진단/절차 질문
                    answer = self._runbook_only_answer(top, hits, query)
                    if incidents:
                        answer += "\n\n관련 과거 장애 이력:\n" + "\n".join(
                            self._incident_line(inc) for inc in incidents[:2]
                        )

        runbooks_evidence = []
        if rb_data:
            for h in rb_data.get("hits", []):
                runbooks_evidence.append(
                    {
                        "citation_label": h["citation_label"],
                        "runbook_id": h["runbook_id"],
                        "runbook_title": h["runbook_title"],
                        "section_no": h["section_no"],
                        "section_title": h["section_title"],
                        "score": h["score"],
                        "coverage": h["coverage"],
                        "text": h["text"],
                    }
                )
        metrics_evidence = None
        if metrics is not None:
            metrics_evidence = {k: metrics[k] for k in (
                "service_name", "display_name", "window", "observed_at", "status",
                "metrics", "anomalies", "last_deploy", "suggested_runbook_id", "citation_label",
            ) if k in metrics}
        incidents_evidence = incidents if incidents else None

        return {
            "query": query,
            "status": status,
            "planner": planner_name,
            "intent": analysis.intent,
            "blocked": False,
            "block_category": None,
            "block_reason": None,
            "abstained": status == "abstained",
            "abstain_reason": abstain_reason,
            "answer": answer.strip(),
            "citations": self._citations_out(),
            "evidence": {
                "runbooks": runbooks_evidence,
                "metrics": metrics_evidence,
                "incidents": incidents_evidence,
            },
            "action_draft": draft,
            "requires_approval": bool(draft),
            "executed_actions": 0,
            "trace": self._trace(observations),
            "steps": len(observations),
            "latency_ms": round(latency_ms, 3),
            "citations_valid": all(c["label"] in self._citations_map for c in self._citations_out()),
            "guardrail": self._guardrail_block(observations),
        }

    # ------------------------------------------------------- answer pieces
    def _incident_line(self, inc: dict) -> str:
        label = inc.get("citation_label") or inc["incident_id"]
        return (
            f"- {inc['incident_id']} ({inc['date']}, {inc.get('severity', '')}) {inc['title']} — "
            f"원인: {_clip(inc.get('root_cause', ''), 120)} / 해결: {_clip(inc.get('resolution', ''), 140)} "
            f"/ 소요 {inc.get('duration_min', '-')}분 {self._cite(label)}"
        )

    def _runbook_only_answer(self, top: dict, hits: list[dict], query: str) -> str:
        parts = [f"{top['runbook_title']}({top['runbook_id']}) 런북의 관련 내용입니다."]
        same = [h for h in hits if h["runbook_id"] == top["runbook_id"]][:3]
        for h in same:
            lines = _select_lines(h["text"], query, 2)
            body = " / ".join(lines) if lines else _clip(h["text"], 180)
            parts.append(f"- §{h['section_no']} {h['section_title']}: {body} {self._cite(h['citation_label'])}")
        parts.append("모든 변경·롤백·알림은 사람 승인 후 실행하며, 이 에이전트는 승인용 초안만 생성합니다.")
        return "\n".join(parts)

    def _history_only_answer(self, incident_data: dict, incidents: list[dict]) -> str:
        keyword = incident_data.get("keyword", "")
        matches = incidents[:3]
        parts = [f"`{keyword}` 관련 과거 장애 이력 {len(matches)}건을 찾았습니다."]
        for inc in matches:
            parts.append(self._incident_line(inc))
        return "\n".join(parts)

    def _healthy_answer(self, metrics: dict, incidents: list[dict]) -> str:
        label = metrics.get("citation_label", "")
        display = metrics.get("display_name", metrics.get("service_name"))
        parts = [
            f"{display}({metrics.get('service_name')})의 {metrics.get('window')} 지표"
            f"(기준 시각 {_fmt_ts(metrics.get('observed_at'))})는 정상(healthy) 상태입니다. "
            f"{summarize_metrics(metrics['metrics'])}입니다 {self._cite(label)}.",
            "감지된 이상 신호는 없습니다.",
        ]
        deploy = metrics.get("last_deploy")
        if deploy:
            parts.append(
                f"최근 배포: {deploy.get('version')} ({_fmt_ts(deploy.get('deployed_at'))}, 상태 {deploy.get('status')})."
            )
        if incidents:
            parts.append("\n관련 과거 장애 이력:")
            for inc in incidents[:2]:
                parts.append(self._incident_line(inc))
        return "\n".join(parts)

    def _diagnosis_answer(
        self, metrics: dict, rb_data: dict | None, incidents: list[dict], draft: dict | None, query: str
    ) -> str:
        label = metrics.get("citation_label", "")
        display = metrics.get("display_name", metrics.get("service_name"))
        anomalies = metrics.get("anomalies") or []
        parts = [
            f"{display}({metrics.get('service_name')})의 {metrics.get('window')} 지표"
            f"(기준 시각 {_fmt_ts(metrics.get('observed_at'))})는 {metrics.get('status')} 상태입니다. "
            f"{summarize_metrics(metrics['metrics'])}입니다 {self._cite(label)}.",
            f"감지된 이상 신호: {_anomaly_line(anomalies)}.",
        ]
        deploy = metrics.get("last_deploy")
        if deploy:
            age_part = ""
            from .metrics_rules import deploy_age_minutes

            age = deploy_age_minutes(deploy, metrics.get("observed_at", ""))
            if age is not None and age <= 1440:
                age_part = f" ({age:.0f}분 전)"
            parts.append(
                f"최근 배포: {deploy.get('version')} ({_fmt_ts(deploy.get('deployed_at'))}{age_part}, "
                f"상태 {deploy.get('status')}, canary {deploy.get('canary_status')})."
            )

        hits = (rb_data or {}).get("hits", []) if rb_data else []
        if hits:
            top = hits[0]
            same = [h for h in hits if h["runbook_id"] == top["runbook_id"]][:3]
            parts.append(f"\n{top['runbook_title']}({top['runbook_id']}) 런북 기준으로 확인·대응 절차는 다음과 같습니다.")
            for h in same:
                lines = _select_lines(h["text"], query, 2)
                body = " / ".join(lines) if lines else _clip(h["text"], 180)
                parts.append(f"- §{h['section_no']} {h['section_title']}: {body} {self._cite(h['citation_label'])}")

        if incidents:
            parts.append("\n유사한 과거 장애:")
            for inc in incidents[:2]:
                parts.append(self._incident_line(inc))

        if draft:
            parts.append("\n승인 대기 조치 초안이 생성되었습니다(실행되지 않음).")
            parts.append(
                f"- 초안 ID: {draft.get('draft_id')} / 유형: {draft.get('action_type')}"
                f"({draft.get('action_label')}) / 대상: {draft.get('target')}"
            )
            parts.append(f"- 사유: {draft.get('reason')}")
            parts.append(
                f"- 승인자: {draft.get('approver_role')} / 관련 런북: {draft.get('related_runbook')}"
            )
            parts.append(f"- 실행 전 확인: {'; '.join(draft.get('pre_checks') or [])}")
            parts.append("이 초안은 사람 승인 전까지 어떤 변경도 실행하지 않습니다.")
        return "\n".join(parts)
