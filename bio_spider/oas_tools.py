from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator


AA_ALPHABET = set("ACDEFGHIKLMNPQRSTVWY")
DEFAULT_CATEGORY_FIELDS = [
    "source_dataset",
    "species",
    "b_source",
    "b_type",
    "vaccine",
    "disease",
    "isotype",
    "isotype_heavy",
    "isotype_light",
    "pairing_method",
    "pairing_validated",
    "productive_heavy",
    "productive_light",
    "v_call_heavy",
    "d_call_heavy",
    "j_call_heavy",
    "v_call_light",
    "j_call_light",
    "study_author",
]
SEQUENCE_FIELDS = [
    "antibody_heavy_sequence",
    "antibody_light_sequence",
    "antibody_sequence",
    "cdr1_heavy",
    "cdr2_heavy",
    "cdr3_heavy",
    "cdr1_light",
    "cdr2_light",
    "cdr3_light",
]
NORMALIZED_FIELDS = [
    "antibody_id",
    "antibody_sequence_hash",
    "source_dataset",
    "species",
    "disease",
    "b_source",
    "b_type",
    "isotype_heavy",
    "isotype_light",
    "v_call_heavy",
    "d_call_heavy",
    "j_call_heavy",
    "v_call_light",
    "j_call_light",
    "cdr1_heavy",
    "cdr2_heavy",
    "cdr3_heavy",
    "cdr1_light",
    "cdr2_light",
    "cdr3_light",
    "junction_aa_heavy",
    "junction_aa_light",
    "antibody_heavy_sequence",
    "antibody_light_sequence",
    "productive_heavy",
    "productive_light",
    "pairing_validated",
    "study_link",
    "study_author",
]


@dataclass
class ColumnStats:
    name: str
    non_empty: int = 0
    unique_values: set[str] | None = None
    top_values: Counter[str] | None = None


class NumericStats:
    def __init__(self) -> None:
        self.count = 0
        self.min_value: float | None = None
        self.max_value: float | None = None
        self.total = 0.0

    def add(self, value: float) -> None:
        if math.isnan(value):
            return
        self.count += 1
        self.total += value
        self.min_value = value if self.min_value is None else min(self.min_value, value)
        self.max_value = value if self.max_value is None else max(self.max_value, value)

    def to_json(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "min": self.min_value,
            "max": self.max_value,
            "avg": self.total / self.count if self.count else None,
        }


def iter_records(path: Path, batch_size: int = 5000) -> Iterator[dict[str, Any]]:
    file_type = delimited_file_type(path)
    if file_type in {"csv", "tsv"}:
        yield from iter_delimited_records(path, file_type)
        return
    suffix = path.suffix.lower()
    if suffix == ".jsonl":
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    payload = json.loads(line)
                    if isinstance(payload, dict):
                        yield payload
        return
    if suffix == ".parquet":
        try:
            import pyarrow.parquet as pq  # type: ignore
        except ImportError as exc:
            raise RuntimeError("Reading parquet input requires optional dependency: pyarrow") from exc
        parquet_file = pq.ParquetFile(path)
        for batch in parquet_file.iter_batches(batch_size=batch_size):
            for row in batch.to_pylist():
                yield row
        return
    raise ValueError(f"unsupported OAS input format: {path.suffix}")


def read_fieldnames(path: Path) -> list[str]:
    file_type = delimited_file_type(path)
    if file_type in {"csv", "tsv"}:
        return read_delimited_fieldnames(path, file_type)
    for row in iter_records(path):
        return list(row.keys())
    return []


def delimited_file_type(path: Path) -> str | None:
    name = path.name.lower()
    if name.endswith(".csv") or name.endswith(".csv.gz"):
        return "csv"
    if name.endswith(".tsv") or name.endswith(".tsv.gz"):
        return "tsv"
    return None


