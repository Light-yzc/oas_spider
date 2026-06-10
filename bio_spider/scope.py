from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class WikiCategorySource:
    language: str
    title: str
    max_pages: int = 50


@dataclass(frozen=True)
class WikiSearchSource:
    language: str
    query: str
    max_results: int = 20


@dataclass(frozen=True)
class SeedUrlSource:
    url: str
    entity: str = ""
    allowed_domains: list[str] = field(default_factory=list)
    include_patterns: list[str] = field(default_factory=list)
    exclude_patterns: list[str] = field(default_factory=list)
    max_depth: int = 1
    max_pages: int = 20


@dataclass(frozen=True)
class SimilarityConfig:
    threshold: float = 0.82
    max_pairs: int = 5000
    min_tokens: int = 20


@dataclass(frozen=True)
class RelevanceFilterConfig:
    enabled: bool = False
    query: str = ""
    required_any: list[str] = field(default_factory=list)
    boost_any: list[str] = field(default_factory=list)
    exclude_any: list[str] = field(default_factory=list)
    exclude_title_exact: list[str] = field(default_factory=list)
    min_score: float = 1.0
    always_keep_depth0: bool = True
    llm_mode: str = "never"
    llm_model: str = "gpt-5.4-mini"
    llm_api_key_env: str = "OPENAI_API_KEY"
    llm_threshold: float = 0.65
    llm_borderline_margin: float = 1.0
    llm_max_chars: int = 2500
    max_llm_calls: int = 20


@dataclass(frozen=True)
class ScopeConfig:
    name: str
    languages: list[str]
    manual_entities: list[str]
    entity_files: list[Path]
    wiki_categories: list[WikiCategorySource]
    wiki_searches: list[WikiSearchSource]
    seed_urls: list[SeedUrlSource]
    similarity: SimilarityConfig
    relevance_filter: RelevanceFilterConfig
    max_entities: int = 200


def load_scope(path: Path) -> ScopeConfig:
    with path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    if not isinstance(raw, dict):
        raise ValueError("scope file must be a JSON object")
    return parse_scope(raw, base_dir=path.parent)


def parse_scope(raw: dict[str, Any], base_dir: Path | None = None) -> ScopeConfig:
    base_dir = base_dir or Path(".")
    languages = _string_list(raw.get("languages", ["en", "zh"]))
    manual_entities = _string_list(raw.get("manual_entities", raw.get("entities", [])))
    entity_files = [
        _resolve_path(base_dir, item)
        for item in _string_list(raw.get("entity_files", raw.get("entity_file", [])))
    ]

    wiki_config = raw.get("wiki", {})
    wiki_categories = []
    for item in _object_list(wiki_config.get("categories", [])):
        wiki_categories.append(
            WikiCategorySource(
                language=str(item.get("language", languages[0] if languages else "en")),
                title=str(item["title"]),
                max_pages=int(item.get("max_pages", 50)),
            )
        )

    wiki_searches = []
    for item in _object_list(wiki_config.get("searches", wiki_config.get("search_queries", []))):
        if isinstance(item, str):
            wiki_searches.append(
                WikiSearchSource(
                    language=languages[0] if languages else "en",
                    query=item,
                    max_results=20,
                )
            )
        else:
            wiki_searches.append(
                WikiSearchSource(
                    language=str(item.get("language", languages[0] if languages else "en")),
                    query=str(item["query"]),
                    max_results=int(item.get("max_results", 20)),
                )
            )

    seed_urls = []
    for item in _object_list(raw.get("seed_urls", raw.get("urls", []))):
        if isinstance(item, str):
            seed_urls.append(SeedUrlSource(url=item))
        else:
            seed_urls.append(
                SeedUrlSource(
                    url=str(item["url"]),
                    entity=str(item.get("entity", "")),
                    allowed_domains=_string_list(item.get("allowed_domains", [])),
                    include_patterns=_string_list(item.get("include_patterns", [])),
                    exclude_patterns=_string_list(item.get("exclude_patterns", [])),
                    max_depth=int(item.get("max_depth", 1)),
                    max_pages=int(item.get("max_pages", 20)),
                )
            )

    similarity_raw = raw.get("similarity", {})
    similarity = SimilarityConfig(
        threshold=float(similarity_raw.get("threshold", 0.82)),
        max_pairs=int(similarity_raw.get("max_pairs", 5000)),
        min_tokens=int(similarity_raw.get("min_tokens", 20)),
    )
    relevance_filter = parse_relevance_filter(raw.get("relevance_filter", {}))

    return ScopeConfig(
        name=str(raw.get("name", "bio_spider_scope")),
        languages=languages or ["en", "zh"],
        manual_entities=manual_entities,
        entity_files=entity_files,
        wiki_categories=wiki_categories,
        wiki_searches=wiki_searches,
        seed_urls=seed_urls,
        similarity=similarity,
        relevance_filter=relevance_filter,
        max_entities=int(raw.get("max_entities", 200)),
    )


def parse_relevance_filter(raw: Any) -> RelevanceFilterConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("relevance_filter must be a JSON object")
    return RelevanceFilterConfig(
        enabled=bool(raw.get("enabled", False)),
        query=str(raw.get("query", "")),
        required_any=_string_list(raw.get("required_any", [])),
        boost_any=_string_list(raw.get("boost_any", [])),
        exclude_any=_string_list(raw.get("exclude_any", [])),
        exclude_title_exact=_string_list(raw.get("exclude_title_exact", [])),
        min_score=float(raw.get("min_score", 1.0)),
        always_keep_depth0=bool(raw.get("always_keep_depth0", True)),
        llm_mode=str(raw.get("llm_mode", "never")),
        llm_model=str(raw.get("llm_model", "gpt-5.4-mini")),
        llm_api_key_env=str(raw.get("llm_api_key_env", "OPENAI_API_KEY")),
        llm_threshold=float(raw.get("llm_threshold", 0.65)),
        llm_borderline_margin=float(raw.get("llm_borderline_margin", 1.0)),
        llm_max_chars=int(raw.get("llm_max_chars", 2500)),
        max_llm_calls=int(raw.get("max_llm_calls", 20)),
    )


def _resolve_path(base_dir: Path, raw_path: str) -> Path:
    path = Path(raw_path)
    return path if path.is_absolute() else base_dir / path


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        if "," in value:
            return [part.strip() for part in value.split(",") if part.strip()]
        return [value]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()] if str(value).strip() else []


def _object_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]
