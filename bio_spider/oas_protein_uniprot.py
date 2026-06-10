from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .http_cache import HttpClient
from .oas_protein_wiki import (
    ProteinCandidate,
    candidate_to_row,
    collect_oas_protein_candidates,
    count_scanned_records,
)
from .oas_tools import iter_records, normalize_oas_record
from .uniprot import UNIPROT_SEARCH_URL, parse_uniprot_entry, summarize_candidate


SPECIES_TO_ORGANISM_ID = {
    "human": "9606",
    "homo sapiens": "9606",
    "mouse": "10090",
    "mus musculus": "10090",
    "mouse_c57bl/6": "10090",
}


@dataclass(frozen=True)
class OASUniProtResult:
    status: str
    query: str
    organism_id: str
    reviewed: str
    parsed: dict[str, Any] | None = None
    candidates: list[dict[str, str]] | None = None
    message: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "query": self.query,
            "organism_id": self.organism_id,
            "reviewed": self.reviewed,
            "parsed": self.parsed,
            "candidates": self.candidates or [],
            "message": self.message,
        }


class OASUniProtClient:
    def __init__(self, http_client: HttpClient) -> None:
        self.http = http_client

    def lookup_gene(
        self,
        symbol: str,
        organism_id: str,
        reviewed: str = "true",
        size: int = 5,
    ) -> OASUniProtResult:
        reviewed_clause = "" if reviewed == "any" else f" AND (reviewed:{reviewed})"
        queries = [
            f"(gene:{symbol}) AND (organism_id:{organism_id}){reviewed_clause}",
            f"(protein_name:{symbol}) AND (organism_id:{organism_id}){reviewed_clause}",
        ]
        ambiguous: OASUniProtResult | None = None
        for query in queries:
            payload = self.http.get_json(
                UNIPROT_SEARCH_URL,
                {
                    "query": query,
                    "format": "json",
                    "size": size,
                },
            )
            results = payload.get("results", [])
            if not results:
                continue
            selected = select_uniprot_entry_for_gene(results, symbol)
            if selected is None:
                ambiguous = OASUniProtResult(
                    status="ambiguous",
                    query=query,
                    organism_id=organism_id,
                    reviewed=reviewed,
                    candidates=[summarize_candidate(entry) for entry in results],
                    message="UniProt returned multiple plausible entries for this OAS gene call.",
                )
                continue
            parsed = parse_uniprot_entry(selected, query=query)
            return OASUniProtResult(
                status="ok",
                query=query,
                organism_id=organism_id,
                reviewed=reviewed,
                parsed=parsed,
            )
        if ambiguous:
            return ambiguous
        return OASUniProtResult(
            status="not_found",
            query="; ".join(queries),
            organism_id=organism_id,
            reviewed=reviewed,
            message="No UniProt entry matched this OAS gene call and organism filter.",
        )