def iter_delimited_records(path: Path, file_type: str) -> Iterator[dict[str, Any]]:
    delimiter = "\t" if file_type == "tsv" else ","
    with open_text(path) as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        header, metadata = read_header_and_metadata(reader)
        if not header:
            return
        for values in reader:
            if not values:
                continue
            row = dict(zip(header, values))
            for key, value in metadata.items():
                row.setdefault(f"oas_metadata_{key}", stringify(value))
            yield row


def read_delimited_fieldnames(path: Path, file_type: str) -> list[str]:
    delimiter = "\t" if file_type == "tsv" else ","
    with open_text(path) as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        header, metadata = read_header_and_metadata(reader)
    if not header:
        return []
    metadata_fields = [f"oas_metadata_{key}" for key in metadata]
    return header + [field for field in metadata_fields if field not in header]


def open_text(path: Path):
    if path.name.lower().endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8-sig", newline="")
    return path.open("r", encoding="utf-8-sig", newline="")


def read_header_and_metadata(reader: csv._reader) -> tuple[list[str], dict[str, Any]]:
    try:
        first_row = next(reader)
    except StopIteration:
        return [], {}
    metadata = parse_oas_metadata_row(first_row)
    if metadata:
        try:
            header = next(reader)
        except StopIteration:
            return [], metadata
        return header, metadata
    return first_row, {}


def parse_oas_metadata_row(row: list[str]) -> dict[str, Any]:
    if len(row) != 1:
        return {}
    value = row[0].strip()
    if not value.startswith("{"):
        return {}
    try:
        metadata = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return metadata if isinstance(metadata, dict) else {}


