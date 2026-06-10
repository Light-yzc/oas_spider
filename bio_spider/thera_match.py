from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .http_cache import HttpClient
from .oas_enrich import build_oas_join_fields
from .oas_tools import iter_records, normalize_oas_record


DEFAULT_THERASABDAB_CSV_URL = (
    "https://opig.stats.ox.ac.uk/webapps/sabdab-sabpred/static/downloads/"
    "TheraSAbDab_SeqStruc_OnlineDownload.csv"
)
NA_VALUES = {"", "na", "nan", "none", "null", "n/a"}


@dataclass(frozen=True)
class TherapeuticSequence:
    sequence_id: str
    therapeutic: str
    target_raw: str
    target_symbol: str
    target_alias: str
    heavy: str
    light: str
    sequence_variant: str
    therapeutic_format: str
    clinical_trial: str
    status: str
    year_proposed: str
    alternative_names: str


@dataclass(frozen=True)
class ChainScore:
    identity: float
    coverage: float


@dataclass(frozen=True)
class TherapeuticMatch:
    therapeutic: TherapeuticSequence
    match_kind: str
    matched_chains: int
    heavy_identity: float
    light_identity: float
    heavy_coverage: float
    light_coverage: float
    combined_identity: float


class TherapeuticMatcher:
    def __init__(
        self,
        records: list[TherapeuticSequence],
        kmer_size: int = 9,
        candidate_limit: int = 200,
    ) -> None:
        self.records = records
        self.kmer_size = kmer_size
        self.candidate_limit = candidate_limit
        self.exact_heavy: dict[str, set[int]] = defaultdict(set)
        self.exact_light: dict[str, set[int]] = defaultdict(set)
        self.heavy_kmers: dict[str, set[int]] = defaultdict(set)
        self.light_kmers: dict[str, set[int]] = defaultdict(set)
        for index, record in enumerate(records):
            if record.heavy:
                self.exact_heavy[record.heavy].add(index)
                for kmer in iter_kmers(record.heavy, kmer_size):
                    self.heavy_kmers[kmer].add(index)
            if record.light:
                self.exact_light[record.light].add(index)
                for kmer in iter_kmers(record.light, kmer_size):
                    self.light_kmers[kmer].add(index)

    def match(
        self,
        heavy: str,
        light: str,
        min_identity: float,
        min_coverage: float,
        min_matched_chains: int,
        top_k: int,
    ) -> list[TherapeuticMatch]:
        candidates = set()
        if heavy:
            candidates.update(self.exact_heavy.get(heavy, set()))
        if light:
            candidates.update(self.exact_light.get(light, set()))
        if min_identity < 1.0 or not candidates:
            candidates.update(
                self._kmer_candidates(heavy, self.heavy_kmers)
                + self._kmer_candidates(light, self.light_kmers)
            )

        matches = []
        for index in candidates:
            record = self.records[index]
            heavy_score = chain_score(heavy, record.heavy)
            light_score = chain_score(light, record.light)
            matched_chains = 0
            if heavy and record.heavy and heavy_score.identity >= min_identity and heavy_score.coverage >= min_coverage:
                matched_chains += 1
            if light and record.light and light_score.identity >= min_identity and light_score.coverage >= min_coverage:
                matched_chains += 1
            if matched_chains < min_matched_chains:
                continue
            combined_identity = weighted_identity(
                [(heavy, record.heavy, heavy_score), (light, record.light, light_score)]
            )
            matches.append(
                TherapeuticMatch(
                    therapeutic=record,
                    match_kind=match_kind(heavy_score, light_score, matched_chains),
                    matched_chains=matched_chains,
                    heavy_identity=heavy_score.identity,
                    light_identity=light_score.identity,
                    heavy_coverage=heavy_score.coverage,
                    light_coverage=light_score.coverage,
                    combined_identity=combined_identity,
                )
            )
        matches.sort(
            key=lambda item: (
                item.combined_identity,
                item.matched_chains,
                item.heavy_coverage + item.light_coverage,
                item.therapeutic.therapeutic,
            ),
            reverse=True,
        )
        return matches[:top_k]

    def _kmer_candidates(self, sequence: str, index: dict[str, set[int]]) -> list[int]:
        if not sequence:
            return []
        counts: Counter[int] = Counter()
        for kmer in iter_kmers(sequence, self.kmer_size):
            for candidate in index.get(kmer, set()):
                counts[candidate] += 1
        return [candidate for candidate, _ in counts.most_common(self.candidate_limit)]


