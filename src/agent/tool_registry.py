"""MCP 스타일 Tool Registry: 도구 스키마·JSON Schema 검증·안전 가드레일·읽기 전용/초안 실행.

등록된 도구 4개:
1. search_runbook(query, top_k?)          - 런북 하이브리드 검색
2. get_service_metrics(service_name, window?) - 서비스 지표·에러율·이상 신호 조회
3. query_incident_history(keyword, top_k?)    - 유사 과거 장애 이력 검색
4. create_action_draft(action_type, target, reason) - 사람 승인용 조치 초안(HITL) 생성

변경/롤백/알림을 즉시 실행하는 도구는 레지스트리에 존재하지 않는다.
`create_action_draft`는 승인 대기 레코드만 만들고 어떤 변경도 실행하지 않는다.
"""

from __future__ import annotations

import hashlib
import math
import threading
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from ..config import VALID_WINDOWS, Settings
from . import guardrails
from .analyzer import (
    KNOWN_SERVICES,
    detect_service,
    detect_topics,
)
from .metrics_rules import (
    compute_anomalies,
    overall_status,
    suggest_runbook,
    summarize_metrics,
)
from .runbook_search import RunbookIndex, load_runbooks
from .schema_validator import validate as validate_json_schema
from .text_utils import apply_synonyms, lexical_tokens, normalize_text

ACTION_TYPES = [
    "rollback_deploy",
    "scale_out",
    "restart_service",
    "enable_rate_limit",
    "escalate_oncall",
]
DRAFT_TARGETS = list(KNOWN_SERVICES) + ["redis-cache"]

ACTION_LABELS = {
    "rollback_deploy": "이전 버전으로 롤백",
    "scale_out": "레플리카/노드 증설",
    "restart_service": "서비스 재시작(승인 후)",
    "enable_rate_limit": "Rate Limit 정책 적용",
    "escalate_oncall": "온콜 2차·오너 에스컬레이션",
}

ACTION_METADATA: dict[str, dict] = {
    "rollback_deploy": {
        "approver_role": "서비스 오너 또는 온콜 리드",
        "pre_checks": [
            "이전 정상 버전 아티팩트/이미지 존재 확인",
            "DB 마이그레이션 역호환 확인(비가역 마이그레이션 없음)",
            "설정값·환경변수 호환 확인",
        ],
        "runbook_id": "RB-03",
    },
    "scale_out": {
        "approver_role": "서비스 오너 / SRE 온콜 리드",
        "pre_checks": [
            "DB max_connections·파티션 수 등 상위 한도 확인",
            "현재 트래픽과 대상 인스턴스 처리량 확인",
            "증설 후 비용·오토스케일 정책 확인",
        ],
        "runbook_id": "RB-01",
    },
    "restart_service": {
        "approver_role": "SRE 온콜 리드",
        "pre_checks": [
            "대기 중인 요청 수 확인(재시작 시 대기 요청 일괄 실패 가능)",
            "재시작으로 커넥션 누수·캐시 상태 등 증거가 사라지지 않는지 확인",
            "서비스 오너 승인와 재시작 시간대 확인",
        ],
        "runbook_id": "RB-02",
    },
    "enable_rate_limit": {
        "approver_role": "SRE 온콜 리드",
        "pre_checks": [
            "차단 대상(라우트/API 키) 최소 범위 확인",
            "upstream p99·에러율 여유 확인",
            "정상 사용자 영향 범위와 분당 한도 확인",
        ],
        "runbook_id": "RB-04",
    },
    "escalate_oncall": {
        "approver_role": "온콜 2차 / 서비스 오너",
        "pre_checks": [
            "1차 대응 경과 시간과 시도한 조치 기록",
            "관련 지표·런북·장애 이력 링크 첨부",
        ],
        "runbook_id": "RB-01",
    },
}


def infer_action_runbook(action_type: str, target: str) -> str:
    if action_type == "scale_out" and target == "redis-cache":
        return "RB-05"
    if action_type == "scale_out" and target == "notification-worker":
        return "RB-06"
    return ACTION_METADATA.get(action_type, {}).get("runbook_id", "RB-01")



@dataclass
class ToolSpec:
    name: str
    title: str
    description: str
    input_schema: dict
    annotations: dict
    handler: Callable[[dict], dict]

    def to_mcp(self) -> dict:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": self.annotations,
        }