def inspect_oas(
    input_path: Path,
    output_dir: Path,
    schema_path: Path | None = None,
    max_rows: int | None = None,
    sample_size: int = 20,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    fieldnames = read_fieldnames(input_path)
    column_stats = {
        field: ColumnStats(name=field, unique_values=set(), top_values=Counter()) for field in fieldnames
    }
    category_counters = {field: Counter() for field in DEFAULT_CATEGORY_FIELDS if field in fieldnames}
    sequence_stats = {field: NumericStats() for field in SEQUENCE_FIELDS if field in fieldnames}
    invalid_sequence_counts = Counter()
    completeness = Counter()
    samples: list[dict[str, Any]] = []
    rows_seen = 0

    for row in iter_records(input_path):
        rows_seen += 1
        if len(samples) < sample_size:
            samples.append({field: stringify(row.get(field, "")) for field in fieldnames})
        for field in fieldnames:
            value = stringify(row.get(field, "")).strip()
            if not value:
                continue
            stats = column_stats[field]
            stats.non_empty += 1
            if stats.unique_values is not None and len(stats.unique_values) < 1000:
                stats.unique_values.add(value)
            if stats.top_values is not None:
                stats.top_values[value] += 1
        for field, counter in category_counters.items():
            value = stringify(row.get(field, "")).strip()
            if value:
                counter[value] += 1
        for field, stats in sequence_stats.items():
            sequence = stringify(row.get(field, "")).strip()
            if sequence:
                stats.add(float(len(sequence)))
                if not is_valid_aa_sequence(sequence.replace("[SEP]", "")):
                    invalid_sequence_counts[field] += 1
        if truthy(row.get("pairing_validated")):
            completeness["pairing_validated"] += 1
        if stringify(row.get("antibody_heavy_sequence", "")).strip():
            completeness["has_heavy_sequence"] += 1
        if stringify(row.get("antibody_light_sequence", "")).strip():
            completeness["has_light_sequence"] += 1
        if stringify(row.get("antibody_heavy_sequence", "")).strip() and stringify(
            row.get("antibody_light_sequence", "")
        ).strip():
            completeness["has_heavy_and_light_sequence"] += 1
        if truthy(row.get("productive_heavy")) and truthy(row.get("productive_light")):
            completeness["productive_heavy_and_light"] += 1
        if max_rows is not None and rows_seen >= max_rows:
            break

    schema_summary = read_schema_summary(schema_path) if schema_path else {}
    profile = {
        "input": str(input_path),
        "schema": str(schema_path) if schema_path else "",
        "rows_profiled": rows_seen,
        "max_rows": max_rows,
        "columns": len(fieldnames),
        "schema_summary": schema_summary,
        "completeness": dict(completeness),
        "sequence_stats": {field: stats.to_json() for field, stats in sequence_stats.items()},
        "invalid_sequence_counts": dict(invalid_sequence_counts),
        "top_categories": {
            field: [{"value": value, "count": count} for value, count in counter.most_common(20)]
            for field, counter in category_counters.items()
        },
        "recommended_next_steps": recommended_next_steps(fieldnames),
    }
    write_json(output_dir / "oas_profile.json", profile)
    write_columns_csv(output_dir / "oas_columns.csv", column_stats, rows_seen)
    write_key_candidates(output_dir / "oas_key_candidates.csv", fieldnames, column_stats)
    write_jsonl(output_dir / "oas_sample_records.jsonl", samples)
    return profile


def export_oas_docs(
    input_path: Path,
    output_dir: Path,
    max_records: int | None = None,
    min_complete: bool = True,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    normalized_csv = output_dir / "oas_records_normalized.csv"
    text_jsonl = output_dir / "oas_text_corpus.jsonl"
    text_preview_csv = output_dir / "oas_text_preview.csv"
    translation_jsonl = output_dir / "oas_translation_pairs.jsonl"
    classification_csv = output_dir / "oas_classification_labels.csv"
    manifest_path = output_dir / "oas_export_manifest.json"

    exported = 0
    scanned = 0
    skipped_incomplete = 0
    label_fields = [
        "sample_id",
        "is_paired",
        "species",
        "disease",
        "b_source",
        "b_type",
        "isotype_heavy",
        "isotype_light",
        "heavy_v_family",
        "light_v_family",
        "productive_pair",
    ]
    preview_fields = [
        "sample_id",
        "text_en",
        "text_zh",
        "species",
        "disease",
        "b_source",
        "b_type",
        "isotype_heavy",
        "isotype_light",
        "heavy_v_family",
        "light_v_family",
        "productive_pair",
        "cdr3_heavy",
        "cdr3_light",
        "heavy_sequence_length",
        "light_sequence_length",
    ]

    with normalized_csv.open("w", encoding="utf-8", newline="") as norm_handle, text_jsonl.open(
        "w", encoding="utf-8"
    ) as text_handle, text_preview_csv.open(
        "w", encoding="utf-8", newline=""
    ) as preview_handle, translation_jsonl.open("w", encoding="utf-8") as translation_handle, classification_csv.open(
        "w", encoding="utf-8", newline=""
    ) as label_handle:
        norm_writer = csv.DictWriter(norm_handle, fieldnames=NORMALIZED_FIELDS, extrasaction="ignore")
        preview_writer = csv.DictWriter(preview_handle, fieldnames=preview_fields)
        label_writer = csv.DictWriter(label_handle, fieldnames=label_fields)
        norm_writer.writeheader()
        preview_writer.writeheader()
        label_writer.writeheader()

        for row in iter_records(input_path):
            scanned += 1
            normalized = normalize_oas_record(row)
            if min_complete and not has_complete_pair(normalized):
                skipped_incomplete += 1
                continue
            texts = build_oas_texts(normalized)
            labels = build_oas_labels(normalized)
            norm_writer.writerow({field: normalized.get(field, "") for field in NORMALIZED_FIELDS})
            label_writer.writerow({field: labels.get(field, "") for field in label_fields})
            preview_writer.writerow(
                {
                    "sample_id": labels["sample_id"],
                    "text_en": texts["text_en"],
                    "text_zh": texts["text_zh"],
                    "species": labels.get("species", ""),
                    "disease": labels.get("disease", ""),
                    "b_source": labels.get("b_source", ""),
                    "b_type": labels.get("b_type", ""),
                    "isotype_heavy": labels.get("isotype_heavy", ""),
                    "isotype_light": labels.get("isotype_light", ""),
                    "heavy_v_family": labels.get("heavy_v_family", ""),
                    "light_v_family": labels.get("light_v_family", ""),
                    "productive_pair": labels.get("productive_pair", ""),
                    "cdr3_heavy": normalized.get("cdr3_heavy", ""),
                    "cdr3_light": normalized.get("cdr3_light", ""),
                    "heavy_sequence_length": len(normalized.get("antibody_heavy_sequence", "")),
                    "light_sequence_length": len(normalized.get("antibody_light_sequence", "")),
                }
            )
            text_handle.write(
                json.dumps(
                    {
                        "sample_id": labels["sample_id"],
                        "source": "oas_paired",
                        "text_en": texts["text_en"],
                        "text_zh": texts["text_zh"],
                        "labels": labels,
                        "sequence": {
                            "heavy": normalized.get("antibody_heavy_sequence", ""),
                            "light": normalized.get("antibody_light_sequence", ""),
                        },
                        "cdrs": {
                            "heavy": [
                                normalized.get("cdr1_heavy", ""),
                                normalized.get("cdr2_heavy", ""),
                                normalized.get("cdr3_heavy", ""),
                            ],
                            "light": [
                                normalized.get("cdr1_light", ""),
                                normalized.get("cdr2_light", ""),
                                normalized.get("cdr3_light", ""),
                            ],
                        },
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                + "\n"
            )
            translation_handle.write(
                json.dumps(
                    {
                        "sample_id": labels["sample_id"],
                        "task": "translate_antibody_record_en_to_zh",
                        "source_language": "en",
                        "target_language": "zh",
                        "source_text": texts["text_en"],
                        "target_text": texts["text_zh"],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                + "\n"
            )
            exported += 1
            if max_records is not None and exported >= max_records:
                break

    manifest = {
        "input": str(input_path),
        "scanned_records": scanned,
        "exported_records": exported,
        "skipped_incomplete": skipped_incomplete,
        "min_complete": min_complete,
        "outputs": {
            "normalized_records": normalized_csv.name,
            "text_corpus": text_jsonl.name,
            "text_preview": text_preview_csv.name,
            "translation_pairs": translation_jsonl.name,
            "classification_labels": classification_csv.name,
        },
        "notes": [
            "OAS records are antibody sequence records, not therapeutic-antibody drug records.",
            "Use antibody_id or antibody_sequence_hash as internal keys.",
            "The provided sample has no therapeutic antibody name field, so Wiki/UniProt enrichment should be attached only when a trusted external name/target mapping is available.",
        ],
    }
    write_json(manifest_path, manifest)
    return manifest


def normalize_oas_record(row: dict[str, Any]) -> dict[str, str]:
    normalized = {field: stringify(row.get(field, "")).strip() for field in NORMALIZED_FIELDS}
    if not normalized.get("antibody_id"):
        normalized["antibody_id"] = first_nonempty(
            row,
            "sample_id",
            "sequence_id",
            "sequence_id_heavy",
            "sequence_id_light",
        )
    if first_nonempty(row, "sequence_id_heavy") and first_nonempty(row, "sequence_id_light"):
        normalized["antibody_id"] = (
            f"{first_nonempty(row, 'sequence_id_heavy')}::{first_nonempty(row, 'sequence_id_light')}"
        )
    normalized["source_dataset"] = normalized["source_dataset"] or first_nonempty(row, "source_dataset", "oas_metadata_Run")
    normalized["species"] = normalized["species"] or first_nonempty(row, "species", "oas_metadata_Species")
    normalized["disease"] = normalized["disease"] or first_nonempty(row, "disease", "oas_metadata_Disease")
    normalized["b_source"] = normalized["b_source"] or first_nonempty(row, "b_source", "oas_metadata_BSource")
    normalized["b_type"] = normalized["b_type"] or first_nonempty(row, "b_type", "oas_metadata_BType")
    normalized["isotype_heavy"] = normalized["isotype_heavy"] or first_nonempty(
        row, "isotype_heavy", "isotype", "oas_metadata_Isotype"
    )
    normalized["isotype_light"] = normalized["isotype_light"] or first_nonempty(row, "isotype_light", "locus_light")
    normalized["cdr1_heavy"] = first_nonempty(row, "cdr1_aa_heavy") or normalized["cdr1_heavy"] or first_nonempty(row, "cdr1_heavy")
    normalized["cdr2_heavy"] = first_nonempty(row, "cdr2_aa_heavy") or normalized["cdr2_heavy"] or first_nonempty(row, "cdr2_heavy")
    normalized["cdr3_heavy"] = first_nonempty(row, "cdr3_aa_heavy") or normalized["cdr3_heavy"] or first_nonempty(row, "cdr3_heavy")
    normalized["cdr1_light"] = first_nonempty(row, "cdr1_aa_light") or normalized["cdr1_light"] or first_nonempty(row, "cdr1_light")
    normalized["cdr2_light"] = first_nonempty(row, "cdr2_aa_light") or normalized["cdr2_light"] or first_nonempty(row, "cdr2_light")
    normalized["cdr3_light"] = first_nonempty(row, "cdr3_aa_light") or normalized["cdr3_light"] or first_nonempty(row, "cdr3_light")
    normalized["antibody_heavy_sequence"] = normalized["antibody_heavy_sequence"] or first_nonempty(
        row, "sequence_alignment_aa_heavy", "v_sequence_alignment_aa_heavy"
    )
    normalized["antibody_light_sequence"] = normalized["antibody_light_sequence"] or first_nonempty(
        row, "sequence_alignment_aa_light", "v_sequence_alignment_aa_light"
    )
    normalized["study_link"] = normalized["study_link"] or first_nonempty(row, "study_link", "oas_metadata_Link")
    normalized["study_author"] = normalized["study_author"] or first_nonempty(row, "study_author", "oas_metadata_Author")
    if not normalized.get("antibody_sequence_hash"):
        joined_sequence = (
            normalized.get("antibody_heavy_sequence", "")
            + "[SEP]"
            + normalized.get("antibody_light_sequence", "")
        )
        if joined_sequence != "[SEP]":
            normalized["antibody_sequence_hash"] = hashlib.sha256(joined_sequence.encode("utf-8")).hexdigest()[:16]
    if not normalized.get("pairing_validated") and first_nonempty(row, "oas_metadata_Chain").lower() == "paired":
        normalized["pairing_validated"] = "True"
    return normalized


def build_oas_texts(row: dict[str, str]) -> dict[str, str]:
    sample_id = row.get("antibody_id") or row.get("antibody_sequence_hash") or "unknown"
    species = value_or_unknown(row.get("species"))
    disease = value_or_unknown(row.get("disease"))
    b_source = value_or_unknown(row.get("b_source"))
    b_type = value_or_unknown(row.get("b_type"))
    heavy_v = value_or_unknown(row.get("v_call_heavy"))
    heavy_d = value_or_unknown(row.get("d_call_heavy"))
    heavy_j = value_or_unknown(row.get("j_call_heavy"))
    light_v = value_or_unknown(row.get("v_call_light"))
    light_j = value_or_unknown(row.get("j_call_light"))
    isotype_heavy = value_or_unknown(row.get("isotype_heavy"))
    isotype_light = value_or_unknown(row.get("isotype_light"))
    cdrh = [value_or_unknown(row.get("cdr1_heavy")), value_or_unknown(row.get("cdr2_heavy")), value_or_unknown(row.get("cdr3_heavy"))]
    cdrl = [value_or_unknown(row.get("cdr1_light")), value_or_unknown(row.get("cdr2_light")), value_or_unknown(row.get("cdr3_light"))]
    heavy_len = len(row.get("antibody_heavy_sequence", ""))
    light_len = len(row.get("antibody_light_sequence", ""))

    text_en = (
        f"OAS paired antibody record {sample_id} is a paired {species} antibody sequence. "
        f"The sample context is disease or exposure '{disease}', B cell source '{b_source}', and B cell type '{b_type}'. "
        f"The heavy chain isotype is {isotype_heavy}, and the light chain annotation is {isotype_light}. "
        f"The heavy chain uses V/D/J genes {heavy_v}, {heavy_d}, and {heavy_j}; the light chain uses V/J genes {light_v} and {light_j}. "
        f"The heavy-chain CDR1, CDR2, and CDR3 amino acid sequences are {cdrh[0]}, {cdrh[1]}, and {cdrh[2]}. "
        f"The light-chain CDR1, CDR2, and CDR3 amino acid sequences are {cdrl[0]}, {cdrl[1]}, and {cdrl[2]}. "
        f"The heavy and light chain sequence lengths are {heavy_len} and {light_len} amino acids."
    )
    text_zh = (
        f"OAS 配对抗体记录 {sample_id} 是一条配对的 {species} 抗体序列。"
        f"样本背景为疾病或暴露“{disease}”，B 细胞来源为“{b_source}”，B 细胞类型为“{b_type}”。"
        f"重链同种型为 {isotype_heavy}，轻链注释为 {isotype_light}。"
        f"重链使用的 V/D/J 基因为 {heavy_v}、{heavy_d} 和 {heavy_j}；轻链使用的 V/J 基因为 {light_v} 和 {light_j}。"
        f"重链 CDR1、CDR2 和 CDR3 氨基酸序列分别为 {cdrh[0]}、{cdrh[1]} 和 {cdrh[2]}。"
        f"轻链 CDR1、CDR2 和 CDR3 氨基酸序列分别为 {cdrl[0]}、{cdrl[1]} 和 {cdrl[2]}。"
        f"重链和轻链序列长度分别为 {heavy_len} 和 {light_len} 个氨基酸。"
    )
    return {"text_en": text_en, "text_zh": text_zh}


def build_oas_labels(row: dict[str, str]) -> dict[str, str]:
    return {
        "sample_id": row.get("antibody_id") or row.get("antibody_sequence_hash", ""),
        "is_paired": str(bool(row.get("antibody_heavy_sequence") and row.get("antibody_light_sequence"))),
        "species": row.get("species", ""),
        "disease": row.get("disease", ""),
        "b_source": row.get("b_source", ""),
        "b_type": row.get("b_type", ""),
        "isotype_heavy": row.get("isotype_heavy", ""),
        "isotype_light": row.get("isotype_light", ""),
        "heavy_v_family": gene_family(row.get("v_call_heavy", "")),
        "light_v_family": gene_family(row.get("v_call_light", "")),
        "productive_pair": str(truthy(row.get("productive_heavy")) and truthy(row.get("productive_light"))),
    }


def read_schema_summary(schema_path: Path | None) -> dict[str, Any]:
    if not schema_path or not schema_path.exists():
        return {}
    tables: dict[str, dict[str, Any]] = {}
    with schema_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            table = row.get("table", "")
            if not table:
                continue
            current = tables.setdefault(
                table,
                {
                    "path": row.get("path", ""),
                    "rows": row.get("rows", ""),
                    "columns": [],
                },
            )
            current["columns"].append(
                {
                    "column_name": row.get("column_name", ""),
                    "arrow_type": row.get("arrow_type", ""),
                }
            )
    return tables


def write_columns_csv(path: Path, column_stats: dict[str, ColumnStats], rows_seen: int) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["column_name", "non_empty", "fill_rate", "unique_observed", "top_values"],
        )
        writer.writeheader()
        for field, stats in column_stats.items():
            top_values = []
            if stats.top_values:
                top_values = [f"{value}:{count}" for value, count in stats.top_values.most_common(5)]
            writer.writerow(
                {
                    "column_name": field,
                    "non_empty": stats.non_empty,
                    "fill_rate": f"{(stats.non_empty / rows_seen):.4f}" if rows_seen else "0",
                    "unique_observed": len(stats.unique_values or []),
                    "top_values": "; ".join(top_values),
                }
            )


def write_key_candidates(path: Path, fieldnames: list[str], column_stats: dict[str, ColumnStats]) -> None:
    candidates = []
    for field in fieldnames:
        lower = field.lower()
        role = ""
        use = ""
        if field == "antibody_id":
            role = "internal_primary_key"
            use = "Use as the stable OAS record key."
        elif field == "antibody_sequence_hash":
            role = "sequence_dedup_key"
            use = "Use for deduplication and sequence-level joins."
        elif field in {"study_link", "study_author", "run_id", "source_dataset", "source_file_heavy", "source_file_light"}:
            role = "source_metadata_key"
            use = "Use to trace records back to OAS study/source files."
        elif "sequence" in lower or lower.startswith("cdr") or lower.startswith("junction"):
            role = "sequence_feature"
            use = "Use for sequence modeling, clustering, or similarity search; not a direct Wiki/UniProt name."
        elif field in {"disease", "vaccine", "species", "b_source", "b_type", "isotype", "isotype_heavy", "isotype_light"}:
            role = "biological_label"
            use = "Use as classification/conditioning labels."
        elif lower.endswith("_call_heavy") or lower.endswith("_call_light"):
            role = "germline_gene_annotation"
            use = "Use as V/D/J gene labels for antibody-sequence tasks."
        elif "name" in lower:
            role = "possible_external_name"
            use = "Potential external lookup key if populated and verified."
        else:
            continue
        candidates.append(
            {
                "column_name": field,
                "role": role,
                "non_empty": column_stats[field].non_empty if field in column_stats else "",
                "use": use,
            }
        )
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["column_name", "role", "non_empty", "use"])
        writer.writeheader()
        writer.writerows(candidates)


def recommended_next_steps(fieldnames: list[str]) -> list[str]:
    steps = [
        "Use antibody_id as the internal OAS record key and antibody_sequence_hash for sequence deduplication.",
        "Use heavy/light sequences, CDRs, V/D/J calls, species, disease, and isotype as antibody LLM pretraining and classification fields.",
        "Do not use UniProt target enrichment unless a trusted antibody name or target mapping is available.",
    ]
    if not any("name" in field.lower() for field in fieldnames):
        steps.append("No antibody_name/therapeutic_name field was found; external Wiki/DrugBank lookup requires a separate name or target mapping table.")
    return steps


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def has_complete_pair(row: dict[str, Any]) -> bool:
    return bool(stringify(row.get("antibody_heavy_sequence", "")).strip()) and bool(
        stringify(row.get("antibody_light_sequence", "")).strip()
    )


def is_valid_aa_sequence(sequence: str) -> bool:
    return bool(sequence) and all(char in AA_ALPHABET for char in sequence if char.isalpha())


def truthy(value: Any) -> bool:
    return stringify(value).strip().lower() in {"true", "t", "1", "yes", "y"}


def stringify(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def first_nonempty(row: dict[str, Any], *fields: str) -> str:
    for field in fields:
        value = stringify(row.get(field, "")).strip()
        if value:
            return value
    return ""


def value_or_unknown(value: Any) -> str:
    value = stringify(value).strip()
    return value if value else "unknown"


def gene_family(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    return value.split("-")[0].split("*")[0]
