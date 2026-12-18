"""한국어 운영 도메인 경량 토크나이저.

외부 형태소 분석기 없이 규칙 기반으로 동작한다.
- 조사·어미 제거 어간 토큰
- 한글 단어 내부 문자 바이그램(복합명사 부분 일치 보완)
- 운영 용어 동의 표현 정규화(예: "응답이 느려졌어" → "지연")
- 영문 서비스명/수치 토큰 유지(order-api, p99, 429)
"""

from __future__ import annotations

import re
import unicodedata

_MULTI_SUFFIXES = sorted(
    [
        "에서는", "으로는", "까지는", "부터는", "에서도", "에게는", "이라고", "이라는",
        "하십니까", "습니까", "입니다", "합니다", "됩니다", "이었다", "였다", "이며",
        "이고", "이면", "하면", "하는", "되는", "있는", "없는", "하여", "되어", "하고",
        "되고", "인가요", "하나요", "되나요", "인데요", "는데요", "은데요",
        "어요", "아요", "해요", "예요", "이에요", "에서", "으로", "까지", "부터",
        "에게", "보다", "처럼", "같이", "이나", "라도", "라고", "라는", "마다",
        "밖에", "조차", "마저", "대로", "면서", "지만", "해서", "하다", "되다",
        "이다", "있다", "없다", "는다", "난다", "한다", "된다", "인지", "던데",
        "는데", "은데", "까요", "나요", "어서", "아서", "여서", "하거나", "되거나",
        "이거나", "거나", "되면", "하였", "되었", "하려면", "하려고", "하려는",
        "하는지", "되는지", "않으면", "않고", "않는", "않다", "않아", "않은",
        "하도록", "있도록", "했는", "했던", "났을", "올랐어", "올랐", "났어",
        "느린데", "느려졌어", "느려졌", "밀리고", "있다면", "했을", "대비해",
    ],
    key=len,
    reverse=True,
)
_SINGLE_SUFFIXES = ["은", "는", "이", "가", "을", "를", "의", "에", "로", "와", "과", "도", "만", "나"]

_TOKEN_RE = re.compile(
    r"\d[\d,]*(?:\.\d+)?\s*(?:%|ms|초|건|분|시간|개|회|rps|m|h)?"
    r"|[a-z][a-z0-9]*(?:-[a-z0-9]+)*"
    r"|[가-힣]+"
)

# 검색·커버리지 계산에서 제외할 범용어(어간 기준).
STOPWORDS = {
    "어떻게", "어떤", "얼마", "얼마나", "언제", "어디", "어느", "무엇", "뭐", "뭐야", "뭐지", "몇",
    "왜", "누가", "하는", "되는", "있는", "없는", "하다", "되다", "이다", "있다", "없다",
    "경우", "때문", "것", "수", "등", "및", "또는", "그", "이", "저", "좀", "더", "잘", "안",
    "못", "또", "그리고", "하지만", "그러나", "그럼", "대한", "대해", "관한", "관련", "위한",
    "따라", "알려줘", "알려", "궁금해", "궁금", "해줘", "보여줘", "있어", "있나요",
    "하나요", "되나요", "인가요", "일까요", "할까요", "될까요", "인지", "인데", "는데",
    "다음", "내용", "사항", "기준", "한다", "된다", "이다", "않는다", "아니라", "다만",
    "혹은", "내", "제가", "해야", "하지", "하고", "하면", "하여", "각각", "정말", "진짜",
    "원인", "이유", "지금", "현재", "최근", "오늘", "이번", "어때", "확인", "확인해줘",
    "확인하고", "대응", "조치", "절차", "방법", "표준", "장애", "문제", "이상", "이상한지",
    "정리해줘", "정리", "함께", "보고", "까지", "부터", "에서", "으로", "에게", "보다",
    "처럼", "같이", "통해", "위해", "한번", "다시", "거야", "건지", "같아", "줘", "줄",
    "때", "시", "게", "도", "만", "와", "과", "은", "는", "이", "가", "을", "를", "의",
    "에", "로", "입니다", "합니다", "됩니다", "기준", "서비스", "시스템",
    "났을", "올랐어", "올랐", "났어", "했어", "했는데", "있는데", "하는데", "인데",
    "한", "된", "할", "될", "같은", "이런", "그런", "저런", "있을", "한다고", "한다는데",
    "라고", "다고", "보고", "까지", "정도", "수준", "부분", "내용", "말씀",
    "너무", "많이", "나오", "갑자기", "찾아줘", "비슷한", "과거", "상태", "유사",
    "런북", "지표", "이력", "온다", "생겨", "있다는데", "하던데", "이라는데",
    "이고", "이며", "여서", "라서", "해서", "니까",
    "please", "the", "is", "are", "what", "how", "to", "a", "an", "of", "in", "on", "and", "or",
}

_KEEP_SINGLE_CHARS = {"앱", "돈", "큐", "풀", "db"}

