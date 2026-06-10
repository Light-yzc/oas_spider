from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .http_cache import HttpClient


NCBI_ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
NCBI_ESUMMARY_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"


@dataclass(frozen=True)
class NCBIGeneLookup:
    status: str
    query: str
    organism_id: str
    parsed: dict[str, Any] | None = None
    candidates: list[dict[str, str]] | None = None
    message: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "query": self.query,
            "organism_id": self.organism_id,
            "parsed": self.parsed,
            "candidates": self.candidates or [],
            "message": self.message,
        }


class NCBIGeneClient:
    def __init__(self, http_client: HttpClient) -> None:
        self.http = http_client

    def lookup_gene(self, symbol: str, organism_id: str, size: int = 5) -> NCBIGeneLookup:
        query = f"{symbol}[Gene Name] AND txid{organism_id}[Organism:exp]"
        search_payload = self.http.get_json(
            NCBI_ESEARCH_URL,
            {
                "db": "gene",
                "term": query,
                "retmode": "json",
                "retmax": size,
                "tool": "bio_spider",
            },
        )
        id_list = search_payload.get("esearchresult", {}).get("idlist", [])
        if not id_list:
            return NCBIGeneLookup(
                status="not_found",
                query=query,
                organism_id=organism_id,
                message="No NCBI Gene record matched this exact gene symbol and organism filter.",
            )

        summary_payload = self.http.get_json(
            NCBI_ESUMMARY_URL,
            {
                "db": "gene",
                "id": ",".join(id_list),
                "retmode": "json",
                "tool": "bio_spider",
            },
        )
        result = summary_payload.get("result", {})
        entries = [result[uid] for uid in result.get("uids", []) if isinstance(result.get(uid), dict)]
        selected = select_ncbi_gene_entry(entries, symbol)
        candidates = [summarize_ncbi_gene_entry(entry) for entry in entries]
        if selected is None:
            return NCBIGeneLookup(
                status="ambiguous",
                query=query,
                organism_id=organism_id,
                candidates=candidates,
                message="NCBI Gene returned multiple similarly plausible records for this OAS gene call.",
            )
        return NCBIGeneLookup(
            status="ok",
            query=query,
            organism_id=organism_id,
            parsed=parse_ncbi_gene_entry(selected),
            candidates=candidates,
        )


def select_ncbi_gene_entry(entries: list[dict[str, Any]], symbol: str) -> dict[str, Any] | None:
    if len(entries) == 1:
        return entries[0]
    scored = sorted(((score_ncbi_gene_entry(entry, symbol), entry) for entry in entries), key=lambda item: -item[0])
    if not scored or scored[0][0] <= 0:
        return None
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


def score_ncbi_gene_entry(entry: dict[str, Any], symbol: str) -> int:
    normalized_symbol = symbol.upper()
    score = 0
    if str(entry.get("name", "")).upper() == normalized_symbol:
        score += 5
    if str(entry.get("nomenclaturesymbol", "")).upper() == normalized_symbol:
        score += 3
    if not str(entry.get("currentid", "")).strip():
        score += 2
    if str(entry.get("nomenclaturestatus", "")).lower() == "official":
        score += 1
    if str(entry.get("summary", "")).strip():
        score += 2
    if str(entry.get("description", "")).strip():
        score += 1
    if entry.get("genomicinfo"):
        score += 1
    return score


def parse_ncbi_gene_entry(entry: dict[str, Any]) -> dict[str, Any]:
    uid = str(entry.get("uid", ""))
    organism = entry.get("organism") if isinstance(entry.get("organism"), dict) else {}
    return {
        "gene_id": uid,
        "symbol": entry.get("name", ""),
        "description": entry.get("description", ""),
        "summary": entry.get("summary", ""),
        "chromosome": entry.get("chromosome", ""),
        "map_location": entry.get("maplocation", ""),
        "other_aliases": entry.get("otheraliases", ""),
        "other_designations": entry.get("otherdesignations", ""),
        "nomenclature_symbol": entry.get("nomenclaturesymbol", ""),
        "nomenclature_name": entry.get("nomenclaturename", ""),
        "organism": organism.get("scientificname", ""),
        "taxid": str(organism.get("taxid", "")),
        "url": f"https://www.ncbi.nlm.nih.gov/gene/{uid}" if uid else "",
    }


def summarize_ncbi_gene_entry(entry: dict[str, Any]) -> dict[str, str]:
    parsed = parse_ncbi_gene_entry(entry)
    return {
        "gene_id": parsed["gene_id"],
        "symbol": parsed["symbol"],
        "description": parsed["description"],
        "chromosome": parsed["chromosome"],
        "summary": parsed["summary"],
        "url": parsed["url"],
    }
