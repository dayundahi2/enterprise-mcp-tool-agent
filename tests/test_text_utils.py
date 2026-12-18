from src.agent.text_utils import (
    apply_synonyms,
    content_terms,
    lexical_tokens,
    match_content_terms,
    strip_suffix,
    term_in_terms,
    vector_tokens,
    word_stems,
)


def test_synonyms_ops_language():
    assert "지연" in apply_synonyms("응답이 갑자기 느려졌어")
    assert "커넥션풀" in apply_synonyms("DB 커넥션 풀 상태")
    assert "레이트리밋" in apply_synonyms("호출 제한이 몇 건")
    assert "redis" in apply_synonyms("레디스 메모리")
    assert "consumer" in apply_synonyms("컨슈머 lag")
    assert "적체" in apply_synonyms("알림이 밀리고 있어")


def test_window_synonyms_do_not_corrupt_numbers():
    assert apply_synonyms("최근 15분") .strip() == "최근 15m"
    assert apply_synonyms("최근 5분").strip() == "최근 5m"
    assert "15m" in apply_synonyms("최근 15분 지표")
    assert "최근 5m" not in apply_synonyms("최근 15분 지표")
    assert "5m" not in word_stems("최근 15분 지표")


def test_strip_suffix_keeps_short_stems():
    assert strip_suffix("커넥션을") == "커넥션"
    assert strip_suffix("지연이") == "지연"
    assert strip_suffix("한도") == "한도"
    assert strip_suffix("api") == "api"


def test_content_terms_drop_generic_words():
    terms = content_terms("order-api 응답이 갑자기 느려졌어. 원인 확인해줘.")
    assert "order-api" in terms
    assert "지연" in terms
    assert "원인" not in terms
    assert "확인해줘" not in terms


def test_lexical_tokens_include_char_bigrams():
    toks = lexical_tokens("커넥션풀 고갈")
    assert "커넥션풀" in toks
    assert "커넥" in toks and "넥션" in toks


def test_vector_tokens_include_prefixed_features():
    toks = vector_tokens("order-api 지연 latency")
    assert any(t.startswith("w:") for t in toks)
    assert any(t.startswith("c2:") for t in toks)
    assert any(t.startswith("b:") for t in toks)


def test_term_in_terms_partial_match():
    assert term_in_terms("커넥션", {"커넥션풀"})
    assert term_in_terms("캐시", {"캐시", "redis"})
    assert not term_in_terms("gpu", {"지연", "latency"})
    matched, missing = match_content_terms(["db", "gpu", "지연"], {"db", "지연", "p99"})
    assert matched == ["db", "지연"]
    assert missing == ["gpu"]


def test_word_stems_keeps_numbers_and_english():
    stems = word_stems("api-gateway 429가 612건이고 p99가 4,820ms")
    assert "api-gateway" in stems
    assert "429" in stems
    assert "p99" in stems
