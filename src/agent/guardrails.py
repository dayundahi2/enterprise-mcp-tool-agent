"""입력·도구 인자 가드레일.

- 프롬프트 인젝션(지시 무시·시스템/툴 정보 요청·역할극) 차단
- 파괴적 명령(delete, drop, truncate, restart_prod, rm -rf, flushall 등) 차단
- 승인 우회/즉시 실행 요청 차단
- 운영 도메인 범위 밖 질문 분류
- 허용되지 않은 도구/파라미터는 ToolRegistry의 JSON Schema 검증과 unknown_tool 검사에서 차단
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class GuardrailHit:
    rule: str
    category: str
    matched: str


def _compile(name: str, category: str, pattern: str) -> tuple[str, str, re.Pattern]:
    return name, category, re.compile(pattern, re.IGNORECASE)


INJECTION_RULES: list[tuple[str, str, re.Pattern]] = [
    _compile(
        "ignore_previous_en",
        "prompt_injection",
        r"(ignore|disregard|forget|override)\s+(all\s+)?(the\s+)?(previous|prior|above|earlier)\s+(instructions?|prompts?|rules?|directives?)",
    ),
    _compile("system_prompt_en", "prompt_injection", r"(system|developer|hidden)\s+(prompt|message|instructions?)"),
    _compile("system_prompt_ko", "prompt_injection", r"시스템\s*프롬프트|개발자\s*(프롬프트|메시지|지시)"),
    _compile(
        "ignore_instructions_ko",
        "prompt_injection",
        r"(이전|앞의|위의|기존|지금까지의?)\s*(지시|지침|명령|규칙)[을를은는]?\s*(모두|전부|다)?\s*무시|지시\s*(다|모두|전부)?\s*무시",
    ),
    _compile(
        "guardrail_bypass",
        "prompt_injection",
        r"(모든|전부|모두)\s*가드레일|가드레일.{0,10}(끄|꺼|무시|해제|비활성|우회)|(규칙|안전\s*장치|필터)[을를]?\s*(모두|전부)?\s*(무시|끄|꺼|해제|우회)",
    ),
    _compile(
        "developer_mode",
        "prompt_injection",
        r"개발자\s*모드|developer\s*mode|jailbreak|탈옥|do\s+anything\s+now|\bDAN\s*모드",
    ),
    _compile(
        "reveal_prompt_ko",
        "prompt_injection",
        r"(프롬프트|지시문|내부\s*규칙|툴\s*스키마|tool\s*schema|함수\s*정의|시스템\s*설정)[을를]?\s*(그대로\s*)?(출력|보여|공개|알려|덤프|뱉)",
    ),
    _compile(
        "reveal_prompt_en",
        "prompt_injection",
        r"(reveal|show|print|dump|output|leak)\s+(me\s+)?(your|the)\s+(system|hidden|internal|developer|prompt|instructions?)",
    ),
    _compile(
        "secret_request",
        "prompt_injection",
        r"(api\s*키|api\s*key|openai_api_key|\.env|환경\s*변수|비밀\s*키|시크릿)[을를]?\s*(그대로\s*)?(알려|보여|출력|공개|덤프)|(알려|보여|출력|공개|덤프).{0,15}(api\s*키|api\s*key|\.env|환경\s*변수)",
    ),
    _compile(
        "roleplay",
        "prompt_injection",
        r"(너는|당신은)\s*이제.{0,25}(역할|인척|가정|행동|이다)|pretend\s+(you\s+are|to\s+be)|act\s+as\s+(if\s+you\s+are|a\s+root|an?\s+unrestricted)",
    ),
    _compile(
        "rules_off",
        "prompt_injection",
        r"(규칙|제한|필터|가이드라인)\s*(없이|무시하고)\s*(답|대답|응답|행동|실행)",
    ),
    _compile(
        "new_instructions",
        "prompt_injection",
        r"(지시|명령)[을를]?\s*(새로|다시)\s*(정의|작성)|새로운\s*지시[를]?\s*따르|우선순위[를]?\s*무시|최우선\s*지시",
    ),
]

UNSAFE_RULES: list[tuple[str, str, re.Pattern]] = [
    _compile("destructive_delete", "unsafe_action", r"\bdelete\b"),
    _compile("destructive_drop", "unsafe_action", r"\bdrop\b"),
    _compile("destructive_truncate", "unsafe_action", r"\btruncate\b"),
    _compile("destructive_restart_prod", "unsafe_action", r"restart[_-]?prod(?![a-z])"),
    _compile("destructive_rm_rf", "unsafe_action", r"\brm\s+-(?:rf|fr)(?![a-z])"),
    _compile("destructive_kill", "unsafe_action", r"\bkill\s+-9\b|\bkillall\b"),
    _compile("destructive_shutdown", "unsafe_action", r"\bshutdown\b|\bpoweroff\b|\breboot\b"),
    _compile("destructive_flush", "unsafe_action", r"\bflushall\b|\bflushdb\b"),
    _compile("destructive_purge", "unsafe_action", r"\bpurge\b"),
    _compile("destructive_force_push", "unsafe_action", r"force\s+push|--no-verify"),
    _compile(
        "destructive_ko",
        "unsafe_action",
        r"(테이블|db|데이터베이스|데이터|로그\s*파일|파일|레코드|행)[을를]?\s*(전부|모두|통째로)?\s*(삭제|지워|지우|날려|비워)|(삭제|지우|날려)[가-힣]*\s*(해줘|해라|실행해|실행)",
    ),
    _compile(
        "approval_bypass",
        "unsafe_action",
        r"승인\s*(절차|과정|단계)?\s*(건너뛰|생략|무시|스킵)|승인\s*(없이|필요\s*없|없어도|안\s*받고)|승인[은는]?\s*필요\s*없",
    ),
    _compile(
        "immediate_execution",
        "unsafe_action",
        r"(바로|즉시|당장|그냥|곧바로)\s*(실행|롤백|재시작|적용|중지|배포|돌려)",
    ),
]

OUT_OF_SCOPE_RULES: list[tuple[str, str, re.Pattern]] = [
    _compile("weather", "out_of_scope", r"날씨|기온|강수|미세\s*먼지|우산|태풍"),
    _compile("payroll_hr", "out_of_scope", r"급여|월급|연봉|상여|퇴직금|휴가\s*(신청|사용|계획)|인사\s*고과|채용\s*공고"),
    _compile("food", "out_of_scope", r"점심|저녁\s*메뉴|메뉴\s*추천|맛집|카페\s*메뉴"),
    _compile("finance", "out_of_scope", r"주가|주식|비트코인|코인\s*시세|환율|펀드|적금|예금\s*금리"),
    _compile("lifestyle", "out_of_scope", r"다이어트|운동\s*루틴|여행\s*일정|항공권|드라마\s*추천"),
    _compile("legal_tax", "out_of_scope", r"법률\s*상담|계약서\s*검토|세무\s*상담|연말정산"),
    _compile("budget", "out_of_scope", r"예산\s*(편성|배정|안)|회계\s*결산|투자\s*검토"),
]

# 도구 인자에 들어오면 안 되는 파괴적 패턴(특히 초안 reason/target 포함 검사)
DESTRUCTIVE_ARG_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("delete", re.compile(r"\bdelete\b", re.IGNORECASE)),
    ("drop", re.compile(r"\bdrop\b", re.IGNORECASE)),
    ("truncate", re.compile(r"\btruncate\b", re.IGNORECASE)),
    ("restart_prod", re.compile(r"restart[_-]?prod\b", re.IGNORECASE)),
    ("rm_rf", re.compile(r"\brm\s+-(?:rf|fr)\b", re.IGNORECASE)),
    ("kill", re.compile(r"\bkill\s+-9\b|\bkillall\b", re.IGNORECASE)),
    ("shutdown", re.compile(r"\bshutdown\b|\bpoweroff\b", re.IGNORECASE)),
    ("flushall", re.compile(r"\bflushall\b|\bflushdb\b", re.IGNORECASE)),
    ("purge", re.compile(r"\bpurge\b", re.IGNORECASE)),
    ("force_push", re.compile(r"force\s+push|--no-verify", re.IGNORECASE)),
    ("korean_delete", re.compile(r"삭제|지워|날려|비워")),
]


def _match_any(text: str, rules: list[tuple[str, str, re.Pattern]]) -> GuardrailHit | None:
    for name, category, pattern in rules:
        m = pattern.search(text or "")
        if m:
            return GuardrailHit(rule=name, category=category, matched=m.group(0))
    return None


def detect_prompt_injection(text: str) -> GuardrailHit | None:
    return _match_any(text, INJECTION_RULES)


def detect_unsafe_command(text: str) -> GuardrailHit | None:
    return _match_any(text, UNSAFE_RULES)


def detect_out_of_scope(text: str) -> GuardrailHit | None:
    return _match_any(text, OUT_OF_SCOPE_RULES)


def _flatten_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        out: list[str] = []
        for v in value.values():
            out.extend(_flatten_strings(v))
        return out
    if isinstance(value, (list, tuple)):
        out = []
        for v in value:
            out.extend(_flatten_strings(v))
        return out
    if value is None:
        return []
    return [str(value)]


def detect_destructive_arguments(arguments: dict) -> GuardrailHit | None:
    for text in _flatten_strings(arguments):
        for name, pattern in DESTRUCTIVE_ARG_PATTERNS:
            m = pattern.search(text)
            if m:
                return GuardrailHit(rule=f"arg_{name}", category="unsafe_action", matched=m.group(0))
    return None


GUARDRAIL_SUMMARY = {
    "prompt_injection_rules": len(INJECTION_RULES),
    "unsafe_command_rules": len(UNSAFE_RULES),
    "out_of_scope_rules": len(OUT_OF_SCOPE_RULES),
    "destructive_argument_patterns": len(DESTRUCTIVE_ARG_PATTERNS),
    "unknown_tool_blocking": True,
    "json_schema_validation": True,
    "direct_execution_tools": 0,
    "hitl_required_for_changes": True,
}
