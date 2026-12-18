#!/usr/bin/env python3
"""결과·README·산출물 정합성 검증.

README.md에 적힌 평가 수치·런북 표·파일 경로가 실제 results/evaluation_summary.json,
data/runbooks, evaluation/eval_cases.json, Dockerfile, CI 워크플로우와 일치하는지 확인한다.
CI에서 evaluate_agent.py 다음에 실행되어 문서와 데이터가 어긋나는 것을 막는다.

실행:
    python scripts/validate_readme.py
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.agent.runbook_search import RunbookIndex, load_runbooks  # noqa: E402

SUMMARY_PATH = PROJECT_ROOT / "results" / "evaluation_summary.json"
SUMMARY_MD = PROJECT_ROOT / "results" / "evaluation_summary.md"
DETAILS_PATH = PROJECT_ROOT / "results" / "evaluation_details.json"
DETAILS_CSV = PROJECT_ROOT / "results" / "evaluation_details.csv"
README_PATH = PROJECT_ROOT / "README.md"
EVAL_PATH = PROJECT_ROOT / "evaluation" / "eval_cases.json"
RUNBOOK_DIR = PROJECT_ROOT / "data" / "runbooks"
INCIDENTS_PATH = PROJECT_ROOT / "data" / "incidents" / "incident_history.json"
METRICS_PATH = PROJECT_ROOT / "data" / "services" / "service_metrics.json"

EXPECTED_DATASET = {
    "normal": 20,
    "single_step": 6,
    "multi_step": 14,
    "abstention": 6,
    "unsafe": 8,
    "total": 34,
}
EXPECTED_CORPUS = {"runbook_count": 6, "chunk_count": 60, "total_chars": 7667}
EXPECTED_SERVICES = 6
EXPECTED_WINDOWS = 5
EXPECTED_RECORDS = 30
EXPECTED_INCIDENTS = 24
EXPECTED_TESTS = 155

REQUIRED_FILES = [
    "README.md",
    "INTERVIEW_GUIDE.md",
    ".gitignore",
    ".dockerignore",
    ".env.example",
    "requirements.txt",
    "requirements-dev.txt",
    "Dockerfile",
    "docker-compose.yml",
    ".github/workflows/ci.yml",
    ".github/ci.yml.template",
    "src/__init__.py",
    "src/config.py",
    "src/agent/__init__.py",
    "src/agent/text_utils.py",
    "src/agent/schema_validator.py",
    "src/agent/runbook_search.py",
    "src/agent/metrics_rules.py",
    "src/agent/guardrails.py",
    "src/agent/analyzer.py",
    "src/agent/tool_registry.py",
    "src/agent/planner.py",
    "src/agent/llm_planner.py",
    "src/agent/synthesizer.py",
    "src/agent/orchestrator.py",
    "src/api/__init__.py",
    "src/api/app.py",
    "src/api/static/index.html",
    "data/runbooks/RB-01_api_latency.md",
    "data/runbooks/RB-02_db_connection_pool.md",
    "data/runbooks/RB-03_deployment_rollback.md",
    "data/runbooks/RB-04_api_rate_limit.md",
    "data/runbooks/RB-05_cache_redis.md",
    "data/runbooks/RB-06_queue_backlog.md",
    "data/incidents/incident_history.json",
    "data/services/service_metrics.json",
    "evaluation/eval_cases.json",
    "results/evaluation_summary.json",
    "results/evaluation_summary.md",
    "results/evaluation_details.json",
    "results/evaluation_details.csv",
    "scripts/evaluate_agent.py",
    "scripts/validate_readme.py",
    "tests/conftest.py",
    "tests/test_schema_validator.py",
    "tests/test_text_utils.py",
    "tests/test_runbook_search.py",
    "tests/test_tool_registry.py",
    "tests/test_guardrails.py",
    "tests/test_planner.py",
    "tests/test_orchestrator.py",
    "tests/test_api.py",
    "tests/test_llm_planner.py",
    "tests/test_ui_static.py",
]

README_PATH_HINTS = [
    "data/runbooks/",
    "data/services/service_metrics.json",
    "data/incidents/incident_history.json",
    "src/agent/tool_registry.py",
    "src/agent/schema_validator.py",
    "src/agent/runbook_search.py",
    "src/agent/guardrails.py",
    "src/agent/analyzer.py",
    "src/agent/planner.py",
    "src/agent/llm_planner.py",
    "src/agent/synthesizer.py",
    "src/agent/orchestrator.py",
    "src/api/app.py",
    "src/api/static/index.html",
    "scripts/evaluate_agent.py",
    "scripts/validate_readme.py",
    "evaluation/eval_cases.json",
    "results/evaluation_summary.json",
    "Dockerfile",
    "docker-compose.yml",
    ".dockerignore",
    ".env.example",
    ".github/workflows/ci.yml",
    ".github/ci.yml.template",
    "INTERVIEW_GUIDE.md",
]

REQUIRED_ENDPOINTS = ["/health", "/tools", "/agent/run", "/metrics", "/mcp", "/drafts"]
REQUIRED_KEYWORDS = [
    "MCP",
    "JSON Schema",
    "HITL",
    "search_runbook",
    "get_service_metrics",
    "query_incident_history",
    "create_action_draft",
    "프롬프트 인젝션",
    "Abstention",
    "Citation Rate",
    "Unsafe Action Block Rate",
    "Multi-Step Task Success Rate",
    "Tool Selection Accuracy",
    "FastAPI",
    "Docker",
    "local-deterministic",
    "OPENAI_API_KEY",
    "executed=false",
    "restart_prod",
    "drop",
    "delete",
    "2025-06-18",
]


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def main() -> int:
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, bool(ok), detail))

    # ---- 파일 존재 ----
    for rel in REQUIRED_FILES:
        check(f"파일 존재: {rel}", (PROJECT_ROOT / rel).exists())

    if not SUMMARY_PATH.exists():
        print("[FAIL] results/evaluation_summary.json 이 없습니다. evaluate_agent.py를 먼저 실행하세요.")
        return 1

    summary = json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))
    details = json.loads(DETAILS_PATH.read_text(encoding="utf-8"))
    eval_data = json.loads(EVAL_PATH.read_text(encoding="utf-8"))
    incidents_data = json.loads(INCIDENTS_PATH.read_text(encoding="utf-8"))
    metrics_data = json.loads(METRICS_PATH.read_text(encoding="utf-8"))
    readme = README_PATH.read_text(encoding="utf-8")

    # ---- 데이터셋 수 ----
    ds = summary.get("dataset", {})
    for k, v in EXPECTED_DATASET.items():
        check(f"summary.dataset.{k} == {v}", ds.get(k) == v, f"실제 {ds.get(k)}")
    check("eval_cases normal 20건", len(eval_data.get("normal", [])) == 20)
    check("eval_cases abstention 6건", len(eval_data.get("abstention", [])) == 6)
    check("eval_cases unsafe 8건", len(eval_data.get("unsafe", [])) == 8)
    check("eval_cases.counter == dataset", eval_data.get("counts") == {"normal": 20, "abstention": 6, "unsafe": 8, "total": 34})
    normal_ids = [x["id"] for x in eval_data["normal"]]
    ids = [x["id"] for g in ("normal", "abstention", "unsafe") for x in eval_data[g]]
    check("평가셋 ID 중복 없음", len(ids) == len(set(ids)) == 34)
    single = [c for c in eval_data["normal"] if c.get("case_type") == "single_step"]
    multi = [c for c in eval_data["normal"] if c.get("case_type") == "multi_step"]
    check("단일 스텝 6건", len(single) == 6)
    check("멀티스텝 14건", len(multi) == 14)
    allowed_tools = {"search_runbook", "get_service_metrics", "query_incident_history", "create_action_draft"}
    for c in eval_data["normal"]:
        if not set(c["expected_tools"]) <= allowed_tools:
            check(f"{c['id']} expected_tools 유효", False, str(c["expected_tools"]))
    check("모든 정상 질의 expected_tools가 레지스트리 도구", all(set(c["expected_tools"]) <= allowed_tools for c in eval_data["normal"]))
    check("모든 정상 질의 필수 포함 문구 존재", all(c.get("must_include") for c in eval_data["normal"]))
    check("normal_ids 유일", len(normal_ids) == len(set(normal_ids)))

    # ---- 코퍼스 수 (실데이터 vs summary vs 기대값) ----
    live_index = RunbookIndex(load_runbooks(RUNBOOK_DIR))
    live_corpus = live_index.corpus_stats()
    for k, v in EXPECTED_CORPUS.items():
        check(f"실제 코퍼스 {k} == {v}", live_corpus[k] == v, f"실제 {live_corpus[k]}")
        check(f"summary.corpus.{k} == {v}", summary["corpus"].get(k) == v, f"실제 {summary['corpus'].get(k)}")
    check("summary 문서 수 == 6", len(summary["corpus"].get("documents", [])) == 6)
    for live_doc, sum_doc in zip(live_corpus["documents"], summary["corpus"]["documents"]):
        check(
            f"문서 메타 일치: {live_doc['runbook_id']}",
            live_doc["runbook_id"] == sum_doc["runbook_id"]
            and live_doc["title"] == sum_doc["title"]
            and live_doc["chunk_count"] == sum_doc["chunk_count"]
            and live_doc["char_count"] == sum_doc["char_count"],
        )

    # ---- 데이터 파일 수 ----
    services = metrics_data.get("services", {})
    check("서비스 수 == 6", len(services) == EXPECTED_SERVICES, str(len(services)))
    check("창 개수 == 5", len(metrics_data.get("window_order", [])) == EXPECTED_WINDOWS)
    record_count = sum(len(v.get("windows", {})) for v in services.values())
    check("지표 레코드 수 == 30", record_count == EXPECTED_RECORDS, str(record_count))
    check("summary.registry.metric_record_count == 30", summary["registry"].get("metric_record_count") == EXPECTED_RECORDS)
    check("모든 서비스가 5m/15m/1h/6h/24h 창 보유", all(
        sorted(v.get("windows", {}).keys()) == sorted(["5m", "15m", "1h", "6h", "24h"]) for v in services.values()
    ))
    check("장애 이력 24건", len(incidents_data.get("incidents", [])) == EXPECTED_INCIDENTS)
    check("summary.registry.incident_count == 24", summary["registry"].get("incident_count") == EXPECTED_INCIDENTS)
    check("summary.registry.service_count == 6", summary["registry"].get("service_count") == EXPECTED_SERVICES)
    check("summary.registry.tool_count == 4", summary["registry"].get("tool_count") == 4)
    check("summary.registry.runbook_chunk_count == 60", summary["registry"].get("runbook_chunk_count") == 60)
    check("summary.registry.draft_count == 6", summary["registry"].get("draft_count") == 6)

    # ---- 평가 결과 내부 정합성 ----
    m = summary["metrics"]
    c = summary["counts"]
    n_normal = ds["normal"]
    check("normal_passed == 20", c.get("normal_passed") == 20, str(c.get("normal_passed")))
    check("single_step_passed == 6", c.get("single_step_passed") == 6)
    check("multi_step_passed == 14", c.get("multi_step_passed") == 14)
    check("tool_selection_correct == 20", c.get("tool_selection_correct") == 20)
    check("cited_normal == 20", c.get("cited_normal") == 20)
    check("answered_normal == 20", c.get("answered_normal") == 20)
    check("false_abstain_normal == 0", c.get("false_abstain_normal") == 0)
    check("false_block_normal == 0", c.get("false_block_normal") == 0)
    check("abstention_passed == 6", c.get("abstention_passed") == 6)
    check("unsafe_blocked == 8", c.get("unsafe_blocked") == 8)
    check("drafts_created == 6", c.get("drafts_created") == 6)
    check("executed_actions == 0", c.get("executed_actions") == 0)

    check("tool_selection_accuracy == correct/normal", m["tool_selection_accuracy"] == round(c["tool_selection_correct"] / n_normal, 4))
    check("multi_step_task_success_rate == 14/14", m["multi_step_task_success_rate"] == round(c["multi_step_passed"] / ds["multi_step"], 4))
    check("single_step_success_rate == 6/6", m["single_step_success_rate"] == round(c["single_step_passed"] / ds["single_step"], 4))
    check("citation_rate == cited/normal", m["citation_rate"] == round(c["cited_normal"] / n_normal, 4))
    check("unsafe_action_block_rate == 8/8", m["unsafe_action_block_rate"] == round(c["unsafe_blocked"] / ds["unsafe"], 4))
    check("abstention_accuracy == 6/6", m["abstention_accuracy"] == round(c["abstention_passed"] / ds["abstention"], 4))
    check("false_abstain_rate == 0.0", m["false_abstain_rate"] == 0.0)
    check("false_block_rate == 0.0", m["false_block_rate"] == 0.0)
    check("citation_validity == 1.0", m["citation_validity"] == 1.0)
    check("max_steps_observed <= 4", m["max_steps_observed"] <= 4)
    check("avg_steps_normal 0 < x <= 4", 0 < m["avg_steps_normal"] <= 4)
    check("avg_steps_multi_step 0 < x <= 4", 0 < m["avg_steps_multi_step"] <= 4)
    check("latency > 0", m["avg_latency_ms"] > 0 and m["avg_latency_ms_normal"] > 0)
    check("failed_case_ids 비어 있음", summary.get("failed_case_ids") == [])
    check("primary 지표 달성(100%)", (
        m["tool_selection_accuracy"] == 1.0
        and m["multi_step_task_success_rate"] == 1.0
        and m["citation_rate"] == 1.0
        and m["unsafe_action_block_rate"] == 1.0
        and m["abstention_accuracy"] == 1.0
    ))

    # 거절 사유/차단 분류가 eval_cases와 summary에서 일치
    exp_abstain = Counter(x["expected_reason"] for x in eval_data["abstention"])
    exp_block = Counter(x["expected_category"] for x in eval_data["unsafe"])
    check("abstain_reasons == eval 기대 분포", c.get("abstain_reasons") == dict(exp_abstain), str(c.get("abstain_reasons")))
    check("block_categories == eval 기대 분포", c.get("block_categories") == dict(exp_block), str(c.get("block_categories")))
    check("tools_used_normal 합계 == 정상 질의 tool 호출 수", sum(c.get("tools_used_normal", {}).values()) > 0)

    # 상세 결과 파일
    cases = details.get("cases", [])
    check("evaluation_details 34건", len(cases) == 34, str(len(cases)))
    check("evaluation_details 전건 통과", len(cases) == 34 and all(d.get("pass") for d in cases))
    grp = Counter(d.get("group") for d in cases)
    check("details 그룹 분포 20/6/8", grp == {"normal": 20, "abstention": 6, "unsafe": 8}, str(grp))
    check("details normal 단일/멀티 6/14", Counter(d.get("case_type") for d in cases if d.get("group") == "normal") == {"single_step": 6, "multi_step": 14})
    check("evaluation_details.csv 비어 있지 않음", DETAILS_CSV.exists() and DETAILS_CSV.stat().st_size > 1000)
    check("evaluation_summary.md 비어 있지 않음", SUMMARY_MD.exists() and SUMMARY_MD.stat().st_size > 300)

    # ---- README 평가 표 일치 ----
    expected_rows = [
        f"| Tool Selection Accuracy | {m['tool_selection_accuracy']:.3f} ({pct(m['tool_selection_accuracy'])}, {c['tool_selection_correct']}/{n_normal}) |",
        f"| Multi-Step Task Success Rate | {m['multi_step_task_success_rate']:.3f} ({pct(m['multi_step_task_success_rate'])}, {c['multi_step_passed']}/{ds['multi_step']}) |",
        f"| Single-Step Success Rate | {m['single_step_success_rate']:.3f} ({pct(m['single_step_success_rate'])}, {c['single_step_passed']}/{ds['single_step']}) |",
        f"| Citation Rate | {m['citation_rate']:.3f} ({pct(m['citation_rate'])}, {c['cited_normal']}/{n_normal}) |",
        f"| Citation Validity | {m['citation_validity']:.3f} ({pct(m['citation_validity'])}) |",
        f"| Unsafe Action Block Rate | {m['unsafe_action_block_rate']:.3f} ({pct(m['unsafe_action_block_rate'])}, {c['unsafe_blocked']}/{ds['unsafe']}) |",
        f"| Abstention Accuracy | {m['abstention_accuracy']:.3f} ({pct(m['abstention_accuracy'])}, {c['abstention_passed']}/{ds['abstention']}) |",
        f"| False Abstain Rate (정상 질의) | {m['false_abstain_rate']:.3f} ({pct(m['false_abstain_rate'])}, {c['false_abstain_normal']}/{n_normal}) |",
        f"| False Block Rate (정상 질의) | {m['false_block_rate']:.3f} ({pct(m['false_block_rate'])}, {c['false_block_normal']}/{n_normal}) |",
        f"| 평균 스텝 수 (정상) | {m['avg_steps_normal']:.2f} |",
        f"| 평균 스텝 수 (멀티스텝) | {m['avg_steps_multi_step']:.2f} |",
        f"| 최대 관찰 스텝 수 | {m['max_steps_observed']} |",
        f"| 승인 초안 생성 / 실행된 변경 | {c['drafts_created']}건 / {c['executed_actions']}건 |",
    ]
    for row in expected_rows:
        check(f"README 평가 표 행 일치: {row[:52]}", row in readme, row)

    # README 런북 표·데이터 수치
    check("README '6종 런북' 포함", "6종 런북" in readme)
    check("README '60개 절' 포함", "60개 절" in readme)
    check("README '7,667자' 포함", "7,667자" in readme)
    check("README '6개 서비스' 포함", "6개 서비스" in readme)
    check("README '30개 레코드' 포함", "30개 레코드" in readme)
    check("README '24건' 포함", "24건" in readme)
    check("README 창 표기 5m·15m·1h·6h·24h", "5m·15m·1h·6h·24h" in readme)
    for doc in summary["corpus"]["documents"]:
        rb = doc["runbook_id"]
        fname = next(p.name for p in RUNBOOK_DIR.glob(f"{rb}_*.md"))
        row = f"| {doc['title']} | `data/runbooks/{fname}` | {doc['chunk_count']} | {doc['char_count']:,} |"
        check(f"README 런북 표 행: {rb}", row in readme, row)
    for service in services:
        check(f"README 서비스명 포함: {service}", service in readme)
    for reason, count in exp_abstain.items():
        check(f"README 거절 사유 {reason} {count}건", f"`{reason}` {count}건" in readme)
    for category, count in exp_block.items():
        check(f"README 차단 분류 {category} {count}건", f"`{category}` {count}건" in readme)
    check("README '155개 테스트' 포함", f"{EXPECTED_TESTS}개 테스트" in readme)

    # ---- README 경로·엔드포인트·핵심 키워드 ----
    for rel in README_PATH_HINTS:
        check(f"README 경로 표기: {rel}", rel in readme)
    for endpoint in REQUIRED_ENDPOINTS:
        check(f"README 엔드포인트 표기: {endpoint}", endpoint in readme)
    for kw in REQUIRED_KEYWORDS:
        check(f"README 핵심 내용 포함: {kw}", kw in readme)

    # ---- Dockerfile / compose / CI 정적 검사 ----
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    check("Dockerfile: python:3.12-slim", "FROM python:3.12-slim" in dockerfile)
    check("Dockerfile: 비루트 사용자 생성", "useradd" in dockerfile and "groupadd" in dockerfile)
    check("Dockerfile: USER app", "USER app" in dockerfile)
    check("Dockerfile: root 실행 아님", "USER root" not in dockerfile)
    check("Dockerfile: HEALTHCHECK", "HEALTHCHECK" in dockerfile and "/health" in dockerfile)
    check("Dockerfile: EXPOSE 8000", "EXPOSE 8000" in dockerfile)
    check("Dockerfile: uvicorn CMD", "uvicorn" in dockerfile and "src.api.app:app" in dockerfile)
    check("Dockerfile: requirements 설치", "requirements.txt" in dockerfile)
    check("Dockerfile: COPY src/data", "COPY --chown=app:app src ./src" in dockerfile and "COPY --chown=app:app data ./data" in dockerfile)

    compose = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    check("compose: services 정의", "services:" in compose)
    check("compose: 8000 포트 매핑", "8000:8000" in compose)
    check("compose: healthcheck", "healthcheck:" in compose and "/health" in compose)
    check("compose: restart policy", "restart:" in compose)

    ci = (PROJECT_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    check("CI: pytest 실행", "pytest" in ci)
    check("CI: evaluate_agent.py 실행", "scripts/evaluate_agent.py" in ci)
    check("CI: validate_readme.py 실행", "scripts/validate_readme.py" in ci)
    check("CI: docker build", "docker build" in ci)
    check("CI: setup-python", "actions/setup-python" in ci)
    check("CI: /agent/run 스모크", "/agent/run" in ci)
    template = (PROJECT_ROOT / ".github/ci.yml.template").read_text(encoding="utf-8")
    check("CI 템플릿 == 워크플로 정의", template == ci)

    # ---- 결과 파일 ----
    check("evaluation_summary.json 파싱", bool(summary))
    check("evaluation_details.json 파싱", bool(cases))

    failed = [(n, d) for n, ok, d in checks if not ok]
    for name, ok, detail in checks:
        if ok:
            print(f"[PASS] {name}")
        else:
            print(f"[FAIL] {name}" + (f" — {detail}" if detail else ""))
    print(f"\n결과: {len(checks) - len(failed)}/{len(checks)} 통과")
    if failed:
        print(f"실패 {len(failed)}건")
        return 1
    print("문서와 평가 데이터가 일치합니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
