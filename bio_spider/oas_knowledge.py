from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import csv
import json
from pathlib import Path
from typing import Any

from .ncbi_gene import NCBIGeneClient
from .oas_protein_uniprot import (
    OASUniProtClient,
    infer_primary_organism_id,
)
from .oas_protein_wiki import (
    WikiPageLookupClient,
    candidate_to_row,
    collect_oas_protein_candidates,
    count_scanned_records,
)


def run_oas_knowledge(
    input_path: Path,
    output_dir: Path,
    uniprot_client: OASUniProtClient,
    ncbi_gene_client: NCBIGeneClient | None = None,
    wiki_client: WikiPageLookupClient | None = None,
    languages: list[str] | None = None,
    organism_id: str | None = None,
    reviewed: str = "true",
    include_ncbi_gene: bool = True,
    include_wiki: bool = True,
    include_generated_text: bool = False,
    max_records: int | None = None,
    max_candidates: int | None = None,
    workers: int = 1,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    inferred_organism_id = organism_id or infer_primary_organism_id(input_path, max_records=max_records) or "9606"
    candidates = collect_oas_protein_candidates(input_path, max_records=max_records)
    ordered_candidates = sorted(candidates.values(), key=lambda item: (-item.count, item.query))
    if max_candidates is not None:
        ordered_candidates = ordered_candidates[:max_candidates]
    worker_count = max(1, workers)

    knowledge_csv = output_dir / "oas_knowledge.csv"
    knowledge_jsonl = output_dir / "oas_knowledge.jsonl"
    missing_csv = output_dir / "oas_knowledge_missing.csv"
    manifest_path = output_dir / "oas_knowledge_manifest.json"

    ok = 0
    missing = 0
    with knowledge_csv.open("w", encoding="utf-8", newline="") as csv_handle, knowledge_jsonl.open(
        "w", encoding="utf-8"
    ) as jsonl_handle, missing_csv.open("w", encoding="utf-8", newline="") as missing_handle:
        writer = csv.DictWriter(csv_handle, fieldnames=KNOWLEDGE_FIELDS)
        missing_writer = csv.DictWriter(
            missing_handle,
            fieldnames=[
                "query",
                "count",
                "source_fields",
                "raw_values",
                "example_oas_ids",
                "organism_id",
                "reviewed_filter",
                "uniprot_status",
                "ncbi_gene_status",
                "wiki_status",
                "reason",
                "uniprot_candidates",
                "ncbi_gene_candidates",
            ],
        )
        writer.writeheader()
        missing_writer.writeheader()

        def run_candidate(candidate: Any) -> dict[str, Any]:
            return query_knowledge_for_candidate(
                candidate=candidate,
                organism_id=inferred_organism_id,
                reviewed=reviewed,
                uniprot_client=uniprot_client,
                ncbi_gene_client=ncbi_gene_client if include_ncbi_gene else None,
                wiki_client=wiki_client if include_wiki else None,
                languages=languages or ["en"],
                include_generated_text=include_generated_text,
            )

        if worker_count == 1:
            result_iter = (run_candidate(candidate) for candidate in ordered_candidates)
            for result in result_iter:
                row = result["knowledge"]
                if row["status"] == "ok":
                    ok += 1
                    writer.writerow(row)
                else:
                    missing += 1
                    missing_writer.writerow(result["missing"])
                jsonl_handle.write(json.dumps(result["json"], ensure_ascii=False, sort_keys=True) + "\n")
        else:
            with ThreadPoolExecutor(max_workers=worker_count) as executor:
                for result in executor.map(run_candidate, ordered_candidates):
                    row = result["knowledge"]
                    if row["status"] == "ok":
                        ok += 1
                        writer.writerow(row)
                    else:
                        missing += 1
                        missing_writer.writerow(result["missing"])
                    jsonl_handle.write(json.dumps(result["json"], ensure_ascii=False, sort_keys=True) + "\n")

    manifest = {
        "input": str(input_path),
        "scanned_records": count_scanned_records(input_path, max_records=max_records),
        "organism_id": inferred_organism_id,
        "reviewed_filter": reviewed,
        "include_ncbi_gene": include_ncbi_gene,
        "include_wiki": include_wiki,
        "include_generated_text": include_generated_text,
        "workers": worker_count,
        "candidate_count": len(candidates),
        "queried_candidates": len(ordered_candidates),
        "knowledge_ok": ok,
        "knowledge_missing": missing,
        "outputs": {
            "knowledge_csv": knowledge_csv.name,
            "knowledge_jsonl": knowledge_jsonl.name,
            "missing": missing_csv.name,
        },
        "notes": [
            "This is the combined OAS -> UniProt -> text knowledge chain.",
            "The primary structured knowledge source is UniProt.",
            "NCBI Gene is used as a gene-level fallback and supplemental source.",
            "Wiki text is included only as supplemental background when available.",
            "The chain uses OAS V/D/J gene calls, not therapeutic antibody target inference.",
        ],
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


def query_knowledge_for_candidate(
    candidate: Any,
    organism_id: str,
    reviewed: str,
    uniprot_client: OASUniProtClient,
    ncbi_gene_client: NCBIGeneClient | None,
    wiki_client: WikiPageLookupClient | None,
    languages: list[str],
    include_generated_text: bool = False,
) -> dict[str, Any]:
    candidate_row = candidate_to_row(candidate)
    uniprot_lookup = uniprot_client.lookup_gene(
        candidate.query,
        organism_id=organism_id,
        reviewed=reviewed,
    )
    ncbi_gene_lookup = None
    if ncbi_gene_client is not None:
        ncbi_gene_lookup = ncbi_gene_client.lookup_gene(
            candidate.query,
            organism_id=organism_id,
        )
    wiki_lookup = None
    if wiki_client is not None:
        wiki_lookup = wiki_client.lookup(candidate.query, languages=languages)

    row = build_knowledge_row(
        candidate_row=candidate_row,
        organism_id=organism_id,
        reviewed=reviewed,
        uniprot_lookup=uniprot_lookup,
        ncbi_gene_lookup=ncbi_gene_lookup,
        wiki_lookup=wiki_lookup,
        include_generated_text=include_generated_text,
    )
    missing_row = None
    if row["status"] != "ok":
        missing_row = {
            "query": candidate_row["query"],
            "count": candidate_row["count"],
            "source_fields": candidate_row["source_fields"],
            "raw_values": candidate_row["raw_values"],
            "example_oas_ids": candidate_row["example_oas_ids"],
            "organism_id": organism_id,
            "reviewed_filter": reviewed,
            "uniprot_status": uniprot_lookup.status,
            "ncbi_gene_status": ncbi_gene_lookup.status if ncbi_gene_lookup else "disabled",
            "wiki_status": wiki_lookup.status if wiki_lookup else "disabled",
            "reason": row["status_detail"],
            "uniprot_candidates": format_uniprot_candidates(uniprot_lookup.candidates or []),
            "ncbi_gene_candidates": format_ncbi_gene_candidates(
                (ncbi_gene_lookup.candidates or []) if ncbi_gene_lookup else []
            ),
        }
    return {
        "candidate": candidate_row,
        "knowledge": row,
        "missing": missing_row,
        "json": {
            "candidate": candidate_row,
            "knowledge": row,
            "uniprot": uniprot_lookup.to_json(),
            "ncbi_gene": ncbi_gene_lookup.to_json() if ncbi_gene_lookup else None,
            "wiki": wiki_lookup.to_json() if wiki_lookup else None,
        },
    }


KNOWLEDGE_FIELDS = [
    "query",
    "count",
    "source_fields",
    "raw_values",
    "example_oas_ids",
    "organism_id",
    "reviewed_filter",
    "uniprot_accession",
    "uniprot_id",
    "uniprot_gene",
    "protein_name",
    "function",
    "subcellular_location",
    "structure_summary",
    "pdb_ids",
    "alphafold_ids",
    "ncbi_gene_status",
    "ncbi_gene_id",
    "ncbi_symbol",
    "ncbi_description",
    "ncbi_summary",
    "ncbi_chromosome",
    "ncbi_map_location",
    "ncbi_url",
    "wiki_status",
    "wiki_match_type",
    "wiki_used_in_text",
    "wiki_title",
    "wiki_url",
    "wiki_extract",
    "knowledge_text_en",
    "knowledge_text_zh",
    "status",
    "status_detail",
]


def build_knowledge_row(
    candidate_row: dict[str, str],
    organism_id: str,
    reviewed: str,
    uniprot_lookup: Any,
    ncbi_gene_lookup: Any | None,
    wiki_lookup: Any | None,
    include_generated_text: bool = False,
) -> dict[str, str]:
    parsed = uniprot_lookup.parsed if uniprot_lookup.status == "ok" and uniprot_lookup.parsed else {}
    ncbi_parsed = (
        ncbi_gene_lookup.parsed if ncbi_gene_lookup and ncbi_gene_lookup.status == "ok" and ncbi_gene_lookup.parsed else {}
    )
    ncbi_gene_status = ncbi_gene_lookup.status if ncbi_gene_lookup is not None else "disabled"
    wiki_status = wiki_lookup.status if wiki_lookup is not None else "disabled"
    wiki_title = wiki_lookup.title if wiki_lookup and wiki_lookup.status == "ok" else ""
    wiki_url = wiki_lookup.url if wiki_lookup and wiki_lookup.status == "ok" else ""
    wiki_match_type = wiki_lookup.match_type if wiki_lookup and wiki_lookup.status == "ok" else ""
    wiki_extract = wiki_lookup.extract if wiki_lookup and wiki_lookup.status == "ok" else ""
    wiki_used_in_text = include_generated_text and wiki_status == "ok" and wiki_match_type != "locus"

    status = "ok" if parsed or ncbi_parsed else "missing_knowledge"
    status_detail = ""
    if not parsed and not ncbi_parsed:
        details = [uniprot_lookup.message or uniprot_lookup.status]
        if ncbi_gene_lookup is not None:
            details.append(ncbi_gene_lookup.message or ncbi_gene_lookup.status)
        status_detail = " | ".join(detail for detail in details if detail)
    elif not parsed:
        status_detail = f"uniprot={uniprot_lookup.status}; ncbi_gene={ncbi_gene_status}; wiki={wiki_status}"
    else:
        status_detail = f"uniprot={uniprot_lookup.status}; ncbi_gene={ncbi_gene_status}; wiki={wiki_status}"

    row = {
        "query": candidate_row["query"],
        "count": candidate_row["count"],
        "source_fields": candidate_row["source_fields"],
        "raw_values": candidate_row["raw_values"],
        "example_oas_ids": candidate_row["example_oas_ids"],
        "organism_id": organism_id,
        "reviewed_filter": reviewed,
        "uniprot_accession": parsed.get("accession", ""),
        "uniprot_id": parsed.get("uniprot_id", ""),
        "uniprot_gene": parsed.get("gene", ""),
        "protein_name": parsed.get("protein_name", ""),
        "function": parsed.get("function", ""),
        "subcellular_location": parsed.get("subcellular_location", ""),
        "structure_summary": parsed.get("structure_summary", ""),
        "pdb_ids": ";".join(parsed.get("pdb_ids", [])) if parsed else "",
        "alphafold_ids": ";".join(parsed.get("alphafold_ids", [])) if parsed else "",
        "ncbi_gene_status": ncbi_gene_status,
        "ncbi_gene_id": ncbi_parsed.get("gene_id", ""),
        "ncbi_symbol": ncbi_parsed.get("symbol", ""),
        "ncbi_description": ncbi_parsed.get("description", ""),
        "ncbi_summary": ncbi_parsed.get("summary", ""),
        "ncbi_chromosome": ncbi_parsed.get("chromosome", ""),
        "ncbi_map_location": ncbi_parsed.get("map_location", ""),
        "ncbi_url": ncbi_parsed.get("url", ""),
        "wiki_status": wiki_status,
        "wiki_match_type": wiki_match_type,
        "wiki_used_in_text": "true" if wiki_used_in_text else "false",
        "wiki_title": wiki_title,
        "wiki_url": wiki_url,
        "wiki_extract": wiki_extract,
        "status": status,
        "status_detail": status_detail,
    }
    row["knowledge_text_en"] = build_knowledge_text_en(row) if include_generated_text else ""
    row["knowledge_text_zh"] = build_knowledge_text_zh(row) if include_generated_text else ""
    return row


def build_knowledge_text_en(row: dict[str, str]) -> str:
    if not row.get("uniprot_accession") and not row.get("ncbi_gene_id"):
        return ""
    parts = [f"OAS gene call {row['raw_values']} was normalized to {row['query']}."]
    if row.get("uniprot_accession"):
        parts.append(build_uniprot_sentence_en(row))
    if row.get("ncbi_gene_id"):
        parts.append(build_ncbi_gene_sentence_en(row))
    if row.get("function"):
        parts.append(f"Function: {row['function']}")
    if row.get("ncbi_description"):
        parts.append(f"NCBI Gene description: {row['ncbi_description']}.")
    if row.get("ncbi_summary"):
        parts.append(f"NCBI Gene summary: {row['ncbi_summary']}")
    if row.get("ncbi_chromosome"):
        parts.append(f"NCBI Gene location: chromosome {row['ncbi_chromosome']}.")
    if row.get("subcellular_location"):
        parts.append(f"Subcellular location: {row['subcellular_location']}")
    if row.get("structure_summary"):
        parts.append(f"Structure evidence: {row['structure_summary']}")
    if row.get("wiki_extract") and row.get("wiki_used_in_text") == "true":
        parts.append(f"Wikipedia background: {row['wiki_extract']}")
    return " ".join(part for part in parts if part).strip()


def build_knowledge_text_zh(row: dict[str, str]) -> str:
    if not row.get("uniprot_accession") and not row.get("ncbi_gene_id"):
        return ""
    parts = [f"OAS 基因调用 {row['raw_values']} 被标准化为 {row['query']}。"]
    if row.get("uniprot_accession"):
        parts.append(build_uniprot_sentence_zh(row))
    if row.get("ncbi_gene_id"):
        parts.append(build_ncbi_gene_sentence_zh(row))
    if row.get("function"):
        parts.append(f"功能：{row['function']}")
    if row.get("ncbi_description"):
        parts.append(f"NCBI Gene 描述：{row['ncbi_description']}。")
    if row.get("ncbi_summary"):
        parts.append(f"NCBI Gene 摘要：{row['ncbi_summary']}")
    if row.get("ncbi_chromosome"):
        parts.append(f"NCBI Gene 位置：染色体 {row['ncbi_chromosome']}。")
    if row.get("subcellular_location"):
        parts.append(f"亚细胞定位：{row['subcellular_location']}")
    if row.get("structure_summary"):
        parts.append(f"结构证据：{row['structure_summary']}")
    if row.get("wiki_extract") and row.get("wiki_used_in_text") == "true":
        parts.append(f"Wikipedia 背景：{row['wiki_extract']}")
    return "".join(part for part in parts if part).strip()


def build_uniprot_sentence_en(row: dict[str, str]) -> str:
    parts = [
        f"UniProt maps this candidate to accession {row['uniprot_accession']} ({row['uniprot_id']})",
    ]
    details = []
    if row.get("uniprot_gene"):
        details.append(f"gene symbol {row['uniprot_gene']}")
    if row.get("protein_name"):
        details.append(f"protein name {row['protein_name']}")
    if details:
        parts.append("with " + " and ".join(details))
    return " ".join(parts) + "."


def build_uniprot_sentence_zh(row: dict[str, str]) -> str:
    sentence = f"UniProt 将该候选映射到 accession {row['uniprot_accession']}（{row['uniprot_id']}）"
    details = []
    if row.get("uniprot_gene"):
        details.append(f"基因符号为 {row['uniprot_gene']}")
    if row.get("protein_name"):
        details.append(f"蛋白名称为 {row['protein_name']}")
    if details:
        sentence += "，" + "，".join(details)
    return sentence + "。"


def build_ncbi_gene_sentence_en(row: dict[str, str]) -> str:
    sentence = f"NCBI Gene maps this candidate to Gene ID {row['ncbi_gene_id']}"
    details = []
    if row.get("ncbi_symbol"):
        details.append(f"symbol {row['ncbi_symbol']}")
    if row.get("ncbi_description"):
        details.append(f"description {row['ncbi_description']}")
    if details:
        sentence += " with " + " and ".join(details)
    return sentence + "."


def build_ncbi_gene_sentence_zh(row: dict[str, str]) -> str:
    sentence = f"NCBI Gene 将该候选映射到 Gene ID {row['ncbi_gene_id']}"
    details = []
    if row.get("ncbi_symbol"):
        details.append(f"符号为 {row['ncbi_symbol']}")
    if row.get("ncbi_description"):
        details.append(f"描述为 {row['ncbi_description']}")
    if details:
        sentence += "，" + "，".join(details)
    return sentence + "。"


def format_uniprot_candidates(candidates: list[dict[str, str]]) -> str:
    chunks = []
    for candidate in candidates:
        parts = [
            candidate.get("accession", ""),
            candidate.get("uniprot_id", ""),
            candidate.get("gene", ""),
            candidate.get("protein_name", ""),
        ]
        chunks.append("|".join(part for part in parts if part))
    return ";".join(chunks)


def format_ncbi_gene_candidates(candidates: list[dict[str, str]]) -> str:
    chunks = []
    for candidate in candidates:
        parts = [
            candidate.get("gene_id", ""),
            candidate.get("symbol", ""),
            candidate.get("description", ""),
            candidate.get("url", ""),
        ]
        chunks.append("|".join(part for part in parts if part))
    return ";".join(chunks)
