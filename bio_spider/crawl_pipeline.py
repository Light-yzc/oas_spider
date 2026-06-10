from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .discovery import EntitySeed, WikiDiscoveryClient, discover_entities, write_discovered_entities
from .pipeline import CSV_FIELDS, MISSING_FIELDS, process_drug
from .scope import ScopeConfig
from .similarity import TextDocument, find_similar_pairs, write_similarity_pairs
from .targets import TargetResolver
from .text import collapse_text
from .uniprot import UniProtClient
from .web_crawler import UrlCrawler, WebDocument
from .wiki import WikiClient


@dataclass
class CrawlSummary:
    scope_name: str
    entities: int
    web_documents: int
    text_documents: int
    similarity_pairs: int
    ok: int
    needs_review: int
    output_dir: Path


def run_crawl_pipeline(
    scope: ScopeConfig,
    output_dir: Path,
    wiki_discovery: WikiDiscoveryClient,
    wiki_client: WikiClient,
    target_resolver: TargetResolver,
    uniprot_client: UniProtClient,
    url_crawler: UrlCrawler,
) -> CrawlSummary:
    output_dir.mkdir(parents=True, exist_ok=True)

    entity_seeds = discover_entities(scope, wiki_discovery)
    web_documents = url_crawler.crawl_many(scope.seed_urls)
    write_discovered_entities(output_dir / "discovered_entities.csv", entity_seeds)
    write_web_documents(output_dir / "web_documents.jsonl", web_documents)

    results_csv = output_dir / "results.csv"
    results_jsonl = output_dir / "results.jsonl"
    missing_targets_csv = output_dir / "missing_targets.csv"
    documents_jsonl = output_dir / "documents.jsonl"
    similarity_csv = output_dir / "similarity_pairs.csv"
    manifest_json = output_dir / "crawl_manifest.json"

    text_documents = documents_from_web(web_documents)
    ok = 0
    needs_review = 0

    with results_csv.open("w", encoding="utf-8", newline="") as csv_handle, results_jsonl.open(
        "w", encoding="utf-8"
    ) as jsonl_handle, missing_targets_csv.open(
        "w", encoding="utf-8", newline=""
    ) as missing_handle:
        csv_writer = csv.DictWriter(csv_handle, fieldnames=CSV_FIELDS)
        missing_writer = csv.DictWriter(missing_handle, fieldnames=MISSING_FIELDS)
        csv_writer.writeheader()
        missing_writer.writeheader()

        for seed in entity_seeds:
            record = process_drug(
                drug_name=seed.name,
                languages=scope.languages,
                wiki_client=wiki_client,
                target_resolver=target_resolver,
                uniprot_client=uniprot_client,
            )
            record["json"]["entity_seed"] = seed.to_json()
            csv_writer.writerow(record["csv"])
            jsonl_handle.write(json.dumps(record["json"], ensure_ascii=False, sort_keys=True) + "\n")
            text_documents.extend(documents_from_record(record["json"]))

            if record["needs_review"]:
                needs_review += 1
                missing_writer.writerow(record["missing"])
            else:
                ok += 1

    write_text_documents(documents_jsonl, text_documents)
    pairs = find_similar_pairs(
        text_documents,
        threshold=scope.similarity.threshold,
        max_pairs=scope.similarity.max_pairs,
        min_tokens=scope.similarity.min_tokens,
    )
    write_similarity_pairs(similarity_csv, pairs)

    manifest = {
        "scope": {
            "name": scope.name,
            "languages": scope.languages,
            "max_entities": scope.max_entities,
            "relevance_filter": {
                "enabled": scope.relevance_filter.enabled,
                "query": scope.relevance_filter.query,
                "required_any": scope.relevance_filter.required_any,
                "boost_any": scope.relevance_filter.boost_any,
                "exclude_any": scope.relevance_filter.exclude_any,
                "exclude_title_exact": scope.relevance_filter.exclude_title_exact,
                "min_score": scope.relevance_filter.min_score,
                "always_keep_depth0": scope.relevance_filter.always_keep_depth0,
                "llm_mode": scope.relevance_filter.llm_mode,
                "llm_model": scope.relevance_filter.llm_model,
                "llm_threshold": scope.relevance_filter.llm_threshold,
                "max_llm_calls": scope.relevance_filter.max_llm_calls,
            },
            "similarity": {
                "threshold": scope.similarity.threshold,
                "max_pairs": scope.similarity.max_pairs,
                "min_tokens": scope.similarity.min_tokens,
            },
        },
        "counts": {
            "entities": len(entity_seeds),
            "web_documents": len(web_documents),
            "relevant_web_documents": sum(1 for document in web_documents if document.relevant),
            "filtered_web_documents": sum(1 for document in web_documents if not document.relevant),
            "text_documents": len(text_documents),
            "similarity_pairs": len(pairs),
            "ok": ok,
            "needs_review": needs_review,
        },
        "outputs": {
            "discovered_entities": "discovered_entities.csv",
            "web_documents": "web_documents.jsonl",
            "documents": "documents.jsonl",
            "similarity_pairs": "similarity_pairs.csv",
            "results": "results.csv",
            "results_jsonl": "results.jsonl",
            "missing_targets": "missing_targets.csv",
        },
    }
    manifest_json.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")

    return CrawlSummary(
        scope_name=scope.name,
        entities=len(entity_seeds),
        web_documents=len(web_documents),
        text_documents=len(text_documents),
        similarity_pairs=len(pairs),
        ok=ok,
        needs_review=needs_review,
        output_dir=output_dir,
    )


