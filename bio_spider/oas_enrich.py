from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .oas_tools import iter_records, normalize_oas_record
from .pipeline import CSV_FIELDS, process_drug
from .targets import TargetCandidate, TargetResolver, normalize_drug_key
from .uniprot import UniProtClient
from .wiki import WikiClient


OAS_JOIN_FIELDS = [
    "oas_join_key",
    "oas_antibody_id",
    "oas_sequence_hash",
    "oas_species",
    "oas_disease",
    "oas_b_source",
    "oas_b_type",
    "oas_isotype_heavy",
    "oas_isotype_light",
    "oas_v_call_heavy",
    "oas_j_call_heavy",
    "oas_v_call_light",
    "oas_j_call_light",
    "oas_cdr3_heavy",
    "oas_cdr3_light",
]


@dataclass(frozen=True)
class OASMapping:
    join_value: str
    drug_name: str = ""
    target_symbol: str = ""
    target_alias: str = ""


def load_oas_mapping(path: Path, join_key: str) -> dict[str, OASMapping]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"{path} has no header")
        name_candidates = ["drug_name", "antibody_name", "name", "therapeutic_name"]
        mappings = {}
        for row in reader:
            join_value = (row.get(join_key) or "").strip()
            if not join_value:
                continue
            drug_name = next(((row.get(field) or "").strip() for field in name_candidates if row.get(field)), "")
            mappings[join_value] = OASMapping(
                join_value=join_value,
                drug_name=drug_name,
                target_symbol=(row.get("target_symbol") or "").strip(),
                target_alias=(row.get("target_alias") or "").strip(),
            )
    return mappings


def run_oas_enrichment(
    input_path: Path,
    mapping_path: Path,
    output_dir: Path,
    join_key: str,
    languages: list[str],
    wiki_client: WikiClient,
    target_resolver: TargetResolver,
    uniprot_client: UniProtClient,
    max_records: int | None = None,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    mappings = load_oas_mapping(mapping_path, join_key=join_key)
    enriched_csv = output_dir / "oas_enriched_results.csv"
    enriched_jsonl = output_dir / "oas_enriched_results.jsonl"
    missing_csv = output_dir / "oas_enriched_missing.csv"
    manifest_path = output_dir / "oas_enrich_manifest.json"

    scanned = 0
    matched = 0
    exported = 0
    skipped_unmapped = 0
    needs_review = 0
    ok = 0

    with enriched_csv.open("w", encoding="utf-8", newline="") as csv_handle, enriched_jsonl.open(
        "w", encoding="utf-8"
    ) as jsonl_handle, missing_csv.open("w", encoding="utf-8", newline="") as missing_handle:
        writer = csv.DictWriter(csv_handle, fieldnames=OAS_JOIN_FIELDS + CSV_FIELDS)
        missing_writer = csv.DictWriter(
            missing_handle,
            fieldnames=OAS_JOIN_FIELDS + ["drug_name", "target_symbol", "target_alias", "reason", "status"],
        )
        writer.writeheader()
        missing_writer.writeheader()

        for row in iter_records(input_path):
            scanned += 1
            join_value = str(row.get(join_key, "") or "").strip()
            mapping = mappings.get(join_value)
            if mapping is None:
                skipped_unmapped += 1
                continue
            matched += 1
            normalized = normalize_oas_record(row)
            drug_name = mapping.drug_name or mapping.join_value
            resolver = build_row_target_resolver(target_resolver, mapping, drug_name)
            record = process_drug(
                drug_name=drug_name,
                languages=languages,
                wiki_client=wiki_client,
                target_resolver=resolver,
                uniprot_client=uniprot_client,
            )
            oas_fields = build_oas_join_fields(normalized, join_value)
            writer.writerow({**oas_fields, **record["csv"]})
            jsonl_handle.write(
                json.dumps(
                    {
                        "oas": oas_fields,
                        "mapping": {
                            "join_key": join_key,
                            "join_value": mapping.join_value,
                            "drug_name": mapping.drug_name,
                            "target_symbol": mapping.target_symbol,
                            "target_alias": mapping.target_alias,
                        },
                        "enrichment": record["json"],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                + "\n"
            )
            if record["needs_review"]:
                needs_review += 1
                missing_writer.writerow(
                    {
                        **oas_fields,
                        "drug_name": drug_name,
                        "target_symbol": record["missing"].get("target_symbol", ""),
                        "target_alias": record["missing"].get("target_alias", ""),
                        "reason": record["missing"].get("reason", ""),
                        "status": record["missing"].get("status", ""),
                    }
                )
            else:
                ok += 1
            exported += 1
            if max_records is not None and exported >= max_records:
                break

    manifest = {
        "input": str(input_path),
        "mapping": str(mapping_path),
        "join_key": join_key,
        "mapping_rows": len(mappings),
        "scanned_records": scanned,
        "matched_records": matched,
        "skipped_unmapped": skipped_unmapped,
        "exported_records": exported,
        "ok": ok,
        "needs_review": needs_review,
        "outputs": {
            "results": enriched_csv.name,
            "results_jsonl": enriched_jsonl.name,
            "missing": missing_csv.name,
        },
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


def build_row_target_resolver(base_resolver: TargetResolver, mapping: OASMapping, drug_name: str) -> TargetResolver:
    manual_targets = dict(getattr(base_resolver, "manual_targets", {}))
    if mapping.target_symbol:
        manual_targets[normalize_drug_key(drug_name)] = TargetCandidate(
            symbol=mapping.target_symbol,
            alias=mapping.target_alias or mapping.target_symbol,
            source="oas_mapping",
            confidence=1.0,
        )
    return TargetResolver(manual_targets)


def build_oas_join_fields(row: dict[str, str], join_value: str) -> dict[str, str]:
    return {
        "oas_join_key": join_value,
        "oas_antibody_id": row.get("antibody_id", ""),
        "oas_sequence_hash": row.get("antibody_sequence_hash", ""),
        "oas_species": row.get("species", ""),
        "oas_disease": row.get("disease", ""),
        "oas_b_source": row.get("b_source", ""),
        "oas_b_type": row.get("b_type", ""),
        "oas_isotype_heavy": row.get("isotype_heavy", ""),
        "oas_isotype_light": row.get("isotype_light", ""),
        "oas_v_call_heavy": row.get("v_call_heavy", ""),
        "oas_j_call_heavy": row.get("j_call_heavy", ""),
        "oas_v_call_light": row.get("v_call_light", ""),
        "oas_j_call_light": row.get("j_call_light", ""),
        "oas_cdr3_heavy": row.get("cdr3_heavy", ""),
        "oas_cdr3_light": row.get("cdr3_light", ""),
    }
