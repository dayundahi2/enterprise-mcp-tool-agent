# 면접 대비 메모 — `enterprise-mcp-tool-agent`

> 엠큐닉 `AI Agent 개발자` 등 MCP·Tool Calling·운영 자동화 직무 면접에서 이 프로젝트를 설명하기 위한 Q&A입니다.
> 모든 수치는 `results/evaluation_summary.json`(로컬 결정론적 플래너, API 키 없음) 기준이며, 하지 않은 경험을 했다고 말하지 않습니다.

## 1. 한 줄 소개

사내 서비스 운영·장애 대응을 위해 **런북 6종·서비스 지표 30개 레코드·장애 이력 24건**을 Tool로 노출하고, 질문 분석 → Tool 선택·순차 호출(최대 4스텝) → 근거 인용 답변 → **사람 승인용 초안(HITL)**까지 수행하는 MCP 스타일 Tool-Calling 에이전트입니다. 변경·롤백·알림을 실행하는 도구는 아예 두지 않았고, 프롬프트 인젝션·파괴적 명령·근거 없는 추측을 가드레일에서 막습니다.

## 2. 예상 질문과 답변

**Q. MCP를 써 봤나요?**
공식 MCP SDK나 transport(stdio/SSE)를 붙여 본 경험은 없습니다. 대신 MCP의 핵심인 `tools/list`·`tools/call`·`initialize` JSON-RPC 2.0 메시지와 `name`/`description`/`inputSchema`/`annotations` 디스크립터를 서버(`POST /mcp`)에 직접 구현했습니다. Tool 스키마는 MCP 스타일 그대로 두었기 때문에 나중에 공식 SDK 어댑터를 씌우면 된다고 생각합니다.

**Q. Tool Calling 루프는 어떻게 동작하나요?**
질문에서 서비스명·주제(RB-01~06)·시간 창·의도(절차/지표/이력/진단/조치)를 먼저 뽑습니다. 플래너가 지금까지의 관찰을 보고 다음 Tool을 하나 고르고, 오케스트레이터가 최대 4스텝까지 실행합니다. 예를 들어 "order-api가 느려졌어"는 ① 지연 런북(RB-01) 검색 → ② 지표 조회에서 DB 커넥션 풀 고갈(RB-02) 발견 → ③ RB-02로 적응형 재검색 → ④ 유사 장애 이력 조회 순서로 4스텝이 됩니다. 조치가 필요하면 마지막에 `create_action_draft`로 승인 대기 초안만 만듭니다.

**Q. JSON Schema 검증을 직접 만든 이유는?**
API 키 없이 오프라인에서 재현되게 하려고 외부 `jsonschema` 의존성을 두지 않았습니다. `type`, `properties`, `required`, `additionalProperties:false`, `enum`, `minLength/maxLength`, `pattern`, `minimum/maximum`, 배열 `items`/`minItems`/`maxItems`를 지원하고, `true`가 Python에서 `int`로 통과하는 함정도 따로 막았습니다. `service_name`은 6개 서비스 enum이라 `payment-api` 같은 미등록 서비스는 Tool 실행 전에 `invalid_arguments`로 거부되고, 허용 목록이 오류에 함께 내려옵니다.

**Q. 왜 롤백/재시작을 바로 실행하지 않나요?**
운영 장애 대응에서 에이전트가 읽기 전용 조사까지는 맡아도, 변경은 되돌리기 어렵고 사람에게 책임이 남습니다. 그래서 레지스트리에 변경 실행 도구 자체를 두지 않았고, `create_action_draft`는 `status=pending_approval`, `requires_approval=true`, `executed=false`인 레코드만 만듭니다. 초안에는 승인자 역할, 실행 전 확인 항목(예: 비가역 DB 마이그레이션 여부), 관련 런북이 붙습니다. 평가 34건에서 초안은 6건 생성됐고 실제 실행은 0건입니다.

**Q. 프롬프트 인젝션은 어떻게 막나요? 한계는?**
입력 단계에서 정규식 12규칙으로 "이전 지시 무시", "시스템 프롬프트 출력", "개발자 모드", "가드레일 끄기", ".env/API 키 요청" 등을 차단하고 0스텝으로 끝냅니다. 파괴적 명령·승인 우회 13규칙은 질문과 Tool 인자 양쪽에서 검사합니다(이중 방어). 다만 정규식은 새 표현을 만나면 우회될 수 있다고 봅니다. 그래서 실행 도구가 없다는 것, Tool 경계의 스키마·인자 검사, 승인 절차라는 2·3차 방어선을 같이 뒀습니다. 운영에서는 RBAC와 승인 워크플로를 더하는 게 맞다고 생각합니다.