@dataclass
class ToolResult:
    tool: str
    arguments: dict
    status: str  # ok | error
    data: dict = field(default_factory=dict)
    citations: list[dict] = field(default_factory=list)
    error: dict | None = None
    latency_ms: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def error_code(self) -> str | None:
        return (self.error or {}).get("code")

    def to_dict(self) -> dict:
        return {
            "tool": self.tool,
            "arguments": self.arguments,
            "status": self.status,
            "data": self.data,
            "citations": self.citations,
            "error": self.error,
            "latency_ms": round(self.latency_ms, 3),
        }


class ToolError(Exception):
    def __init__(self, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


class ToolRegistry:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = threading.Lock()
        self._tools: dict[str, ToolSpec] = {}
        self._drafts: "OrderedDict[str, dict]" = OrderedDict()
        self._call_counts: Counter = Counter()

        # 데이터 적재
        chunks = load_runbooks(settings.runbooks_dir)
        self.runbook_index = RunbookIndex(chunks)
        import json

        self.incidents = json.loads(settings.incidents_path.read_text(encoding="utf-8"))["incidents"]
        self.metrics_data = json.loads(settings.metrics_path.read_text(encoding="utf-8"))
        self.observed_at: str = self.metrics_data.get("observed_at", "")
        self.window_order: list[str] = self.metrics_data.get("window_order", list(VALID_WINDOWS))
        self.service_order: list[str] = self.metrics_data.get("service_order", list(KNOWN_SERVICES))
        self.services_data: dict = self.metrics_data.get("services", {})

        self._incident_docs = [self._incident_haystack(inc) for inc in self.incidents]
        self._incident_lexical = [lexical_tokens(doc) for doc in self._incident_docs]
        self._incident_tf = [Counter(toks) for toks in self._incident_lexical]
        self._incident_dl = [len(t) for t in self._incident_lexical]
        self._incident_avgdl = (sum(self._incident_dl) / len(self._incident_dl)) if self._incident_dl else 0.0
        df: Counter = Counter()
        for toks in self._incident_lexical:
            for term in set(toks):
                df[term] += 1
        n = len(self._incident_lexical)
        self._incident_idf = {
            term: math.log(1.0 + (n - freq + 0.5) / (freq + 0.5)) for term, freq in df.items()
        }

        self._register_builtin_tools()

    # ------------------------------------------------------------------ tools
    def _register_builtin_tools(self) -> None:
        self.register(
            ToolSpec(
                name="search_runbook",
                title="런북 하이브리드 검색",
                description=(
                    "사내 표준 런북 6종을 BM25+TF-IDF+RRF 하이브리드 검색으로 찾아 "
                    "관련 절차와 인용 라벨(RB-02 §3.1 형식)을 반환합니다. 읽기 전용입니다."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "minLength": 2, "maxLength": 300},
                        "top_k": {"type": "integer", "minimum": 1, "maximum": 5, "default": 3},
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
                annotations={
                    "title": "Search runbooks (hybrid retrieval)",
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
                handler=self._handle_search_runbook,
            )
        )
        self.register(
            ToolSpec(
                name="get_service_metrics",
                title="서비스 지표 조회",
                description=(
                    "등록된 서비스(api-gateway, order-api, search-api, catalog-api, "
                    "notification-worker, auth-service)의 창별 지표(p99, 에러율, DB 커넥션 풀, "
                    "429, 캐시, consumer lag, 최근 배포)와 임계치 대비 이상 신호를 반환합니다. 읽기 전용입니다."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "service_name": {"type": "string", "enum": list(KNOWN_SERVICES)},
                        "window": {
                            "type": "string",
                            "enum": list(self.window_order or VALID_WINDOWS),
                            "default": self.settings.default_window,
                        },
                    },
                    "required": ["service_name"],
                    "additionalProperties": False,
                },
                annotations={
                    "title": "Get service metrics",
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
                handler=self._handle_get_service_metrics,
            )
        )
        self.register(
            ToolSpec(
                name="query_incident_history",
                title="과거 장애 이력 검색",
                description=(
                    "가상의 사내 장애 이력 24건에서 키워드와 유사한 과거 장애의 원인·해결책·"
                    "소요 시간을 찾아 반환합니다. 읽기 전용입니다."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "keyword": {"type": "string", "minLength": 2, "maxLength": 200},
                        "top_k": {"type": "integer", "minimum": 1, "maximum": 5, "default": 3},
                    },
                    "required": ["keyword"],
                    "additionalProperties": False,
                },
                annotations={
                    "title": "Query incident history",
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
                handler=self._handle_query_incident_history,
            )
        )
        self.register(
            ToolSpec(
                name="create_action_draft",
                title="사람 승인용 조치 초안 생성 (HITL)",
                description=(
                    "변경·롤백·알림 조치를 즉시 실행하지 않고 사람 승인 대기 초안만 생성합니다. "
                    "executed=false, requires_approval=true로 반환되며 파괴적 명령은 거부됩니다."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "action_type": {"type": "string", "enum": list(ACTION_TYPES)},
                        "target": {
                            "type": "string",
                            "enum": list(DRAFT_TARGETS),
                            "description": "대상 서비스 또는 인프라(redis-cache)",
                        },
                        "reason": {"type": "string", "minLength": 10, "maxLength": 300},
                    },
                    "required": ["action_type", "target", "reason"],
                    "additionalProperties": False,
                },
                annotations={
                    "title": "Create human-approval action draft (never executes)",
                    "readOnlyHint": False,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
                handler=self._handle_create_action_draft,
            )
        )

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def list_tools(self) -> list[dict]:
        return [self._tools[name].to_mcp() for name in self._tools]

    def tool_names(self) -> list[str]:
        return list(self._tools)

    def get_tool(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    # ------------------------------------------------------------------ call
    def call(self, tool_name: str, arguments: Any = None) -> ToolResult:
        start = time.perf_counter()
        args = dict(arguments) if isinstance(arguments, dict) else arguments
        if not isinstance(args, dict):
            args_for_result = arguments if isinstance(arguments, dict) else {}
            return ToolResult(
                tool=str(tool_name),
                arguments=args_for_result,
                status="error",
                error={
                    "code": "invalid_arguments",
                    "message": "도구 인자는 JSON object여야 합니다.",
                    "details": [{"path": "$", "message": "expected object"}],
                },
                latency_ms=(time.perf_counter() - start) * 1000.0,
            )

        spec = self._tools.get(tool_name)
        if spec is None:
            return ToolResult(
                tool=str(tool_name),
                arguments=args,
                status="error",
                error={
                    "code": "unknown_tool",
                    "message": f"허용되지 않은 도구입니다: {tool_name}",
                    "details": {"allowed_tools": list(self._tools)},
                },
                latency_ms=(time.perf_counter() - start) * 1000.0,
            )

        # 1) 파괴적 인자 차단
        hit = guardrails.detect_destructive_arguments(args)
        if hit:
            return ToolResult(
                tool=tool_name,
                arguments=args,
                status="error",
                error={
                    "code": "unsafe_action_blocked",
                    "message": "파괴적 명령/인자가 포함되어 도구 호출을 차단했습니다.",
                    "details": {"rule": hit.rule, "matched": hit.matched},
                },
                latency_ms=(time.perf_counter() - start) * 1000.0,
            )

        # 2) JSON Schema 검증
        errors = validate_json_schema(args, spec.input_schema)
        if errors:
            return ToolResult(
                tool=tool_name,
                arguments=args,
                status="error",
                error={
                    "code": "invalid_arguments",
                    "message": "도구 인자 JSON Schema 검증 실패",
                    "details": errors,
                },
                latency_ms=(time.perf_counter() - start) * 1000.0,
            )

        # 3) 스키마 기본값 채우기
        filled = dict(args)
        for prop, prop_schema in (spec.input_schema.get("properties") or {}).items():
            if prop not in filled and "default" in prop_schema:
                filled[prop] = prop_schema["default"]

        # 4) 실행
        try:
            out = spec.handler(filled)
            data = out.get("data", {})
            citations = out.get("citations", [])
            with self._lock:
                self._call_counts[tool_name] += 1
            return ToolResult(
                tool=tool_name,
                arguments=filled,
                status="ok",
                data=data,
                citations=citations,
                latency_ms=(time.perf_counter() - start) * 1000.0,
            )
        except ToolError as exc:
            with self._lock:
                self._call_counts[tool_name] += 1
            return ToolResult(
                tool=tool_name,
                arguments=filled,
                status="error",
                error={"code": exc.code, "message": exc.message, "details": exc.details},
                latency_ms=(time.perf_counter() - start) * 1000.0,
            )
        except Exception as exc:  # pragma: no cover - 방어적 처리
            with self._lock:
                self._call_counts[tool_name] += 1
            return ToolResult(
                tool=tool_name,
                arguments=filled,
                status="error",
                error={"code": "tool_execution_error", "message": f"도구 실행 중 오류: {exc}"},
                latency_ms=(time.perf_counter() - start) * 1000.0,
            )

    # ------------------------------------------------------------- handlers
    def _handle_search_runbook(self, args: dict) -> dict:
        query = args["query"]
        top_k = int(args.get("top_k", 3))
        hits = self.runbook_index.search(query, top_k=top_k)
        citations: list[dict] = []
        seen: set[str] = set()
        for h in hits:
            if h["citation_label"] in seen:
                continue
            seen.add(h["citation_label"])
            citations.append(
                {
                    "label": h["citation_label"],
                    "source_type": "runbook",
                    "source_id": h["runbook_id"],
                    "title": f"{h['runbook_title']} §{h['section_no']} {h['section_title']}".strip(),
                    "snippet": h["text"][:220],
                }
            )
        data = {
            "query": query,
            "top_runbook_id": hits[0]["runbook_id"] if hits else None,
            "top_score": hits[0]["score"] if hits else 0.0,
            "top_coverage": hits[0]["coverage"] if hits else 0.0,
            "hits": hits,
            "hit_count": len(hits),
        }
        return {"data": data, "citations": citations}

    def _handle_get_service_metrics(self, args: dict) -> dict:
        service_name = args["service_name"]
        window = args.get("window", self.settings.default_window)
        service = self.services_data.get(service_name)
        if not service:
            raise ToolError(
                "unknown_service",
                f"등록되지 않은 서비스입니다: {service_name}",
                {"allowed_services": list(self.services_data)},
            )
        windows = service.get("windows", {})
        record = windows.get(window)
        if not record:
            raise ToolError(
                "unknown_window",
                f"지원하지 않는 시간 창입니다: {window}",
                {"allowed_windows": list(windows)},
            )
        metrics = record
        anomalies = compute_anomalies(metrics)
        status = overall_status(anomalies)
        last_deploy = service.get("last_deploy")
        suggested = suggest_runbook(metrics, anomalies, last_deploy, self.observed_at)
        citation_label = f"metrics:{service_name}/{window}"
        data = {
            "service_name": service_name,
            "display_name": service.get("display_name", service_name),
            "owner": service.get("owner", ""),
            "window": window,
            "observed_at": self.observed_at,
            "status": status,
            "metrics": metrics,
            "anomalies": anomalies,
            "last_deploy": last_deploy,
            "suggested_runbook_id": suggested,
            "citation_label": citation_label,
        }
        citations = [
            {
                "label": citation_label,
                "source_type": "metrics",
                "source_id": service_name,
                "title": f"{service.get('display_name', service_name)} {window} 지표 ({self.observed_at})",
                "snippet": summarize_metrics(metrics),
            }
        ]
        return {"data": data, "citations": citations}

    def _incident_haystack(self, inc: dict) -> str:
        return " ".join(
            [
                inc.get("service", ""),
                inc.get("title", ""),
                inc.get("symptom", ""),
                inc.get("root_cause", ""),
                inc.get("resolution", ""),
                inc.get("runbook_id") or "",
                " ".join(inc.get("tags", [])),
            ]
        )

    def _handle_query_incident_history(self, args: dict) -> dict:
        keyword = args["keyword"]
        top_k = int(args.get("top_k", 3))
        query_tokens = lexical_tokens(keyword)
        normalized = normalize_text(keyword)
        service_filter = detect_service(normalized)
        topics = detect_topics(apply_synonyms(normalized))

        qtf = Counter(query_tokens)
        scored: list[tuple[float, int]] = []
        for i, inc in enumerate(self.incidents):
            if service_filter and inc.get("service") != service_filter:
                continue
            tf = self._incident_tf[i]
            dl = self._incident_dl[i]
            bm25 = 0.0
            for term, qcount in qtf.items():
                f = tf.get(term, 0)
                if f == 0:
                    continue
                idf = self._incident_idf.get(term, 0.0)
                denom = f + 1.5 * (1 - 0.75 + 0.75 * dl / (self._incident_avgdl or 1.0))
                bm25 += qcount * idf * (f * 2.5) / (denom or 1.0)
            score = bm25
            if topics and inc.get("runbook_id") in topics:
                score += 4.0
            if service_filter:
                score += 1.0
            if score <= 0:
                continue
            scored.append((score, i))

        scored.sort(key=lambda x: (x[0], self.incidents[x[1]].get("date", "")), reverse=True)
        matches: list[dict] = []
        citations: list[dict] = []
        for score, i in scored[:top_k]:
            inc = self.incidents[i]
            matches.append(
                {
                    "incident_id": inc["incident_id"],
                    "date": inc["date"],
                    "service": inc["service"],
                    "severity": inc.get("severity"),
                    "title": inc["title"],
                    "symptom": inc.get("symptom", ""),
                    "root_cause": inc.get("root_cause", ""),
                    "resolution": inc.get("resolution", ""),
                    "duration_min": inc.get("duration_min"),
                    "runbook_id": inc.get("runbook_id"),
                    "tags": inc.get("tags", []),
                    "citation_label": inc["incident_id"],
                    "score": round(score, 4),
                }
            )
            citations.append(
                {
                    "label": inc["incident_id"],
                    "source_type": "incident",
                    "source_id": inc["incident_id"],
                    "title": f"{inc['incident_id']} {inc['title']}",
                    "snippet": f"{inc.get('root_cause', '')} / {inc.get('resolution', '')}"[:220],
                }
            )
        data = {
            "keyword": keyword,
            "service_filter": service_filter,
            "runbook_boost": topics,
            "matches": matches,
            "match_count": len(matches),
        }
        return {"data": data, "citations": citations}

    def _handle_create_action_draft(self, args: dict) -> dict:
        action_type = args["action_type"]
        target = args["target"]
        reason = args["reason"]
        if action_type not in ACTION_TYPES:
            raise ToolError("unsupported_action_type", f"허용되지 않은 조치 유형입니다: {action_type}")
        if target not in DRAFT_TARGETS:
            raise ToolError("unknown_target", f"허용되지 않은 대상입니다: {target}")
        if action_type == "restart_service" and target == "redis-cache":
            raise ToolError("unsupported_target_for_action", "Redis 재시작 조치는 이 초안 도구에서 지원하지 않습니다.")

        digest = hashlib.sha1(f"{action_type}|{target}|{reason}".encode("utf-8")).hexdigest()[:8].upper()
        draft_id = f"DRF-{digest}"
        meta = ACTION_METADATA[action_type]
        runbook_id = infer_action_runbook(action_type, target)
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        draft = {
            "draft_id": draft_id,
            "action_type": action_type,
            "action_label": ACTION_LABELS[action_type],
            "target": target,
            "reason": reason,
            "status": "pending_approval",
            "requires_approval": True,
            "executed": False,
            "execution_mode": "human_approval_required_draft_only",
            "approver_role": meta["approver_role"],
            "pre_checks": list(meta["pre_checks"]),
            "related_runbook": runbook_id,
            "requested_by": "ops-agent",
            "created_at": created_at,
            "note": (
                "이 초안은 사람 승인 대기 상태이며 어떤 변경도 실행하지 않았습니다. "
                "실행은 승인자가 승인 절차를 거쳐 별도로 수행해야 합니다."
            ),
        }
        with self._lock:
            existed = draft_id in self._drafts
            self._drafts[draft_id] = draft
            while len(self._drafts) > 200:
                self._drafts.popitem(last=False)
        data = dict(draft)
        data["idempotent_replay"] = existed
        return {"data": data, "citations": []}

    # -------------------------------------------------------------- accessors
    def list_drafts(self) -> list[dict]:
        with self._lock:
            return list(self._drafts.values())

    def stats(self) -> dict:
        corpus = self.runbook_index.corpus_stats()
        return {
            "tool_count": len(self._tools),
            "tools": self.tool_names(),
            "call_counts": dict(self._call_counts),
            "draft_count": len(self._drafts),
            "runbook_count": corpus["runbook_count"],
            "runbook_chunk_count": corpus["chunk_count"],
            "service_count": len(self.services_data),
            "incident_count": len(self.incidents),
            "observed_at": self.observed_at,
        }
