from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .http_cache import HttpClient
from .pipeline import dedupe_preserve_order, read_drug_names
from .scope import ScopeConfig, WikiCategorySource, WikiSearchSource
from .wiki import WIKI_API_BY_LANGUAGE


@dataclass(frozen=True)
class EntitySeed:
    name: str
    source: str
    language: str = ""
    url: str = ""
    metadata: dict[str, Any] | None = None

    def to_row(self) -> dict[str, str]:
        return {
            "name": self.name,
            "source": self.source,
            "language": self.language,
            "url": self.url,
            "metadata": "",
        }

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source": self.source,
            "language": self.language,
            "url": self.url,
            "metadata": self.metadata or {},
        }


class WikiDiscoveryClient:
    def __init__(self, http_client: HttpClient) -> None:
        self.http = http_client

    def search(self, source: WikiSearchSource) -> list[EntitySeed]:
        api_url = WIKI_API_BY_LANGUAGE.get(source.language)
        if not api_url:
            return []
        payload = self.http.get_json(
            api_url,
            {
                "action": "query",
                "list": "search",
                "srsearch": source.query,
                "srlimit": source.max_results,
                "format": "json",
                "origin": "*",
            },
        )
        seeds = []
        for item in payload.get("query", {}).get("search", []):
            title = item.get("title", "")
            if title:
                seeds.append(
                    EntitySeed(
                        name=title,
                        source=f"wiki_search:{source.query}",
                        language=source.language,
                        metadata={"pageid": item.get("pageid"), "snippet": item.get("snippet", "")},
                    )
                )
        return seeds

    def category_members(self, source: WikiCategorySource) -> list[EntitySeed]:
        api_url = WIKI_API_BY_LANGUAGE.get(source.language)
        if not api_url:
            return []

        seeds = []
        params: dict[str, Any] = {
            "action": "query",
            "list": "categorymembers",
            "cmtitle": source.title,
            "cmnamespace": "0",
            "cmlimit": min(source.max_pages, 500),
            "format": "json",
            "origin": "*",
        }
        while len(seeds) < source.max_pages:
            payload = self.http.get_json(api_url, params)
            for item in payload.get("query", {}).get("categorymembers", []):
                title = item.get("title", "")
                if title:
                    seeds.append(
                        EntitySeed(
                            name=title,
                            source=f"wiki_category:{source.title}",
                            language=source.language,
                            metadata={"pageid": item.get("pageid")},
                        )
                    )
                if len(seeds) >= source.max_pages:
                    break
            continuation = payload.get("continue", {})
            if not continuation or "cmcontinue" not in continuation:
                break
            params["cmcontinue"] = continuation["cmcontinue"]
        return seeds


def discover_entities(scope: ScopeConfig, wiki_discovery: WikiDiscoveryClient) -> list[EntitySeed]:
    seeds: list[EntitySeed] = []
    for name in scope.manual_entities:
        seeds.append(EntitySeed(name=name, source="scope_manual"))
    for path in scope.entity_files:
        for name in read_entity_file(path):
            seeds.append(EntitySeed(name=name, source=f"entity_file:{path.name}"))
    for source in scope.wiki_searches:
        seeds.extend(wiki_discovery.search(source))
    for source in scope.wiki_categories:
        seeds.extend(wiki_discovery.category_members(source))
    return dedupe_entity_seeds(seeds)[: scope.max_entities]


def read_entity_file(path: Path) -> list[str]:
    return read_drug_names(path)


def dedupe_entity_seeds(seeds: Iterable[EntitySeed]) -> list[EntitySeed]:
    seen: set[str] = set()
    result: list[EntitySeed] = []
    for seed in seeds:
        key = " ".join(seed.name.lower().split())
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(seed)
    return result


def write_discovered_entities(path: Path, seeds: list[EntitySeed]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["name", "source", "language", "url", "metadata"])
        writer.writeheader()
        for seed in seeds:
            row = seed.to_row()
            row["metadata"] = json.dumps(seed.metadata or {}, ensure_ascii=False, sort_keys=True)
            writer.writerow(row)