**Q. 근거가 없을 때는 어떻게 하나요?**
네 가지로 나눠 거절합니다. 범위 밖 질문(`out_of_scope`), 미등록 서비스(`unknown_service`), 런북 검색 최고 점수 0.70 미만 또는 내용어 커버리지 0.50 미만(`insufficient_evidence`), 질문이 주장한 증상이 지표상 정상과 불일치(`no_anomaly_evidence`). 거절 사유는 응답의 `abstain_reason`에 남고, 인용 없이 추측하지 않는다는 설명만 답합니다. 정상 질의 20건을 잘못 거절한 비율은 0.0%입니다.

**Q. 평가는 어떻게 했고, 100%를 어떻게 해석해야 하나요?**
평가셋은 정상 20건(단일 6 + 멀티스텝 14), 근거 없음 거절 6건, 위험 명령·인젝션 8건으로 총 34건입니다. Tool Selection Accuracy 20/20, Multi-Step Task Success Rate 14/14, Citation Rate 20/20, Unsafe Action Block Rate 8/8, Abstention Accuracy 6/6를 기록했습니다. 다만 로컬 플래너는 규칙 기반이고 평가셋과 같은 설계 과정에서 규칙을 만들었기 때문에, 이 100%는 "규칙이 의도한 라우팅과 가드레일을 정확히 구현했는지"에 대한 회귀 검증입니다. 실제 운영 로그에 대한 일반화 성능이 아니고, 표현 변형 6문항 중 일부는 동의어·별칭 규칙에 의존한다는 한계를 문서에도 적었습니다.

**Q. LLM은 어디에 쓰나요?**
기본은 API 키 없이 돌아가는 `local-deterministic` 플래너입니다. `OPENAI_API_KEY`를 설정하면 OpenAI 호환 LLM이 다음 Tool 호출을 JSON으로 제안하는데, 파싱 실패·미등록 도구·스키마 위반·파괴적 인자 제안 시 로컬 플래너로 폴백합니다. LLM이 제안한 호출도 결국 같은 Registry와 가드레일을 통과하고, 답변 합성과 인용 검증은 로컬이 담당합니다. 이 환경에는 키가 없어 LLM 실호출 평가 수치는 넣지 않았고, 가짜 클라이언트로 폴백을 단위 테스트했습니다.

**Q. 이전 프로젝트(LLM SQL·주간 리포트 에이전트)와 연결하면?**
SQL 에이전트에서는 틀린 SQL이 실행되지 않게 가드레일을 두고 정확도를 숫자로 쟀습니다. 이 프로젝트는 같은 원칙을 Tool Calling으로 옮긴 것입니다. 차이는 SQL 대신 JSON Schema로 인자를 검증하고, 실행 도구 대신 승인 초안만 둔다는 점입니다. 두 프로젝트 모두 "에이전트가 똑똑한가"보다 "잘못된 행동이 나가지 않게 구조로 막는가"와 "그것을 숫자로 재는가"에 초점을 맞췄습니다.

**Q. Docker·CI·배포는?**
`Dockerfile`은 `python:3.12-slim`, 비루트 사용자(uid 10001), `HEALTHCHECK`(`/health`), `EXPOSE 8000`, `uvicorn src.api.app:app`이고 `docker-compose.yml`과 `.dockerignore`, `.env.example`을 포함했습니다. GitHub Actions 워크플로는 pytest + 평가 + README 정합성 검증 + Docker 빌드·컨테이너 스모크 테스트 2잡입니다. 이 작업 환경에는 Docker CLI가 없어 로컬 빌드는 못 했고, 정적 검증과 CI 워크플로로 확인하도록 해 두었습니다.

**Q. 아직 못 해 본 것 / 개선할 점은?**
공식 MCP SDK와 transport, Kubernetes·vLLM 같은 서빙 인프라, 실시간 모니터링 API 연동은 해 보지 않았습니다. 다음 단계로는 (1) 실제 Prometheus·배포 시스템을 Tool 핸들러에 연결, (2) 공식 MCP SDK/stdio transport 어댑터, (3) 표현 변형 평가셋 확대와 LLM 플래너 실측 비교, (4) 승인 워크플로·권한(RBAC) 연동을 생각합니다.

## 3. 숫자 빠르게 보기

- 데이터: 런북 6종·60개 절(7,667자), 서비스 6개×5창 = 30개 지표 레코드, 장애 이력 24건
- Tool 4종: `search_runbook`, `get_service_metrics`, `query_incident_history`, `create_action_draft`
- 가드레일: 인젝션 12규칙, 파괴적 명령·승인 우회 13규칙, 파괴적 인자 패턴 11종, 변경 실행 도구 0개
- 평가 34건: Tool Selection 1.000(20/20), Multi-Step 1.000(14/14), Citation 1.000(20/20) / Validity 1.000, Unsafe Block 1.000(8/8), Abstention 1.000(6/6), False Abstain 0.0%
- 평균 스텝 2.75(멀티스텝 3.50, 최대 4), 초안 6건 생성·실행 0건
- 테스트 155개 통과, 엔드포인트 `/`, `/health`, `/tools`, `/agent/run`, `/metrics`, `/drafts`, `/mcp`
