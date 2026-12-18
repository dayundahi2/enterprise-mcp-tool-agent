"""질문 분석기: 서비스·주제(런북)·시간 창·의도·키워드를 결정론적으로 추출한다."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .text_utils import apply_synonyms, normalize_text

KNOWN_SERVICES = [
    "api-gateway",
    "order-api",
    "search-api",
    "catalog-api",
    "notification-worker",
    "auth-service",
]

SERVICE_ALIASES: dict[str, list[str]] = {
    "api-gateway": ["api-gateway", "api gateway", "apigw", "게이트웨이", "gateway"],
    "order-api": ["order-api", "order api", "주문 api", "주문-api", "주문 서비스", "주문서비스"],
    "search-api": ["search-api", "search api", "검색 api", "검색-api", "검색 서비스", "검색서비스"],
    "catalog-api": ["catalog-api", "catalog api", "카탈로그 api", "카탈로그-api", "카탈로그 서비스", "카탈로그서비스"],
    "notification-worker": [
        "notification-worker",
        "notification worker",
        "알림 워커",
        "알림워커",
        "알림 서비스",
        "알림서비스",
        "notification",
    ],
    "auth-service": ["auth-service", "auth service", "인증 서비스", "인증서비스", "로그인 서비스", "auth"],
}

RUNBOOK_TITLES = {
    "RB-01": "API 응답 지연 (p99 상승)",
    "RB-02": "DB 커넥션 풀 고갈",
    "RB-03": "배포 후 오류율 급증·롤백",
    "RB-04": "API Rate Limit(429) 폭주",
    "RB-05": "캐시(Redis) 장애·메모리 압박",
    "RB-06": "메시지 큐 적체 (Consumer Lag)",
}

# 날짜별 검색 질의(적응형 재검색에 사용)
RUNBOOK_TOPIC_QUERIES = {
    "RB-01": "API 응답 지연 p99 상승 latency",
    "RB-02": "DB 커넥션 풀 고갈 connection pool",
    "RB-03": "배포 후 오류율 급증 롤백 deployment rollback",
    "RB-04": "API Rate Limit 429 폭주 rate limit",
    "RB-05": "캐시 Redis 장애 메모리 압박 eviction hit rate",
    "RB-06": "메시지 큐 적체 Consumer Lag queue backlog",
}

# 주제별 키워드 (apply_synonyms 적용된 텍스트 기준)
TOPIC_KEYWORDS: dict[str, list[str]] = {
    "RB-02": ["커넥션풀", "커넥션", "db pool", "connection pool", "connection-pool", "풀 고갈", "커넥션 누수"],
    "RB-03": ["롤백", "배포 후", "배포 직후", "배포에서", "배포 회귀", "카나리", "canary", "deploy", "릴리즈", "v2.14"],
    "RB-04": ["429", "레이트리밋", "rate limit", "rate-limit", "too many requests", "쿼터", "quota"],
    "RB-05": ["캐시", "redis", "히트율", "eviction", "이빅션", "메모리 압박", "hot key", "ttl"],
    "RB-06": ["consumer lag", "consumer_lag", "consumer", "kafka", "메시지 큐", "큐 적체", "적체", "백로그", "backlog", "dlq"],
    "RB-01": ["지연", "latency", "타임아웃", "timeout", "p99", "p95", "응답 시간", "응답시간", "응답이"],
}

TOPIC_PRIORITY = ["RB-02", "RB-03", "RB-04", "RB-05", "RB-06", "RB-01"]

# 서비스명처럼 생겼지만 등록되지 않은 이름(payment-api 등)을 찾기 위한 패턴
_UNKNOWN_SERVICE_RE = re.compile(r"(?<![a-z0-9-])([a-z][a-z0-9]*(?:-[a-z0-9]+)+)(?![a-z0-9-])")
_UNKNOWN_SERVICE_SUFFIXES = ("-api", "-service", "-worker", "-gateway", "-server", "-db", "-cache", "-cluster", "-scheduler")
_INFRA_WHITELIST = {
    "rate-limit",
    "connection-pool",
    "read-only",
    "on-call",
    "too-many-requests",
    "api-key",
    "retry-after",
    "post-mortem",
    "tool-calling",
    "mcp-style",
    "cli-tool",
}


@dataclass
class QueryAnalysis:
    query: str
    normalized: str
    searchable: str  # 동의어 정규화 텍스트
    service: str | None = None
    unknown_service: str | None = None
    topics: list[str] = field(default_factory=list)
    primary_topic: str | None = None
    window: str = "15m"
    wants_history: bool = False
    wants_action: bool = False
    action_type_hint: str | None = None
    is_procedure_question: bool = False
    current_signal: bool = False
    is_runbook_only: bool = False
    is_metrics_only: bool = False
    is_history_only: bool = False
    metric_words: list[str] = field(default_factory=list)
    cause_words: list[str] = field(default_factory=list)

    @property
    def has_known_service(self) -> bool:
        return self.service is not None

    @property
    def intent(self) -> str:
        if self.unknown_service and not self.service:
            return "unknown_service"
        if self.is_runbook_only:
            return "runbook_only"
        if self.is_metrics_only:
            return "metrics_only"
        if self.is_history_only:
            return "history_only"
        if self.wants_action:
            return "action"
        if self.topics:
            return "diagnosis"
        if self.service:
            return "health"
        return "general"


def _alias_position(text: str, alias: str) -> int:
    alias_l = alias.lower()
    if re.fullmatch(r"[a-z0-9 -]+", alias_l):
        # 영문 별칭은 앞뒤에 영문/숫자/하이픈이 붙지 않을 때만 매칭(한국어 조사는 허용)
        m = re.search(rf"(?<![a-z0-9-]){re.escape(alias_l)}(?![a-z0-9-])", text)
        return m.start() if m else -1
    m = re.search(re.escape(alias_l), text)
    return m.start() if m else -1


def detect_service(text: str) -> str | None:
    best: tuple[int, str] | None = None
    for service, aliases in SERVICE_ALIASES.items():
        for alias in aliases:
            pos = _alias_position(text, alias)
            if pos >= 0 and (best is None or pos < best[0]):
                best = (pos, service)
    return best[1] if best else None


def detect_unknown_service(text: str, known_service: str | None) -> str | None:
    if known_service:
        return None
    for m in _UNKNOWN_SERVICE_RE.finditer(text):
        token = m.group(1)
        if token in KNOWN_SERVICES or token in _INFRA_WHITELIST:
            continue
        if any(token.endswith(suf) for suf in _UNKNOWN_SERVICE_SUFFIXES):
            return token
    return None


def detect_topics(searchable: str) -> list[str]:
    matched: list[tuple[int, str]] = []
    for rb, keywords in TOPIC_KEYWORDS.items():
        positions = [searchable.find(k) for k in keywords if k in searchable]
        if positions:
            matched.append((min(positions), rb))
    matched.sort(key=lambda x: x[0])
    ordered = [rb for _, rb in matched]
    # 구체 주제(RB-02~06)를 RB-01(일반 지연)보다 우선
    specific = [rb for rb in ordered if rb != "RB-01"]
    general = [rb for rb in ordered if rb == "RB-01"]
    return specific + general


def detect_window(normalized: str, default_window: str = "15m") -> str:
    checks = [
        (r"(?<!\d)15\s*분|(?<![a-z0-9])15m(?![a-z0-9])", "15m"),
        (r"(?<!\d)5\s*분|(?<![a-z0-9])5m(?![a-z0-9])", "5m"),
        (r"(?:1|한)\s*시간|(?<!\d)60\s*분|(?<![a-z0-9])1h(?![a-z0-9])", "1h"),
        (r"6\s*시간|여섯\s*시간|(?<![a-z0-9])6h(?![a-z0-9])", "6h"),
        (r"24\s*시간|하루|(?<!\d)1\s*일|(?<![a-z0-9])24h(?![a-z0-9])", "24h"),
    ]
    for pattern, window in checks:
        if re.search(pattern, normalized):
            return window
    return default_window


def detect_action_hint(searchable: str) -> str | None:
    if any(k in searchable for k in ["롤백", "rollback"]):
        return "rollback_deploy"
    if any(k in searchable for k in ["에스컬레이션", "온콜"]):
        return "escalate_oncall"
    if any(k in searchable for k in ["재시작", "restart"]):
        return "restart_service"
    if any(k in searchable for k in ["증설", "스케일", "scale"]):
        return "scale_out"
    if any(k in searchable for k in ["레이트리밋", "429", "쿼터", "quota", "한도 정책"]):
        return "enable_rate_limit"
    return None


def analyze_query(query: str, default_window: str = "15m") -> QueryAnalysis:
    normalized = normalize_text(query)
    searchable = apply_synonyms(normalized)

    service = detect_service(normalized)
    unknown_service = detect_unknown_service(normalized, service)
    topics = detect_topics(searchable)
    primary_topic = topics[0] if topics else None
    window = detect_window(normalized, default_window)

    history_words = ["과거", "이력", "비슷한", "유사", "예전", "재발", "전례", "히스토리", "incident"]
    wants_history = any(w in normalized for w in history_words)

    action_words = [
        "초안",
        "승인 요청",
        "승인받을",
        "승인 받을",
        "에스컬레이션해",
        "온콜 불러",
        "롤백해줘",
        "재시작해줘",
        "증설해줘",
        "알림 보내",
    ]
    wants_action = any(w in normalized for w in action_words)
    action_hint = detect_action_hint(searchable)

    procedure_words = ["절차", "런북", "매뉴얼", "대응 방법", "어떻게 대응", "주의사항"]
    is_procedure = any(w in normalized for w in procedure_words)

    current_words = ["지금", "현재", "최근", "방금", "오늘", "지표", "상태", "원인", "이상한지", "확인하고", "확인해줘", "밀리고", "올랐어"]
    current_signal = any(w in normalized for w in current_words)

    metric_words_found = [w for w in ["지표", "메트릭", "수치", "몇 건", "얼마", "p99", "에러율", "rps", "상태", "현황", "정상인지", "정상이야"] if w in normalized]
    cause_words_found = [w for w in ["원인", "왜", "이유", "어째서", "왜 이러"] if w in normalized]

    is_runbook_only = is_procedure and not current_signal and not wants_history and not wants_action
    is_metrics_only = (
        bool(metric_words_found)
        and not cause_words_found
        and not wants_history
        and not wants_action
        and not is_procedure
    )
    diagnosis_words = ["원인", "지금", "현재", "최근", "상태", "이상한지", "확인", "지표", "대응", "조치", "초안", "런북", "절차", "올랐", "밀리고", "났어"]
    is_history_only = wants_history and not any(w in normalized for w in diagnosis_words) and not wants_action

    return QueryAnalysis(
        query=query,
        normalized=normalized,
        searchable=searchable,
        service=service,
        unknown_service=unknown_service,
        topics=topics,
        primary_topic=primary_topic,
        window=window,
        wants_history=wants_history,
        wants_action=wants_action,
        action_type_hint=action_hint,
        is_procedure_question=is_procedure,
        current_signal=current_signal,
        is_runbook_only=is_runbook_only,
        is_metrics_only=is_metrics_only,
        is_history_only=is_history_only,
        metric_words=metric_words_found,
        cause_words=cause_words_found,
    )
