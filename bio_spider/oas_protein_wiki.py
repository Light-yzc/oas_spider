from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .http_cache import HttpClient
from .oas_tools import iter_records, normalize_oas_record
from .text import collapse_text
from .wiki import WIKI_API_BY_LANGUAGE, wiki_page_url


OAS_GENE_CALL_FIELDS = [
    "v_call_heavy",
    "d_call_heavy",
    "j_call_heavy",
    "v_call_light",
    "d_call_light",
    "j_call_light",
]


@dataclass
class ProteinCandidate:
    query: str
    raw_values: set[str] = field(default_factory=set)
    source_fields: set[str] = field(default_factory=set)
    example_oas_ids: list[str] = field(default_factory=list)
    count: int = 0


@dataclass
class WikiPageLookup:
    query: str
    status: str
    language: str = ""
    title: str = ""
    url: str = ""
    extract: str = ""
    match_type: str = ""
    pages_tried: list[dict[str, Any]] = field(default_factory=list)
    message: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "status": self.status,
            "language": self.language,
            "title": self.title,
            "url": self.url,
            "extract": self.extract,
            "match_type": self.match_type,
            "pages_tried": self.pages_tried,
            "message": self.message,
        }


class WikiPageLookupClient:
    def __init__(self, http_client: HttpClient) -> None:
        self.http = http_client

    def lookup(self, query: str, languages: list[str]) -> WikiPageLookup:
        pages_tried = []
        for language in languages:
            api_url = WIKI_API_BY_LANGUAGE.get(language)
            if not api_url:
                pages_tried.append({"language": language, "status": "unsupported_language"})
                continue
            search_payload = self._search(api_url, query)
            search_results = search_payload.get("query", {}).get("search", [])
            pages_tried.append(
                {
                    "language": language,
                    "query": query,
                    "search_titles": [item.get("title", "") for item in search_results[:5]],
                }
            )
            selected_title = select_wiki_search_title(query, search_results)
            if not selected_title:
                continue
            page_payload = self._page_extract(api_url, selected_title)
            page = first_query_page(page_payload)
            if not page or page.get("missing") is not None:
                continue
            extract = collapse_text(page.get("extract", ""))
            if not extract:
                pages_tried[-1]["selected_title"] = selected_title
                pages_tried[-1]["status"] = "missing_extract"
                continue
            title = page.get("title", selected_title)
            return WikiPageLookup(
                query=query,
                status="ok",
                language=language,
                title=title,
                url=page.get("fullurl", "") or wiki_page_url(language, title),
                extract=extract,
                match_type=classify_wiki_match(query, title),
                pages_tried=pages_tried,
            )

        return WikiPageLookup(
            query=query,
            status="not_found",
            pages_tried=pages_tried,
            message="No Wikipedia page with a non-empty lead extract was found for this OAS protein/gene query.",
        )

    def _search(self, api_url: str, query: str) -> dict[str, Any]:
        return self.http.get_json(
            api_url,
            {
                "action": "query",
                "list": "search",
                "srsearch": wiki_search_query(query),
                "srlimit": 5,
                "format": "json",
                "origin": "*",
            },
        )

    def _page_extract(self, api_url: str, title: str) -> dict[str, Any]:
        return self.http.get_json(
            api_url,
            {
                "action": "query",
                "prop": "extracts|info",
                "exintro": "1",
                "explaintext": "1",
                "inprop": "url",
                "redirects": "1",
                "titles": title,
                "format": "json",
                "origin": "*",
            },
        )


