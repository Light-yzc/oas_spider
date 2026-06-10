from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .http_cache import HttpClient
from .targets import TargetCandidate
from .text import collapse_text


UNIPROT_SEARCH_URL = "https://rest.uniprot.org/uniprotkb/search"
COMMENT_TYPES = {
    "FUNCTION",
    "PHARMACEUTICAL",
    "SUBUNIT",
    "SUBCELLULAR LOCATION",
}
FEATURE_TYPES = {
    "Topological domain",
    "Transmembrane",
    "Region",
    "Disulfide bond",
    "Domain",
    "Binding site",
}
STRUCTURE_DATABASES = {"PDB", "AlphaFoldDB"}


@dataclass
class UniProtLookupResult:
    status: str
    query: str
    entry: dict[str, Any] | None = None
    parsed: dict[str, Any] | None = None
    candidates: list[dict[str, Any]] | None = None
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "ok" and self.entry is not None and self.parsed is not None

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "query": self.query,
            "message": self.message,
            "parsed": self.parsed,
            "candidates": self.candidates or [],
        }


class UniProtClient:
    def __init__(self, http_client: HttpClient) -> None:
        self.http = http_client

    def lookup_target(self, target: TargetCandidate) -> UniProtLookupResult:
        seen_queries: set[str] = set()
        queries = [
            f"(gene:{target.symbol}) AND (organism_id:9606) AND (reviewed:true)",
        ]
        if target.alias and target.alias.upper() != target.symbol.upper():
            queries.append(f"(gene:{target.alias}) AND (organism_id:9606) AND (reviewed:true)")
        queries.append(f"(protein_name:{target.symbol}) AND (organism_id:9606) AND (reviewed:true)")
        if target.alias and target.alias.upper() != target.symbol.upper():
            queries.append(
                f"(protein_name:{target.alias}) AND (organism_id:9606) AND (reviewed:true)"
            )

        ambiguous: UniProtLookupResult | None = None
        for query in queries:
            if query in seen_queries:
                continue
            seen_queries.add(query)
            payload = self._search(query, size=5)
            results = payload.get("results", [])
            if not results:
                continue

            selected = select_unique_entry(results, target)
            if selected is None:
                ambiguous = UniProtLookupResult(
                    status="ambiguous",
                    query=query,
                    candidates=[summarize_candidate(entry) for entry in results],
                    message="UniProt query returned multiple plausible human reviewed entries",
                )
                continue

            parsed = parse_uniprot_entry(selected, query=query)
            return UniProtLookupResult(status="ok", query=query, entry=selected, parsed=parsed)

        if ambiguous:
            return ambiguous
        return UniProtLookupResult(
            status="not_found",
            query="; ".join(seen_queries),
            candidates=[],
            message="No human reviewed UniProt entry matched target symbol or alias",
        )

    def _search(self, query: str, size: int) -> dict[str, Any]:
        return self.http.get_json(
            UNIPROT_SEARCH_URL,
            {
                "query": query,
                "format": "json",
                "size": size,
            },
        )


def select_unique_entry(results: list[dict[str, Any]], target: TargetCandidate) -> dict[str, Any] | None:
    if len(results) == 1:
        return results[0]

    exact_matches = []
    for entry in results:
        symbols = gene_symbols(entry)
        if target.symbol.upper() in symbols or target.alias.upper() in symbols:
            exact_matches.append(entry)
    if len(exact_matches) == 1:
        return exact_matches[0]
    return None


def parse_uniprot_entry(entry: dict[str, Any], query: str = "") -> dict[str, Any]:
    comments = {comment_type: comment_texts(entry, comment_type) for comment_type in COMMENT_TYPES}
    features = [parse_feature(feature) for feature in entry.get("features", [])]
    selected_features = [feature for feature in features if feature["type"] in FEATURE_TYPES]
    structure_refs = parse_structure_refs(entry)
    primary_gene = primary_gene_symbol(entry)

    parsed = {
        "source_query": query,
        "accession": entry.get("primaryAccession", ""),
        "uniprot_id": entry.get("uniProtkbId", ""),
        "protein_name": recommended_protein_name(entry),
        "gene": primary_gene,
        "organism": entry.get("organism", {}).get("scientificName", ""),
        "reviewed": "reviewed" in str(entry.get("entryType", "")).lower(),
        "comments": comments,
        "function": " ".join(comments["FUNCTION"]),
        "pharmaceutical": " ".join(comments["PHARMACEUTICAL"]),
        "subunit": " ".join(comments["SUBUNIT"]),
        "subcellular_location": " ".join(comments["SUBCELLULAR LOCATION"]),
        "features": selected_features,
        "structure_references": structure_refs,
        "pdb_ids": [ref["id"] for ref in structure_refs if ref["database"] == "PDB"],
        "alphafold_ids": [ref["id"] for ref in structure_refs if ref["database"] == "AlphaFoldDB"],
    }
    parsed["structure_summary"] = build_structure_summary(parsed)
    return parsed