def run_oas_therapeutic_mapping(
    input_path: Path,
    output_dir: Path,
    join_key: str = "antibody_id",
    thera_csv_path: Path | None = None,
    thera_url: str = DEFAULT_THERASABDAB_CSV_URL,
    http_client: HttpClient | None = None,
    max_records: int | None = None,
    min_identity: float = 1.0,
    min_coverage: float = 1.0,
    min_matched_chains: int = 2,
    top_k: int = 3,
    kmer_size: int = 9,
    candidate_limit: int = 200,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    therapeutic_records, thera_source = load_therapeutic_records(thera_csv_path, thera_url, http_client)
    matcher = TherapeuticMatcher(therapeutic_records, kmer_size=kmer_size, candidate_limit=candidate_limit)

    mapping_csv = output_dir / "oas_therapeutic_mapping.csv"
    matches_csv = output_dir / "oas_therapeutic_matches.csv"
    unmatched_csv = output_dir / "oas_therapeutic_unmatched.csv"
    manifest_path = output_dir / "oas_therapeutic_mapping_manifest.json"

    mapping_fields = [
        join_key,
        "antibody_name",
        "target_symbol",
        "target_alias",
        "target_raw",
        "match_confidence",
        "match_kind",
        "matched_chains",
        "heavy_identity",
        "light_identity",
        "heavy_coverage",
        "light_coverage",
        "thera_format",
        "thera_clinical_trial",
        "thera_status",
        "thera_year_proposed",
        "thera_alternative_names",
        "thera_sequence_variant",
    ]
    match_fields = [
        "oas_join_key",
        "oas_antibody_id",
        "oas_sequence_hash",
        "antibody_name",
        "target_symbol",
        "target_alias",
        "target_raw",
        "match_status",
        "match_kind",
        "matched_chains",
        "combined_identity",
        "heavy_identity",
        "light_identity",
        "heavy_coverage",
        "light_coverage",
        "thera_format",
        "thera_clinical_trial",
        "thera_status",
        "thera_year_proposed",
        "thera_alternative_names",
        "thera_sequence_variant",
    ]
    unmatched_fields = [
        "oas_join_key",
        "oas_antibody_id",
        "oas_sequence_hash",
        "reason",
        "best_candidate",
        "best_combined_identity",
        "best_heavy_identity",
        "best_light_identity",
        "best_heavy_coverage",
        "best_light_coverage",
    ]

    scanned = 0
    accepted = 0
    ambiguous = 0
    unmatched = 0
    candidate_matches = 0

    with mapping_csv.open("w", encoding="utf-8", newline="") as mapping_handle, matches_csv.open(
        "w", encoding="utf-8", newline=""
    ) as matches_handle, unmatched_csv.open("w", encoding="utf-8", newline="") as unmatched_handle:
        mapping_writer = csv.DictWriter(mapping_handle, fieldnames=mapping_fields)
        matches_writer = csv.DictWriter(matches_handle, fieldnames=match_fields)
        unmatched_writer = csv.DictWriter(unmatched_handle, fieldnames=unmatched_fields)
        mapping_writer.writeheader()
        matches_writer.writeheader()
        unmatched_writer.writeheader()

        for row in iter_records(input_path):
            scanned += 1
            normalized = normalize_oas_record(row)
            join_value = str(row.get(join_key, "") or normalized.get(join_key, "") or "").strip()
            heavy = clean_sequence(normalized.get("antibody_heavy_sequence", ""))
            light = clean_sequence(normalized.get("antibody_light_sequence", ""))
            matches = matcher.match(
                heavy=heavy,
                light=light,
                min_identity=min_identity,
                min_coverage=min_coverage,
                min_matched_chains=min_matched_chains,
                top_k=top_k,
            )
            oas_fields = build_oas_join_fields(normalized, join_value)
            accepted_match = select_unique_best(matches)
            for match in matches:
                candidate_matches += 1
                matches_writer.writerow(
                    {
                        **match_row(oas_fields, match),
                        "match_status": "accepted" if accepted_match is match else "candidate",
                    }
                )
            if accepted_match is not None:
                accepted += 1
                mapping_writer.writerow(mapping_row(join_key, join_value, accepted_match))
            else:
                reason = "no_match"
                if matches:
                    reason = "ambiguous_match" if is_ambiguous(matches) else "below_unique_threshold"
                    if reason == "ambiguous_match":
                        ambiguous += 1
                    else:
                        unmatched += 1
                else:
                    unmatched += 1
                unmatched_writer.writerow(unmatched_row(oas_fields, reason, matches))
            if max_records is not None and scanned >= max_records:
                break

    manifest = {
        "input": str(input_path),
        "therapeutic_reference": thera_source,
        "join_key": join_key,
        "therapeutic_reference_records": len(therapeutic_records),
        "scanned_records": scanned,
        "accepted_mappings": accepted,
        "ambiguous_records": ambiguous,
        "unmatched_records": unmatched,
        "candidate_matches": candidate_matches,
        "thresholds": {
            "min_identity": min_identity,
            "min_coverage": min_coverage,
            "min_matched_chains": min_matched_chains,
            "top_k": top_k,
            "kmer_size": kmer_size,
            "candidate_limit": candidate_limit,
        },
        "outputs": {
            "mapping": mapping_csv.name,
            "matches": matches_csv.name,
            "unmatched": unmatched_csv.name,
        },
        "notes": [
            "Accepted rows are sequence-based candidate mappings from OAS records to Thera-SAbDab therapeutics.",
            "The default thresholds require both heavy and light chains to match exactly.",
            "Use the mapping CSV as input to oas-enrich, then manually review ambiguous and unmatched records.",
        ],
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


def load_therapeutic_records(
    thera_csv_path: Path | None,
    thera_url: str,
    http_client: HttpClient | None,
) -> tuple[list[TherapeuticSequence], str]:
    if thera_csv_path is not None:
        text = thera_csv_path.read_text(encoding="utf-8-sig")
        source = str(thera_csv_path)
    else:
        if http_client is None:
            raise ValueError("http_client is required when thera_csv_path is not provided")
        text = http_client.get_text(thera_url)
        source = thera_url
    return parse_therapeutic_csv(text), source


def parse_therapeutic_csv(text: str) -> list[TherapeuticSequence]:
    records = []
    reader = csv.DictReader(io.StringIO(text))
    for row_index, raw_row in enumerate(reader, start=1):
        row = {normalize_header(key): value for key, value in raw_row.items() if key is not None}
        therapeutic = clean_text(row.get("Therapeutic", ""))
        if not therapeutic:
            continue
        target_raw = clean_text(row.get("Target", ""))
        target_symbol, target_alias = split_target(target_raw)
        base = {
            "therapeutic": therapeutic,
            "target_raw": target_raw,
            "target_symbol": target_symbol,
            "target_alias": target_alias,
            "therapeutic_format": clean_text(row.get("Format", "")),
            "clinical_trial": clean_text(next_value(row, ["Highest_Clin_Trial (Feb '25)", "Highest_Clin_Trial"])),
            "status": clean_text(row.get("Est. Status", "")),
            "year_proposed": clean_text(row.get("Year Proposed", "")),
            "alternative_names": clean_text(row.get("Alternative Therapeutic Names", "")),
        }
        primary = make_therapeutic_sequence(
            sequence_id=f"{row_index}:primary",
            heavy=clean_sequence(row.get("HeavySequence", "")),
            light=clean_sequence(row.get("LightSequence", "")),
            sequence_variant="primary",
            **base,
        )
        if primary.heavy or primary.light:
            records.append(primary)
        alternate = make_therapeutic_sequence(
            sequence_id=f"{row_index}:alternate",
            heavy=clean_sequence(row.get("HeavySequence(ifbispec)", "")),
            light=clean_sequence(row.get("LightSequence(ifbispec)", "")),
            sequence_variant="alternate",
            **base,
        )
        if alternate.heavy or alternate.light:
            records.append(alternate)
    return records


def make_therapeutic_sequence(**kwargs: str) -> TherapeuticSequence:
    return TherapeuticSequence(**kwargs)


def select_unique_best(matches: list[TherapeuticMatch]) -> TherapeuticMatch | None:
    if not matches or is_ambiguous(matches):
        return None
    return matches[0]


def is_ambiguous(matches: list[TherapeuticMatch]) -> bool:
    if len(matches) < 2:
        return False
    best_score = matches[0].combined_identity
    tied = [
        match
        for match in matches
        if abs(match.combined_identity - best_score) < 1e-12
        and match.matched_chains == matches[0].matched_chains
    ]
    unique_targets = {(match.therapeutic.therapeutic, match.therapeutic.target_raw) for match in tied}
    return len(unique_targets) > 1


def match_row(oas_fields: dict[str, str], match: TherapeuticMatch) -> dict[str, str]:
    record = match.therapeutic
    return {
        "oas_join_key": oas_fields.get("oas_join_key", ""),
        "oas_antibody_id": oas_fields.get("oas_antibody_id", ""),
        "oas_sequence_hash": oas_fields.get("oas_sequence_hash", ""),
        "antibody_name": record.therapeutic,
        "target_symbol": record.target_symbol,
        "target_alias": record.target_alias,
        "target_raw": record.target_raw,
        "match_kind": match.match_kind,
        "matched_chains": str(match.matched_chains),
        "combined_identity": format_float(match.combined_identity),
        "heavy_identity": format_float(match.heavy_identity),
        "light_identity": format_float(match.light_identity),
        "heavy_coverage": format_float(match.heavy_coverage),
        "light_coverage": format_float(match.light_coverage),
        "thera_format": record.therapeutic_format,
        "thera_clinical_trial": record.clinical_trial,
        "thera_status": record.status,
        "thera_year_proposed": record.year_proposed,
        "thera_alternative_names": record.alternative_names,
        "thera_sequence_variant": record.sequence_variant,
    }


def mapping_row(join_key: str, join_value: str, match: TherapeuticMatch) -> dict[str, str]:
    record = match.therapeutic
    return {
        join_key: join_value,
        "antibody_name": record.therapeutic,
        "target_symbol": record.target_symbol,
        "target_alias": record.target_alias,
        "target_raw": record.target_raw,
        "match_confidence": format_float(match.combined_identity),
        "match_kind": match.match_kind,
        "matched_chains": str(match.matched_chains),
        "heavy_identity": format_float(match.heavy_identity),
        "light_identity": format_float(match.light_identity),
        "heavy_coverage": format_float(match.heavy_coverage),
        "light_coverage": format_float(match.light_coverage),
        "thera_format": record.therapeutic_format,
        "thera_clinical_trial": record.clinical_trial,
        "thera_status": record.status,
        "thera_year_proposed": record.year_proposed,
        "thera_alternative_names": record.alternative_names,
        "thera_sequence_variant": record.sequence_variant,
    }


def unmatched_row(
    oas_fields: dict[str, str],
    reason: str,
    matches: list[TherapeuticMatch],
) -> dict[str, str]:
    best = matches[0] if matches else None
    return {
        "oas_join_key": oas_fields.get("oas_join_key", ""),
        "oas_antibody_id": oas_fields.get("oas_antibody_id", ""),
        "oas_sequence_hash": oas_fields.get("oas_sequence_hash", ""),
        "reason": reason,
        "best_candidate": best.therapeutic.therapeutic if best else "",
        "best_combined_identity": format_float(best.combined_identity) if best else "",
        "best_heavy_identity": format_float(best.heavy_identity) if best else "",
        "best_light_identity": format_float(best.light_identity) if best else "",
        "best_heavy_coverage": format_float(best.heavy_coverage) if best else "",
        "best_light_coverage": format_float(best.light_coverage) if best else "",
    }


def chain_score(query: str, reference: str) -> ChainScore:
    if not query or not reference:
        return ChainScore(identity=0.0, coverage=0.0)
    if query == reference:
        return ChainScore(identity=1.0, coverage=1.0)
    shorter, longer = (query, reference) if len(query) <= len(reference) else (reference, query)
    coverage = len(shorter) / len(longer) if longer else 0.0
    if not shorter:
        return ChainScore(identity=0.0, coverage=0.0)
    if len(shorter) == len(longer):
        matches = sum(1 for left, right in zip(shorter, longer) if left == right)
        return ChainScore(identity=matches / len(shorter), coverage=coverage)
    best_matches = 0
    window_count = len(longer) - len(shorter) + 1
    for offset in range(window_count):
        window = longer[offset : offset + len(shorter)]
        matches = sum(1 for left, right in zip(shorter, window) if left == right)
        if matches > best_matches:
            best_matches = matches
    return ChainScore(identity=best_matches / len(shorter), coverage=coverage)


def weighted_identity(items: Iterable[tuple[str, str, ChainScore]]) -> float:
    total_weight = 0
    total = 0.0
    for query, reference, score in items:
        if not query or not reference:
            continue
        weight = min(len(query), len(reference))
        total_weight += weight
        total += score.identity * weight
    return total / total_weight if total_weight else 0.0


def match_kind(heavy: ChainScore, light: ChainScore, matched_chains: int) -> str:
    exact_heavy = heavy.identity == 1.0 and heavy.coverage == 1.0
    exact_light = light.identity == 1.0 and light.coverage == 1.0
    region_heavy = heavy.identity == 1.0 and heavy.coverage > 0.0
    region_light = light.identity == 1.0 and light.coverage > 0.0
    if matched_chains >= 2 and exact_heavy and exact_light:
        return "exact_pair"
    if matched_chains >= 2 and region_heavy and region_light:
        return "exact_region_pair"
    if matched_chains >= 2:
        return "near_pair"
    if exact_heavy or exact_light:
        return "exact_single_chain"
    return "near_single_chain"


def split_target(raw: str) -> tuple[str, str]:
    cleaned = clean_text(raw)
    if not cleaned:
        return "", ""
    first = re.split(r";|\band\b|,", cleaned, maxsplit=1, flags=re.IGNORECASE)[0].strip()
    first = re.sub(r"\([^)]*\)", "", first).strip()
    symbol = first.split("/")[0].split("&")[0].strip()
    if " " in symbol:
        symbol = symbol.split()[0].strip()
    return symbol, cleaned


def iter_kmers(sequence: str, kmer_size: int) -> set[str]:
    sequence = clean_sequence(sequence)
    if not sequence:
        return set()
    if len(sequence) <= kmer_size:
        return {sequence}
    return {sequence[index : index + kmer_size] for index in range(len(sequence) - kmer_size + 1)}


def clean_sequence(value: Any) -> str:
    text = clean_text(value)
    if text.lower() in NA_VALUES:
        return ""
    return re.sub(r"[^A-Za-z]", "", text).upper()


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def normalize_header(value: str) -> str:
    return value.strip().lstrip("\ufeff")


def next_value(row: dict[str, str], keys: list[str]) -> str:
    for key in keys:
        value = row.get(key)
        if value:
            return value
    return ""


def format_float(value: float) -> str:
    return f"{value:.6f}"
