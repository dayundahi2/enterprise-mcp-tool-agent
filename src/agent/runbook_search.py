"""런북 하이브리드 검색: BM25(어간+바이그램) + TF-IDF 벡터 + RRF + 커버리지 리랭크.

외부 패키지 없이 오프라인에서 재현 가능하며, 마크다운 런북을
`## N. 제목` / `### N.M 제목` 경계로 청킹해 `RB-02 §3.1` 형태의 인용 라벨을 만든다.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .text_utils import (
    content_terms,
    lexical_tokens,
    match_content_terms,
    term_in_terms,
    vector_tokens,
    word_stems,
)

RRF_K = 60.0
BM25_K1 = 1.5
BM25_B = 0.75

# 리랭크 가중치 (평가셋 34문항 기준 고정값)
W_RRF = 0.45
W_COVERAGE = 0.35
W_TITLE = 0.20


@dataclass
class RunbookChunk:
    chunk_id: str
    runbook_id: str
    runbook_title: str
    category: str
    owner: str
    severity_default: str
    services: list[str]
    tags: list[str]
    section_no: str
    section_title: str
    citation_label: str
    text: str
    index_text: str = field(default="")

    def to_dict(self) -> dict:
        return {
            "chunk_id": self.chunk_id,
            "runbook_id": self.runbook_id,
            "runbook_title": self.runbook_title,
            "section_no": self.section_no,
            "section_title": self.section_title,
            "citation_label": self.citation_label,
            "text": self.text,
            "services": list(self.services),
            "tags": list(self.tags),
        }


def _parse_frontmatter(raw: str) -> tuple[dict, str]:
    if not raw.startswith("---"):
        return {}, raw
    lines = raw.splitlines()
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}, raw
    meta: dict = {}
    for line in lines[1:end]:
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        key = key.strip()
        val = val.strip()
        if val.startswith("[") and val.endswith("]"):
            meta[key] = [x.strip() for x in val[1:-1].split(",") if x.strip()]
        else:
            meta[key] = val
    return meta, "\n".join(lines[end + 1 :])


def _slug_title(title: str) -> str:
    return re.sub(r"\s+", " ", title).strip()


def parse_runbook_file(path: Path) -> list[RunbookChunk]:
    raw = path.read_text(encoding="utf-8")
    meta, body = _parse_frontmatter(raw)
    runbook_id = str(meta.get("runbook_id") or path.stem.split("_")[0])
    runbook_title = str(meta.get("title") or path.stem)
    category = str(meta.get("category") or "")
    owner = str(meta.get("owner") or "")
    severity_default = str(meta.get("severity_default") or "")
    services = meta.get("services") or []
    tags = meta.get("tags") or []
    if isinstance(services, str):
        services = [services]
    if isinstance(tags, str):
        tags = [tags]

    chunks: list[RunbookChunk] = []
    current: dict | None = None

    def flush() -> None:
        nonlocal current
        if not current:
            return
        text = "\n".join(current["lines"]).strip()
        if text:
            section_no = current["section_no"]
            section_title = _slug_title(current["section_title"])
            citation_label = f"{runbook_id} §{section_no}"
            chunk = RunbookChunk(
                chunk_id=f"{runbook_id}::{section_no}",
                runbook_id=runbook_id,
                runbook_title=runbook_title,
                category=category,
                owner=owner,
                severity_default=severity_default,
                services=list(services),
                tags=list(tags),
                section_no=section_no,
                section_title=section_title,
                citation_label=citation_label,
                text=text,
            )
            chunk.index_text = " ".join(
                [
                    runbook_id,
                    runbook_title,
                    section_title,
                    " ".join(tags),
                    " ".join(services),
                    text,
                ]
            )
            chunks.append(chunk)
        current = None

    for line in body.splitlines():
        h2 = re.match(r"^##\s+(\d+)\.\s*(.+?)\s*$", line)
        h3 = re.match(r"^###\s+(\d+\.\d+)\s*(.+?)\s*$", line)
        if h2:
            flush()
            current = {"section_no": h2.group(1), "section_title": h2.group(2), "lines": []}
        elif h3:
            # 상위 ## 아래에 내용 없이 바로 ### 가 오면 상위 빈 청크는 버린다.
            if current and not "\n".join(current["lines"]).strip():
                current = None
            else:
                flush()
            current = {"section_no": h3.group(1), "section_title": h3.group(2), "lines": []}
        else:
            if current is not None:
                current["lines"].append(line)
    flush()
    return chunks


def load_runbooks(runbooks_dir: Path) -> list[RunbookChunk]:
    chunks: list[RunbookChunk] = []
    for path in sorted(runbooks_dir.glob("RB-*.md")):
        chunks.extend(parse_runbook_file(path))
    return chunks


class RunbookIndex:
    """BM25 + TF-IDF + RRF + 커버리지 리랭크 인덱스."""

    def __init__(self, chunks: list[RunbookChunk]):
        self.chunks = list(chunks)
        self.n_docs = len(self.chunks)
        self._lexical_docs = [lexical_tokens(c.index_text) for c in self.chunks]
        self._tf = [Counter(doc) for doc in self._lexical_docs]
        self._doc_len = [len(doc) for doc in self._lexical_docs]
        self._avg_dl = (sum(self._doc_len) / self.n_docs) if self.n_docs else 0.0
        df: Counter = Counter()
        for doc in self._lexical_docs:
            for term in set(doc):
                df[term] += 1
        self._idf = {
            term: math.log(1.0 + (self.n_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

        # TF-IDF 벡터 (정규화)
        self._vec_tokens = [vector_tokens(c.index_text) for c in self.chunks]
        vdf: Counter = Counter()
        for toks in self._vec_tokens:
            for term in set(toks):
                vdf[term] += 1
        self._vec_idf = {
            term: math.log((1.0 + self.n_docs) / (1.0 + freq)) + 1.0
            for term, freq in vdf.items()
        }
        self._doc_vecs: list[dict[str, float]] = []
        for toks in self._vec_tokens:
            tf = Counter(toks)
            vec = {t: (1.0 + math.log(c)) * self._vec_idf.get(t, 1.0) for t, c in tf.items()}
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            self._doc_vecs.append({t: v / norm for t, v in vec.items()})

        self._evidence_terms: list[set[str]] = [set(word_stems(c.index_text)) for c in self.chunks]
        self._title_terms: list[set[str]] = [
            set(word_stems(" ".join([c.runbook_title, c.section_title, " ".join(c.tags), " ".join(c.services)])))
            for c in self.chunks
        ]

    # ---- BM25 ----
    def _bm25_scores(self, query: str) -> list[float]:
        q_tokens = lexical_tokens(query)
        scores = [0.0] * self.n_docs
        if not q_tokens or not self.n_docs:
            return scores
        qtf = Counter(q_tokens)
        for i in range(self.n_docs):
            dl = self._doc_len[i]
            tf = self._tf[i]
            total = 0.0
            for term, qcount in qtf.items():
                f = tf.get(term, 0)
                if f == 0:
                    continue
                idf = self._idf.get(term, 0.0)
                denom = f + BM25_K1 * (1 - BM25_B + BM25_B * dl / (self._avg_dl or 1.0))
                total += qcount * idf * (f * (BM25_K1 + 1)) / (denom or 1.0)
            scores[i] = total
        return scores

    # ---- TF-IDF vector cosine ----
    def _vector_scores(self, query: str) -> list[float]:
        q_toks = vector_tokens(query)
        scores = [0.0] * self.n_docs
        if not q_toks or not self.n_docs:
            return scores
        qtf = Counter(q_toks)
        qvec = {t: (1.0 + math.log(c)) * self._vec_idf.get(t, 1.0) for t, c in qtf.items()}
        norm = math.sqrt(sum(v * v for v in qvec.values())) or 1.0
        qvec = {t: v / norm for t, v in qvec.items()}
        for i, dvec in enumerate(self._doc_vecs):
            # 작은 딕셔너리 중 순회
            if len(dvec) < len(qvec):
                scores[i] = sum(w * qvec.get(t, 0.0) for t, w in dvec.items())
            else:
                scores[i] = sum(w * dvec.get(t, 0.0) for t, w in qvec.items())
        return scores

    def search(self, query: str, top_k: int = 3) -> list[dict]:
        if not self.chunks or not (query or "").strip():
            return []
        bm25 = self._bm25_scores(query)
        vec = self._vector_scores(query)

        bm25_ranked = sorted(
            [(i, s) for i, s in enumerate(bm25) if s > 0], key=lambda x: (-x[1], x[0])
        )
        vec_ranked = sorted(
            [(i, s) for i, s in enumerate(vec) if s > 0], key=lambda x: (-x[1], x[0])
        )
        bm25_rank = {i: r + 1 for r, (i, _) in enumerate(bm25_ranked)}
        vec_rank = {i: r + 1 for r, (i, _) in enumerate(vec_ranked)}

        candidates = set(bm25_rank) | set(vec_rank)
        if not candidates:
            return []
        rrf: dict[int, float] = {}
        for i in candidates:
            score = 0.0
            if i in bm25_rank:
                score += 1.0 / (RRF_K + bm25_rank[i])
            if i in vec_rank:
                score += 1.0 / (RRF_K + vec_rank[i])
            rrf[i] = score
        max_rrf = max(rrf.values()) or 1.0

        q_terms = content_terms(query)
        results: list[dict] = []
        for i in candidates:
            chunk = self.chunks[i]
            matched, missing = match_content_terms(q_terms, self._evidence_terms[i])
            coverage = len(matched) / len(q_terms) if q_terms else 0.0
            title_matched = [t for t in q_terms if term_in_terms(t, self._title_terms[i])]
            title_coverage = len(title_matched) / len(q_terms) if q_terms else 0.0
            rrf_norm = rrf[i] / max_rrf
            score = W_RRF * rrf_norm + W_COVERAGE * coverage + W_TITLE * title_coverage
            results.append(
                {
                    "chunk_id": chunk.chunk_id,
                    "runbook_id": chunk.runbook_id,
                    "runbook_title": chunk.runbook_title,
                    "section_no": chunk.section_no,
                    "section_title": chunk.section_title,
                    "citation_label": chunk.citation_label,
                    "score": round(score, 4),
                    "coverage": round(coverage, 4),
                    "title_coverage": round(title_coverage, 4),
                    "rrf_score": round(rrf[i], 5),
                    "bm25_score": round(bm25[i], 4),
                    "vector_score": round(vec[i], 4),
                    "matched_terms": matched,
                    "missing_terms": missing,
                    "text": chunk.text,
                    "services": list(chunk.services),
                    "tags": list(chunk.tags),
                }
            )
        results.sort(key=lambda r: (-r["score"], -r["rrf_score"], r["chunk_id"]))
        return results[:top_k]

    def top_runbook(self, query: str) -> tuple[str | None, float, float]:
        hits = self.search(query, top_k=1)
        if not hits:
            return None, 0.0, 0.0
        h = hits[0]
        return h["runbook_id"], h["score"], h["coverage"]

    def corpus_stats(self) -> dict:
        by_doc: dict[str, dict] = {}
        for c in self.chunks:
            info = by_doc.setdefault(
                c.runbook_id,
                {
                    "runbook_id": c.runbook_id,
                    "title": c.runbook_title,
                    "category": c.category,
                    "owner": c.owner,
                    "services": c.services,
                    "chunk_count": 0,
                    "char_count": 0,
                    "sections": [],
                },
            )
            info["chunk_count"] += 1
            info["char_count"] += len(c.text)
            info["sections"].append(f"§{c.section_no}")
        documents = [by_doc[k] for k in sorted(by_doc)]
        return {
            "runbook_count": len(documents),
            "chunk_count": len(self.chunks),
            "total_chars": sum(d["char_count"] for d in documents),
            "documents": documents,
        }
