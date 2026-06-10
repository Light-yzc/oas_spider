from __future__ import annotations

import csv
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)*|[\u4e00-\u9fff]")


@dataclass
class TextDocument:
    doc_id: str
    source: str
    kind: str
    text: str
    entity: str = ""
    title: str = ""
    url: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "source": self.source,
            "kind": self.kind,
            "entity": self.entity,
            "title": self.title,
            "url": self.url,
            "text": self.text,
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class SimilarityPair:
    doc_id_a: str
    doc_id_b: str
    score: float
    source_a: str
    source_b: str
    kind_a: str
    kind_b: str
    entity_a: str
    entity_b: str
    title_a: str
    title_b: str

    def to_row(self) -> dict[str, str]:
        return {
            "doc_id_a": self.doc_id_a,
            "doc_id_b": self.doc_id_b,
            "score": f"{self.score:.4f}",
            "source_a": self.source_a,
            "source_b": self.source_b,
            "kind_a": self.kind_a,
            "kind_b": self.kind_b,
            "entity_a": self.entity_a,
            "entity_b": self.entity_b,
            "title_a": self.title_a,
            "title_b": self.title_b,
        }


def tokenize(text: str) -> list[str]:
    return [match.group(0).lower() for match in TOKEN_RE.finditer(text)]


def find_similar_pairs(
    documents: list[TextDocument],
    threshold: float = 0.82,
    max_pairs: int = 5000,
    min_tokens: int = 20,
) -> list[SimilarityPair]:
    token_lists = [tokenize(document.text) for document in documents]
    eligible_indexes = [index for index, tokens in enumerate(token_lists) if len(tokens) >= min_tokens]
    vectors = build_tfidf_vectors([token_lists[index] for index in eligible_indexes])

    pairs: list[SimilarityPair] = []
    for local_i, vector_i in enumerate(vectors):
        for local_j in range(local_i + 1, len(vectors)):
            score = cosine_similarity(vector_i, vectors[local_j])
            if score < threshold:
                continue
            doc_i = documents[eligible_indexes[local_i]]
            doc_j = documents[eligible_indexes[local_j]]
            pairs.append(
                SimilarityPair(
                    doc_id_a=doc_i.doc_id,
                    doc_id_b=doc_j.doc_id,
                    score=score,
                    source_a=doc_i.source,
                    source_b=doc_j.source,
                    kind_a=doc_i.kind,
                    kind_b=doc_j.kind,
                    entity_a=doc_i.entity,
                    entity_b=doc_j.entity,
                    title_a=doc_i.title,
                    title_b=doc_j.title,
                )
            )

    pairs.sort(key=lambda pair: pair.score, reverse=True)
    return pairs[:max_pairs]


def build_tfidf_vectors(token_lists: list[list[str]]) -> list[dict[str, float]]:
    if not token_lists:
        return []
    doc_count = len(token_lists)
    dfs: Counter[str] = Counter()
    for tokens in token_lists:
        dfs.update(set(tokens))

    vectors = []
    for tokens in token_lists:
        counts = Counter(tokens)
        vector: dict[str, float] = {}
        for token, count in counts.items():
            tf = 1.0 + math.log(count)
            idf = math.log((doc_count + 1.0) / (dfs[token] + 1.0)) + 1.0
            vector[token] = tf * idf
        vectors.append(vector)
    return vectors


def cosine_similarity(vector_a: dict[str, float], vector_b: dict[str, float]) -> float:
    if not vector_a or not vector_b:
        return 0.0
    if len(vector_a) > len(vector_b):
        vector_a, vector_b = vector_b, vector_a
    numerator = sum(weight * vector_b.get(token, 0.0) for token, weight in vector_a.items())
    denominator = vector_norm(vector_a) * vector_norm(vector_b)
    if denominator == 0.0:
        return 0.0
    return numerator / denominator


def vector_norm(vector: dict[str, float]) -> float:
    return math.sqrt(sum(weight * weight for weight in vector.values()))


def write_similarity_pairs(path: Path, pairs: list[SimilarityPair]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "doc_id_a",
                "doc_id_b",
                "score",
                "source_a",
                "source_b",
                "kind_a",
                "kind_b",
                "entity_a",
                "entity_b",
                "title_a",
                "title_b",
            ],
        )
        writer.writeheader()
        for pair in pairs:
            writer.writerow(pair.to_row())