def documents_from_record(record: dict[str, Any]) -> list[TextDocument]:
    documents: list[TextDocument] = []
    drug_name = record.get("drug_name", "")
    wiki = record.get("wiki", {})
    for kind, section in wiki.get("sections", {}).items():
        text = section.get("text", "")
        if text:
            documents.append(
                TextDocument(
                    doc_id=make_doc_id("wiki", drug_name, kind, len(documents)),
                    source=f"wikipedia:{section.get('language', '')}",
                    kind=kind,
                    entity=drug_name,
                    title=section.get("section_title", ""),
                    url=section.get("url", ""),
                    text=text,
                    metadata={"page_title": section.get("page_title", "")},
                )
            )

    parsed_uniprot = (record.get("uniprot") or {}).get("parsed") or {}
    for key in ["function", "pharmaceutical", "subunit", "subcellular_location", "structure_summary"]:
        text = parsed_uniprot.get(key, "")
        if text:
            documents.append(
                TextDocument(
                    doc_id=make_doc_id("uniprot", drug_name, key, len(documents)),
                    source="uniprot",
                    kind=key,
                    entity=drug_name,
                    title=parsed_uniprot.get("protein_name", ""),
                    url=uniprot_url(parsed_uniprot.get("accession", "")),
                    text=text,
                    metadata={
                        "accession": parsed_uniprot.get("accession", ""),
                        "gene": parsed_uniprot.get("gene", ""),
                    },
                )
            )
    return documents


def documents_from_web(web_documents: list[WebDocument]) -> list[TextDocument]:
    documents = []
    for index, document in enumerate(web_documents):
        if not document.text or not document.relevant:
            continue
        documents.append(
            TextDocument(
                doc_id=make_doc_id("web", document.url, "page", index),
                source="web",
                kind="page",
                entity=document.entity,
                title=document.title,
                url=document.url,
                text=collapse_text(document.text),
                metadata={
                    "depth": document.depth,
                    "source": document.source,
                    "relevance": document.relevance,
                },
            )
        )
    return documents


def write_text_documents(path: Path, documents: list[TextDocument]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for document in documents:
            handle.write(json.dumps(document.to_json(), ensure_ascii=False, sort_keys=True) + "\n")


def write_web_documents(path: Path, documents: list[WebDocument]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for document in documents:
            handle.write(json.dumps(document.to_json(), ensure_ascii=False, sort_keys=True) + "\n")


def make_doc_id(prefix: str, entity: str, kind: str, index: int) -> str:
    safe_entity = "".join(char.lower() if char.isalnum() else "_" for char in entity)[:80].strip("_")
    safe_kind = "".join(char.lower() if char.isalnum() else "_" for char in kind)[:40].strip("_")
    return f"{prefix}:{safe_entity}:{safe_kind}:{index}"


def uniprot_url(accession: str) -> str:
    return f"https://www.uniprot.org/uniprotkb/{accession}/entry" if accession else ""
