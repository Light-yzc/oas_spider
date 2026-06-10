from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .targets import TargetResolver
from .text import collapse_text
from .uniprot import UniProtClient
from .wiki import WikiClient, WikiResult


CSV_FIELDS = [
    "drug_name",
    "wiki_languages",
    "wiki_page",
    "wiki_url",
    "medical_uses",
    "mechanism",
    "target_symbol",
    "target_alias",
    "target_source",
    "uniprot_accession",
    "uniprot_id",
    "uniprot_gene",
    "protein_name",
    "function",
    "pharmaceutical",
    "subunit",
    "subcellular_location",
    "structure_summary",
    "pdb_ids",
    "alphafold_ids",
    "status",
]

MISSING_FIELDS = [
    "drug_name",
    "target_symbol",
    "target_alias",
    "reason",
    "wiki_page",
    "status",
]


@dataclass
class PipelineSummary:
    total: int
    ok: int
    needs_review: int
    results_csv: Path
    results_jsonl: Path
    missing_targets_csv: Path


def read_drug_names(path: Path) -> list[str]:
    if not path.exists():
        raise FileNotFoundError(path)
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or "name" not in reader.fieldnames:
                raise ValueError(f"{path} must contain a 'name' column")
            names = [(row.get("name") or "").strip() for row in reader]
    else:
        with path.open("r", encoding="utf-8") as handle:
            names = [line.strip() for line in handle]
    return dedupe_preserve_order(name for name in names if name and not name.startswith("#"))


def dedupe_preserve_order(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        key = value.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(value)
    return result


def run_pipeline(
    drug_names: list[str],
    output_dir: Path,
    languages: list[str],
    wiki_client: WikiClient,
    target_resolver: TargetResolver,
    uniprot_client: UniProtClient,
) -> PipelineSummary:
    output_dir.mkdir(parents=True, exist_ok=True)
    results_csv = output_dir / "results.csv"
    results_jsonl = output_dir / "results.jsonl"
    missing_targets_csv = output_dir / "missing_targets.csv"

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

        for drug_name in drug_names:
            record = process_drug(
                drug_name=drug_name,
                languages=languages,
                wiki_client=wiki_client,
                target_resolver=target_resolver,
                uniprot_client=uniprot_client,
            )
            csv_writer.writerow(record["csv"])
            jsonl_handle.write(json.dumps(record["json"], ensure_ascii=False, sort_keys=True) + "\n")

            if record["needs_review"]:
                needs_review += 1
                missing_writer.writerow(record["missing"])
            else:
                ok += 1

    return PipelineSummary(
        total=len(drug_names),
        ok=ok,
        needs_review=needs_review,
        results_csv=results_csv,
        results_jsonl=results_jsonl,
        missing_targets_csv=missing_targets_csv,
    )


def process_drug(
    drug_name: str,
    languages: list[str],
    wiki_client: WikiClient,
    target_resolver: TargetResolver,
    uniprot_client: UniProtClient,
) -> dict[str, Any]:
    statuses: list[str] = []
    wiki_result = wiki_client.fetch_sections(drug_name, languages)
    medical_text = wiki_result.section_text("medical_uses")
    mechanism_text = wiki_result.section_text("mechanism")

    if not medical_text:
        statuses.append("missing_wiki_medical_uses")
    if not mechanism_text:
        statuses.append("missing_wiki_mechanism")

    target = target_resolver.resolve(drug_name, mechanism_text=mechanism_text, medical_text=medical_text)
    uniprot_lookup = None
    parsed_uniprot: dict[str, Any] | None = None
    needs_review = False
    missing_reason = ""

    if target is None:
        statuses.append("missing_target")
        needs_review = True
        missing_reason = "No target resolved from manual table or Wiki mechanism/medical text"
    else:
        uniprot_lookup = uniprot_client.lookup_target(target)
        if uniprot_lookup.ok:
            parsed_uniprot = uniprot_lookup.parsed
        else:
            statuses.append(f"uniprot_{uniprot_lookup.status}")
            needs_review = True
            missing_reason = uniprot_lookup.message or f"UniProt lookup status: {uniprot_lookup.status}"

    if not statuses:
        statuses.append("ok")

    csv_row = build_csv_row(
        drug_name=drug_name,
        wiki_result=wiki_result,
        medical_text=medical_text,
        mechanism_text=mechanism_text,
        target=target,
        parsed_uniprot=parsed_uniprot,
        status=";".join(statuses),
    )
    json_record = {
        "drug_name": drug_name,
        "status": statuses,
        "wiki": wiki_result.to_json(),
        "target": target.to_json() if target else None,
        "uniprot": uniprot_lookup.to_json() if uniprot_lookup else None,
    }
    missing_row = {
        "drug_name": drug_name,
        "target_symbol": target.symbol if target else "",
        "target_alias": target.alias if target else "",
        "reason": missing_reason,
        "wiki_page": wiki_result.primary_page_title,
        "status": ";".join(statuses),
    }
    return {
        "csv": csv_row,
        "json": json_record,
        "missing": missing_row,
        "needs_review": needs_review,
    }


def build_csv_row(
    drug_name: str,
    wiki_result: WikiResult,
    medical_text: str,
    mechanism_text: str,
    target: Any,
    parsed_uniprot: dict[str, Any] | None,
    status: str,
) -> dict[str, str]:
    parsed_uniprot = parsed_uniprot or {}
    return {
        "drug_name": drug_name,
        "wiki_languages": ",".join(wiki_result.languages_used),
        "wiki_page": wiki_result.primary_page_title,
        "wiki_url": wiki_result.primary_url,
        "medical_uses": collapse_text(medical_text),
        "mechanism": collapse_text(mechanism_text),
        "target_symbol": target.symbol if target else "",
        "target_alias": target.alias if target else "",
        "target_source": target.source if target else "",
        "uniprot_accession": parsed_uniprot.get("accession", ""),
        "uniprot_id": parsed_uniprot.get("uniprot_id", ""),
        "uniprot_gene": parsed_uniprot.get("gene", ""),
        "protein_name": parsed_uniprot.get("protein_name", ""),
        "function": collapse_text(parsed_uniprot.get("function", "")),
        "pharmaceutical": collapse_text(parsed_uniprot.get("pharmaceutical", "")),
        "subunit": collapse_text(parsed_uniprot.get("subunit", "")),
        "subcellular_location": collapse_text(parsed_uniprot.get("subcellular_location", "")),
        "structure_summary": parsed_uniprot.get("structure_summary", ""),
        "pdb_ids": ";".join(parsed_uniprot.get("pdb_ids", [])),
        "alphafold_ids": ";".join(parsed_uniprot.get("alphafold_ids", [])),
        "status": status,
    }