def run_oas_protein_uniprot(
    input_path: Path,
    output_dir: Path,
    uniprot_client: OASUniProtClient,
    organism_id: str | None = None,
    reviewed: str = "true",
    max_records: int | None = None,
    max_candidates: int | None = None,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    inferred_organism_id = organism_id or infer_primary_organism_id(input_path, max_records=max_records) or "9606"
    candidates = collect_oas_protein_candidates(input_path, max_records=max_records)
    ordered_candidates = sorted(candidates.values(), key=lambda item: (-item.count, item.query))
    if max_candidates is not None:
        ordered_candidates = ordered_candidates[:max_candidates]

    candidates_csv = output_dir / "oas_protein_candidates.csv"
    uniprot_csv = output_dir / "oas_protein_uniprot.csv"
    uniprot_jsonl = output_dir / "oas_protein_uniprot.jsonl"
    missing_csv = output_dir / "oas_protein_uniprot_missing.csv"
    manifest_path = output_dir / "oas_protein_uniprot_manifest.json"

    ok = 0
    missing = 0
    ambiguous = 0
    with candidates_csv.open("w", encoding="utf-8", newline="") as candidate_handle, uniprot_csv.open(
        "w", encoding="utf-8", newline=""
    ) as uniprot_handle, uniprot_jsonl.open("w", encoding="utf-8") as jsonl_handle, missing_csv.open(
        "w", encoding="utf-8", newline=""
    ) as missing_handle:
        candidate_writer = csv.DictWriter(
            candidate_handle,
            fieldnames=["query", "count", "source_fields", "raw_values", "example_oas_ids"],
        )
        uniprot_writer = csv.DictWriter(
            uniprot_handle,
            fieldnames=[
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
                "status",
            ],
        )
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
                "reason",
                "candidate_count",
            ],
        )
        candidate_writer.writeheader()
        uniprot_writer.writeheader()
        missing_writer.writeheader()

        for candidate in ordered_candidates:
            candidate_row = candidate_to_row(candidate)
            candidate_writer.writerow(candidate_row)
            lookup = uniprot_client.lookup_gene(
                candidate.query,
                organism_id=inferred_organism_id,
                reviewed=reviewed,
            )
            jsonl_handle.write(
                json.dumps(
                    {
                        "candidate": candidate_row,
                        "uniprot": lookup.to_json(),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                + "\n"
            )
            if lookup.status == "ok" and lookup.parsed:
                ok += 1
                parsed = lookup.parsed
                uniprot_writer.writerow(
                    {
                        **candidate_row,
                        "organism_id": inferred_organism_id,
                        "reviewed_filter": reviewed,
                        "uniprot_accession": parsed.get("accession", ""),
                        "uniprot_id": parsed.get("uniprot_id", ""),
                        "uniprot_gene": parsed.get("gene", ""),
                        "protein_name": parsed.get("protein_name", ""),
                        "function": parsed.get("function", ""),
                        "subcellular_location": parsed.get("subcellular_location", ""),
                        "structure_summary": parsed.get("structure_summary", ""),
                        "pdb_ids": ";".join(parsed.get("pdb_ids", [])),
                        "alphafold_ids": ";".join(parsed.get("alphafold_ids", [])),
                        "status": lookup.status,
                    }
                )
                continue
            if lookup.status == "ambiguous":
                ambiguous += 1
            else:
                missing += 1
            missing_writer.writerow(
                {
                    **candidate_row,
                    "organism_id": inferred_organism_id,
                    "reviewed_filter": reviewed,
                    "reason": lookup.message or lookup.status,
                    "candidate_count": str(len(lookup.candidates or [])),
                }
            )

    manifest = {
        "input": str(input_path),
        "scanned_records": count_scanned_records(input_path, max_records=max_records),
        "organism_id": inferred_organism_id,
        "reviewed_filter": reviewed,
        "candidate_count": len(candidates),
        "queried_candidates": len(ordered_candidates),
        "uniprot_ok": ok,
        "uniprot_missing": missing,
        "uniprot_ambiguous": ambiguous,
        "outputs": {
            "candidates": candidates_csv.name,
            "uniprot_results": uniprot_csv.name,
            "uniprot_jsonl": uniprot_jsonl.name,
            "missing": missing_csv.name,
        },
        "notes": [
            "This command maps OAS V/D/J gene calls to UniProt protein records.",
            "It does not infer therapeutic antibody targets.",
            "Use --reviewed any for OAS species or genes that lack reviewed Swiss-Prot entries.",
        ],
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


def infer_primary_organism_id(input_path: Path, max_records: int | None = None) -> str:
    counts: dict[str, int] = {}
    scanned = 0
    for row in iter_records(input_path):
        scanned += 1
        normalized = normalize_oas_record(row)
        organism_id = organism_id_from_species(normalized.get("species", ""))
        if organism_id:
            counts[organism_id] = counts.get(organism_id, 0) + 1
        if max_records is not None and scanned >= max_records:
            break
    if not counts:
        return ""
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]


def organism_id_from_species(species: str) -> str:
    normalized = " ".join((species or "").replace("_", " ").lower().split())
    if not normalized:
        return ""
    if normalized in SPECIES_TO_ORGANISM_ID:
        return SPECIES_TO_ORGANISM_ID[normalized]
    if "human" in normalized or "homo sapiens" in normalized:
        return "9606"
    if "mouse" in normalized or "mus musculus" in normalized:
        return "10090"
    return ""


def select_uniprot_entry_for_gene(results: list[dict[str, Any]], symbol: str) -> dict[str, Any] | None:
    if len(results) == 1:
        return results[0]
    normalized_symbol = symbol.upper()
    exact = []
    for entry in results:
        for gene in entry.get("genes", []):
            names = []
            gene_name = gene.get("geneName", {}).get("value")
            if gene_name:
                names.append(gene_name)
            names.extend(synonym.get("value", "") for synonym in gene.get("synonyms", []))
            if normalized_symbol in {name.upper() for name in names if name}:
                exact.append(entry)
                break
    reviewed_exact = [entry for entry in exact if "reviewed" in str(entry.get("entryType", "")).lower()]
    if len(reviewed_exact) == 1:
        return reviewed_exact[0]
    if len(exact) == 1:
        return exact[0]
    return None