def run_oas_protein_wiki(
    input_path: Path,
    output_dir: Path,
    wiki_client: WikiPageLookupClient,
    languages: list[str],
    max_records: int | None = None,
    max_candidates: int | None = None,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    candidates = collect_oas_protein_candidates(input_path, max_records=max_records)
    ordered_candidates = sorted(candidates.values(), key=lambda item: (-item.count, item.query))
    if max_candidates is not None:
        ordered_candidates = ordered_candidates[:max_candidates]

    candidates_csv = output_dir / "oas_protein_candidates.csv"
    wiki_csv = output_dir / "oas_protein_wiki.csv"
    wiki_jsonl = output_dir / "oas_protein_wiki.jsonl"
    missing_csv = output_dir / "oas_protein_wiki_missing.csv"
    manifest_path = output_dir / "oas_protein_wiki_manifest.json"

    ok = 0
    missing = 0
    with candidates_csv.open("w", encoding="utf-8", newline="") as candidate_handle, wiki_csv.open(
        "w", encoding="utf-8", newline=""
    ) as wiki_handle, wiki_jsonl.open("w", encoding="utf-8") as jsonl_handle, missing_csv.open(
        "w", encoding="utf-8", newline=""
    ) as missing_handle:
        candidate_writer = csv.DictWriter(
            candidate_handle,
            fieldnames=["query", "count", "source_fields", "raw_values", "example_oas_ids"],
        )
        wiki_writer = csv.DictWriter(
            wiki_handle,
            fieldnames=[
                "query",
                "count",
                "source_fields",
                "raw_values",
                "example_oas_ids",
                "wiki_language",
                "wiki_match_type",
                "wiki_title",
                "wiki_url",
                "wiki_extract",
                "status",
            ],
        )
        missing_writer = csv.DictWriter(
            missing_handle,
            fieldnames=["query", "count", "source_fields", "raw_values", "example_oas_ids", "reason"],
        )
        candidate_writer.writeheader()
        wiki_writer.writeheader()
        missing_writer.writeheader()

        for candidate in ordered_candidates:
            candidate_row = candidate_to_row(candidate)
            candidate_writer.writerow(candidate_row)
            lookup = wiki_client.lookup(candidate.query, languages=languages)
            jsonl_handle.write(
                json.dumps(
                    {
                        "candidate": candidate_row,
                        "wiki": lookup.to_json(),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                + "\n"
            )
            if lookup.status == "ok":
                ok += 1
                wiki_writer.writerow(
                    {
                        **candidate_row,
                        "wiki_language": lookup.language,
                        "wiki_match_type": lookup.match_type,
                        "wiki_title": lookup.title,
                        "wiki_url": lookup.url,
                        "wiki_extract": lookup.extract,
                        "status": lookup.status,
                    }
                )
            else:
                missing += 1
                missing_writer.writerow(
                    {
                        "query": candidate.query,
                        "count": candidate.count,
                        "source_fields": candidate_row["source_fields"],
                        "raw_values": candidate_row["raw_values"],
                        "example_oas_ids": candidate_row["example_oas_ids"],
                        "reason": lookup.message or lookup.status,
                    }
                )

    manifest = {
        "input": str(input_path),
        "scanned_records": count_scanned_records(input_path, max_records=max_records),
        "candidate_count": len(candidates),
        "queried_candidates": len(ordered_candidates),
        "wiki_ok": ok,
        "wiki_missing": missing,
        "languages": languages,
        "source_fields": OAS_GENE_CALL_FIELDS,
        "outputs": {
            "candidates": candidates_csv.name,
            "wiki_results": wiki_csv.name,
            "wiki_jsonl": wiki_jsonl.name,
            "missing": missing_csv.name,
        },
        "notes": [
            "This command extracts OAS V/D/J gene calls, not therapeutic antibody targets.",
            "Allele suffixes such as *02 are removed before Wikipedia lookup.",
            "Amino-acid antibody sequences are not used as Wikipedia page titles.",
        ],
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


def collect_oas_protein_candidates(
    input_path: Path,
    max_records: int | None = None,
    max_examples: int = 5,
) -> dict[str, ProteinCandidate]:
    candidates: dict[str, ProteinCandidate] = {}
    scanned = 0
    for row in iter_records(input_path):
        scanned += 1
        normalized = normalize_oas_record(row)
        oas_id = normalized.get("antibody_id") or normalized.get("antibody_sequence_hash", "")
        for field_name in OAS_GENE_CALL_FIELDS:
            raw_value = normalized.get(field_name, "")
            for query in normalize_oas_gene_calls(raw_value):
                candidate = candidates.setdefault(query, ProteinCandidate(query=query))
                candidate.count += 1
                candidate.raw_values.add(raw_value)
                candidate.source_fields.add(field_name)
                if oas_id and len(candidate.example_oas_ids) < max_examples:
                    candidate.example_oas_ids.append(oas_id)
        if max_records is not None and scanned >= max_records:
            break
    return candidates


def count_scanned_records(input_path: Path, max_records: int | None) -> int:
    count = 0
    for _ in iter_records(input_path):
        count += 1
        if max_records is not None and count >= max_records:
            break
    return count


def normalize_oas_gene_calls(value: str) -> list[str]:
    calls = []
    for token in re.split(r"[,;/\s]+", value or ""):
        token = token.strip()
        if not token or token.lower() in {"none", "na", "nan", "unknown"}:
            continue
        token = token.split("*")[0].strip()
        token = re.sub(r"[^A-Za-z0-9-]", "", token)
        if token:
            calls.append(token)
    return dedupe_preserve_order(calls)


def candidate_to_row(candidate: ProteinCandidate) -> dict[str, str]:
    return {
        "query": candidate.query,
        "count": str(candidate.count),
        "source_fields": ";".join(sorted(candidate.source_fields)),
        "raw_values": ";".join(sorted(candidate.raw_values)),
        "example_oas_ids": ";".join(candidate.example_oas_ids),
    }


def select_wiki_search_title(query: str, search_results: list[dict[str, Any]]) -> str:
    if not search_results:
        return ""
    normalized_query = normalize_title(query)
    for result in search_results:
        title = str(result.get("title", ""))
        if normalize_title(title) == normalized_query:
            return title
    for result in search_results:
        title = str(result.get("title", ""))
        normalized_title = normalize_title(title)
        if normalized_query in normalized_title or normalized_title in normalized_query:
            return title
    expected_locus = expected_immunoglobulin_locus_title(query)
    if expected_locus:
        for result in search_results:
            title = str(result.get("title", ""))
            if title.upper() == expected_locus:
                return title
    return ""


def classify_wiki_match(query: str, title: str) -> str:
    expected_locus = expected_immunoglobulin_locus_title(query)
    if expected_locus and title.upper() == expected_locus:
        return "locus"
    normalized_query = normalize_title(query)
    normalized_title = normalize_title(title)
    if normalized_query == normalized_title:
        return "exact"
    if normalized_query in normalized_title or normalized_title in normalized_query:
        return "related"
    return "unknown"


def wiki_search_query(query: str) -> str:
    if expected_immunoglobulin_locus_title(query):
        return f'"{query}" immunoglobulin'
    return query


def expected_immunoglobulin_locus_title(query: str) -> str:
    upper = query.upper()
    if upper.startswith("IGH"):
        return "IGH@"
    if upper.startswith("IGK"):
        return "IGK@"
    if upper.startswith("IGL"):
        return "IGL@"
    return ""


def first_query_page(payload: dict[str, Any]) -> dict[str, Any] | None:
    pages = payload.get("query", {}).get("pages", {})
    if not isinstance(pages, dict):
        return None
    for page in pages.values():
        if isinstance(page, dict):
            return page
    return None


def normalize_title(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def dedupe_preserve_order(values: list[str]) -> list[str]:
    seen = set()
    result = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result
