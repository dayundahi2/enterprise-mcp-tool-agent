import re
from pathlib import Path

import pytest

from src.agent.runbook_search import RunbookIndex, load_runbooks, parse_runbook_file

ROOT = Path(__file__).resolve().parent.parent
RUNBOOK_DIR = ROOT / "data" / "runbooks"


@pytest.fixture(scope="module")
def index() -> RunbookIndex:
    return RunbookIndex(load_runbooks(RUNBOOK_DIR))


def test_corpus_has_six_runbooks_and_60_chunks(index):
    stats = index.corpus_stats()
    assert stats["runbook_count"] == 6
    assert stats["chunk_count"] == 60
    assert stats["total_chars"] > 7000
    assert [d["runbook_id"] for d in stats["documents"]] == ["RB-01", "RB-02", "RB-03", "RB-04", "RB-05", "RB-06"]
    for doc in stats["documents"]:
        assert doc["chunk_count"] == 10


def test_citation_labels_are_unique_and_well_formed(index):
    labels = [c.citation_label for c in index.chunks]
    assert len(labels) == len(set(labels))
    for chunk in index.chunks:
        assert re.fullmatch(r"RB-0[1-6] §\d+(\.\d+)?", chunk.citation_label)
        assert chunk.text.strip()
        assert chunk.runbook_title
        assert chunk.services


def test_frontmatter_and_sections_parse():
    chunks = parse_runbook_file(RUNBOOK_DIR / "RB-02_db_connection_pool.md")
    labels = [c.citation_label for c in chunks]
    assert "RB-02 §1" in labels
    assert "RB-02 §2.1" in labels
    assert "RB-02 §3.1" in labels
    assert "RB-02 §5" in labels
    assert all(c.runbook_id == "RB-02" for c in chunks)
    assert "order-api" in chunks[0].services


@pytest.mark.parametrize(
    "query,expected_rb",
    [
        ("DB 커넥션 풀 고갈 대응 절차 알려줘", "RB-02"),
        ("배포 후 오류율이 급증했을 때 롤백 절차와 주의사항", "RB-03"),
        ("API Rate Limit 429가 폭주할 때 대응 절차", "RB-04"),
        ("Redis 캐시 메모리 압박과 eviction 대응", "RB-05"),
        ("메시지 큐 적체 consumer lag 대응 절차", "RB-06"),
        ("API 응답 지연 p99 상승 원인과 대응", "RB-01"),
    ],
)
def test_topic_queries_rank_expected_runbook_first(index, query, expected_rb):
    hits = index.search(query, top_k=3)
    assert hits
    assert hits[0]["runbook_id"] == expected_rb
    assert hits[0]["score"] >= 0.7


def test_search_returns_citation_metadata(index):
    hits = index.search("DB 커넥션 풀 고갈 대응 절차", top_k=2)
    assert len(hits) == 2
    for h in hits:
        assert h["citation_label"].startswith(h["runbook_id"])
        assert h["text"]
        assert 0.0 <= h["coverage"] <= 1.0
        assert h["score"] >= 0.0


def test_out_of_scope_queries_have_low_evidence(index):
    hits_gpu = index.search("GPU 클러스터 스케줄러가 느린데 원인과 조치 알려줘")
    assert hits_gpu
    assert hits_gpu[0]["coverage"] < 0.5 or hits_gpu[0]["score"] < 0.70
    hits_backup = index.search("데이터베이스 정기 백업 실패 시 복구 절차 알려줘")
    assert hits_backup
    assert hits_backup[0]["coverage"] < 0.5 or hits_backup[0]["score"] < 0.70


def test_top_k_and_empty_query(index):
    assert index.search("커넥션 풀", top_k=1) and len(index.search("커넥션 풀", top_k=1)) == 1
    assert index.search("   ") == []