def summarize_candidate(entry: dict[str, Any]) -> dict[str, str]:
    return {
        "accession": entry.get("primaryAccession", ""),
        "uniprot_id": entry.get("uniProtkbId", ""),
        "protein_name": recommended_protein_name(entry),
        "gene": primary_gene_symbol(entry),
    }


def gene_symbols(entry: dict[str, Any]) -> set[str]:
    symbols: set[str] = set()
    for gene in entry.get("genes", []):
        name = gene.get("geneName", {}).get("value")
        if name:
            symbols.add(str(name).upper())
        for synonym in gene.get("synonyms", []):
            value = synonym.get("value")
            if value:
                symbols.add(str(value).upper())
    return symbols


def primary_gene_symbol(entry: dict[str, Any]) -> str:
    genes = entry.get("genes", [])
    if not genes:
        return ""
    return genes[0].get("geneName", {}).get("value", "")


def recommended_protein_name(entry: dict[str, Any]) -> str:
    description = entry.get("proteinDescription", {})
    recommended = description.get("recommendedName", {})
    full_name = recommended.get("fullName", {})
    if full_name.get("value"):
        return full_name["value"]
    alternatives = description.get("alternativeNames", [])
    if alternatives:
        return alternatives[0].get("fullName", {}).get("value", "")
    return ""


def comment_texts(entry: dict[str, Any], comment_type: str) -> list[str]:
    values: list[str] = []
    for comment in entry.get("comments", []):
        if comment.get("commentType") != comment_type:
            continue
        for text in comment.get("texts", []):
            value = text.get("value")
            if value:
                values.append(value)
        note = comment.get("note", {})
        for text in note.get("texts", []):
            value = text.get("value")
            if value:
                values.append(value)
        for location in comment.get("subcellularLocations", []):
            location_value = location.get("location", {}).get("value")
            topology_value = location.get("topology", {}).get("value")
            parts = [part for part in [location_value, topology_value] if part]
            if parts:
                values.append(" - ".join(parts))
    return values


def parse_feature(feature: dict[str, Any]) -> dict[str, Any]:
    location = feature.get("location", {})
    start = location.get("start", {}).get("value")
    end = location.get("end", {}).get("value")
    if start and end and start != end:
        location_text = f"{start}-{end}"
    elif start:
        location_text = str(start)
    else:
        location_text = ""
    return {
        "type": feature.get("type", ""),
        "location": location_text,
        "description": feature.get("description", ""),
    }


def parse_structure_refs(entry: dict[str, Any]) -> list[dict[str, Any]]:
    references = []
    for reference in entry.get("uniProtKBCrossReferences", []):
        database = reference.get("database", "")
        if database not in STRUCTURE_DATABASES:
            continue
        references.append(
            {
                "database": database,
                "id": reference.get("id", ""),
                "properties": {
                    prop.get("key", ""): prop.get("value", "")
                    for prop in reference.get("properties", [])
                    if prop.get("key")
                },
            }
        )
    return references


def build_structure_summary(parsed: dict[str, Any]) -> str:
    parts: list[str] = []
    pdb_refs = [ref for ref in parsed["structure_references"] if ref["database"] == "PDB"]
    if pdb_refs:
        pdb_chunks = []
        for ref in pdb_refs[:5]:
            method = ref["properties"].get("Method", "")
            resolution = ref["properties"].get("Resolution", "")
            details = ", ".join(item for item in [method, resolution] if item)
            pdb_chunks.append(f"{ref['id']} ({details})" if details else ref["id"])
        suffix = f"; +{len(pdb_refs) - 5} more" if len(pdb_refs) > 5 else ""
        parts.append("PDB: " + ", ".join(pdb_chunks) + suffix)

    alphafold_refs = [ref for ref in parsed["structure_references"] if ref["database"] == "AlphaFoldDB"]
    if alphafold_refs:
        parts.append("AlphaFoldDB: " + ", ".join(ref["id"] for ref in alphafold_refs[:3]))

    feature_chunks = []
    for feature in parsed["features"][:8]:
        label = " ".join(
            part for part in [feature["type"], feature["location"], feature["description"]] if part
        )
        feature_chunks.append(re.sub(r"\s+", " ", label).strip())
    if feature_chunks:
        parts.append("Features: " + "; ".join(feature_chunks))

    return collapse_text(" | ".join(parts))
