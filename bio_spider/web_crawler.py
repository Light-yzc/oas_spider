from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urldefrag, urlparse

from .html_tools import extract_html
from .http_cache import HttpClient
from .relevance import RelevanceDecision, RelevanceFilter
from .scope import SeedUrlSource


@dataclass
class WebDocument:
    url: str
    title: str
    text: str
    source: str
    depth: int
    entity: str = ""
    links: list[str] = field(default_factory=list)
    error: str = ""
    relevance: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "text": self.text,
            "source": self.source,
            "depth": self.depth,
            "entity": self.entity,
            "links": self.links,
            "error": self.error,
            "relevance": self.relevance,
        }

    @property
    def relevant(self) -> bool:
        if not self.relevance:
            return True
        return bool(self.relevance.get("relevant", True))


class UrlCrawler:
    def __init__(self, http_client: HttpClient, relevance_filter: RelevanceFilter | None = None) -> None:
        self.http = http_client
        self.relevance_filter = relevance_filter

    def crawl_many(self, sources: list[SeedUrlSource]) -> list[WebDocument]:
        documents: list[WebDocument] = []
        for source in sources:
            documents.extend(self.crawl(source))
        return documents

    def crawl(self, source: SeedUrlSource) -> list[WebDocument]:
        queue: deque[tuple[str, int]] = deque([(normalize_url(source.url), 0)])
        visited: set[str] = set()
        documents: list[WebDocument] = []
        allowed_domains = source.allowed_domains or [urlparse(source.url).netloc]
        include_patterns = [re.compile(pattern) for pattern in source.include_patterns]
        exclude_patterns = [re.compile(pattern) for pattern in source.exclude_patterns]

        while queue and len(documents) < source.max_pages:
            url, depth = queue.popleft()
            if url in visited:
                continue
            visited.add(url)
            if not is_allowed_url(url, allowed_domains, include_patterns, exclude_patterns):
                continue

            try:
                html = self.http.get_text(url)
                title, text, links = extract_html(url, html)
                relevance = self._evaluate_relevance(title=title, text=text, url=url, depth=depth)
                document = WebDocument(
                    url=url,
                    title=title,
                    text=text,
                    source=f"seed_url:{source.url}",
                    depth=depth,
                    entity=source.entity,
                    links=[normalize_url(link) for link in links],
                    relevance=relevance.to_json(),
                )
            except Exception as exc:  # keep batch crawl moving
                document = WebDocument(
                    url=url,
                    title="",
                    text="",
                    source=f"seed_url:{source.url}",
                    depth=depth,
                    entity=source.entity,
                    error=str(exc),
                    relevance=RelevanceDecision(
                        relevant=False,
                        score=0.0,
                        method="error",
                        reason="fetch or parse failed",
                    ).to_json(),
                )
            documents.append(document)

            if depth >= source.max_depth or not document.relevant:
                continue
            for link in document.links:
                normalized = normalize_url(link)
                if normalized not in visited and is_allowed_url(
                    normalized, allowed_domains, include_patterns, exclude_patterns
                ):
                    queue.append((normalized, depth + 1))

        return documents

    def _evaluate_relevance(self, title: str, text: str, url: str, depth: int) -> RelevanceDecision:
        if self.relevance_filter is None:
            return RelevanceDecision(True, 0.0, "disabled", "no relevance filter configured")
        return self.relevance_filter.evaluate(title=title, text=text, url=url, depth=depth)


def normalize_url(url: str) -> str:
    clean, _fragment = urldefrag(url)
    return clean.rstrip("/")


def is_allowed_url(
    url: str,
    allowed_domains: list[str],
    include_patterns: list[re.Pattern[str]],
    exclude_patterns: list[re.Pattern[str]],
) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    if allowed_domains and not any(domain_matches(parsed.netloc, domain) for domain in allowed_domains):
        return False
    pattern_target = parsed.path
    if parsed.query:
        pattern_target = f"{pattern_target}?{parsed.query}"
    if include_patterns and not any(pattern.search(pattern_target) for pattern in include_patterns):
        return False
    if exclude_patterns and any(pattern.search(pattern_target) for pattern in exclude_patterns):
        return False
    return True


def domain_matches(host: str, allowed: str) -> bool:
    host = host.lower()
    allowed = allowed.lower()
    return host == allowed or host.endswith("." + allowed)