# 운영 도메인 구어체/유사 표현 정규화.
_SYNONYM_RULES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"느리[가-힣]*|느려[가-힣]*|느린[가-힣]*|슬로우"), "지연"),
    (re.compile(r"데이터\s*베이스|데이터베이스"), "db"),
    (re.compile(r"커넥션\s*풀|커넥션풀|connection\s*-?\s*pool|db\s*pool"), "커넥션풀"),
    (re.compile(r"레이트\s*리밋|레이트리밋|rate\s*-?\s*limit"), "레이트리밋"),
    (re.compile(r"호출\s*제한|요청\s*제한|속도\s*제한"), "레이트리밋"),
    (re.compile(r"레디스"), "redis"),
    (re.compile(r"카프카"), "kafka"),
    (re.compile(r"컨슈머"), "consumer"),
    (re.compile(r"밀리[가-힣]*|밀린[가-힣]*|밀리고|적체되[가-힣]*"), "적체"),
    (re.compile(r"히트\s*율|hit\s*rate"), "히트율"),
    (re.compile(r"오류율|error\s*rate"), "에러율"),
    (re.compile(r"롤백|rollback"), "롤백"),
    (re.compile(r"증설|스케일\s*아웃|scale\s*-?\s*out"), "증설"),
    (re.compile(r"에스컬레이션|escalation"), "에스컬레이션"),
    (re.compile(r"재시작|restart"), "재시작"),
    (re.compile(r"메트릭|metrics?"), "지표"),
    (re.compile(r"타임\s*아웃|timeout"), "타임아웃"),
    (re.compile(r"(?<!\d)15\s*분"), "15m"),
    (re.compile(r"(?<!\d)5\s*분"), "5m"),
    (re.compile(r"(?:1|한)\s*시간|(?<!\d)60\s*분"), "1h"),
    (re.compile(r"6\s*시간|여섯\s*시간"), "6h"),
    (re.compile(r"24\s*시간|하루|(?<!\d)1\s*일"), "24h"),
]


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "").lower()).strip()


def apply_synonyms(text: str) -> str:
    norm = normalize_text(text)
    for pattern, replacement in _SYNONYM_RULES:
        norm = pattern.sub(f" {replacement} ", norm)
    return re.sub(r"\s+", " ", norm).strip()


def strip_suffix(word: str) -> str:
    if len(word) < 3 or not re.fullmatch(r"[가-힣]+", word):
        return word
    for suf in _MULTI_SUFFIXES:
        if word.endswith(suf) and len(word) - len(suf) >= 1:
            stem = word[: -len(suf)]
            if len(stem) >= 2 or (len(stem) == 1 and len(suf) >= 2):
                return stem
    for suf in _SINGLE_SUFFIXES:
        if word.endswith(suf) and len(word) - len(suf) >= 2:
            return word[:-1]
    return word


def char_bigrams(word: str) -> list[str]:
    if len(word) < 2:
        return []
    return [word[i : i + 2] for i in range(len(word) - 1)]


def word_stems(text: str, drop_stopwords: bool = True) -> list[str]:
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall(apply_synonyms(text)):
        raw = raw.strip(".,")
        if not raw:
            continue
        if raw[0].isdigit():
            tok = raw.replace(" ", "")
            if drop_stopwords and tok in STOPWORDS:
                continue
            tokens.append(tok)
            continue
        if re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", raw):
            stem = raw
        elif re.fullmatch(r"[가-힣]+", raw):
            stem = strip_suffix(raw)
        else:
            stem = raw
        if drop_stopwords and (stem in STOPWORDS or raw in STOPWORDS):
            continue
        if len(stem) == 1 and not stem.isdigit() and stem not in _KEEP_SINGLE_CHARS:
            continue
        tokens.append(stem)
    return tokens


def lexical_tokens(text: str) -> list[str]:
    """BM25용: 어간 + 어간의 문자 바이그램(한글 3글자 이상)."""
    out: list[str] = []
    for raw in _TOKEN_RE.findall(apply_synonyms(text)):
        raw = raw.strip(".,")
        if not raw:
            continue
        if raw[0].isdigit():
            out.append(raw.replace(" ", ""))
            continue
        if re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", raw):
            if raw not in STOPWORDS:
                out.append(raw)
            continue
        if re.fullmatch(r"[가-힣]+", raw):
            stem = strip_suffix(raw)
            if stem in STOPWORDS or raw in STOPWORDS:
                continue
            if len(stem) == 1 and stem not in _KEEP_SINGLE_CHARS:
                continue
            out.append(stem)
            if len(stem) >= 3:
                out.extend(char_bigrams(stem))
            continue
        out.append(raw)
    return out


def vector_tokens(text: str) -> list[str]:
    """TF-IDF 벡터용: 어간 + 문자 2·3그램 + 단어 바이그램."""
    norm = apply_synonyms(text)
    stems = word_stems(norm)
    toks: list[str] = ["w:" + s for s in stems]
    compact = re.sub(r"[^가-힣a-z0-9]", "", norm)
    for n in (2, 3):
        for i in range(len(compact) - n + 1):
            toks.append(f"c{n}:{compact[i : i + n]}")
    for a, b in zip(stems, stems[1:]):
        toks.append(f"b:{a}_{b}")
    return toks


def content_terms(text: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for tok in word_stems(text):
        if tok in seen:
            continue
        seen.add(tok)
        out.append(tok)
    return out


def term_in_terms(term: str, terms: set[str]) -> bool:
    if term in terms:
        return True
    if len(term) < 2:
        return False
    for t in terms:
        if len(t) >= 2 and (term in t or t in term):
            return True
    return False


def match_content_terms(query_terms: list[str], evidence_terms: set[str]) -> tuple[list[str], list[str]]:
    matched = [t for t in query_terms if term_in_terms(t, evidence_terms)]
    missing = [t for t in query_terms if t not in matched]
    return matched, missing
