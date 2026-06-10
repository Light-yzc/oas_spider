from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .scope import RelevanceFilterConfig
from .text import collapse_text


@dataclass(frozen=True)
class RelevanceDecision:
    relevant: bool
    score: float
    method: str
    reason: str
    matched_required: list[str] = field(default_factory=list)
    matched_boost: list[str] = field(default_factory=list)
    matched_exclude: list[str] = field(default_factory=list)
    llm: dict[str, Any] | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "relevant": self.relevant,
            "score": self.score,
            "method": self.method,
            "reason": self.reason,
            "matched_required": self.matched_required,
            "matched_boost": self.matched_boost,
            "matched_exclude": self.matched_exclude,
            "llm": self.llm,
        }


class RelevanceFilter:
    def __init__(self, config: RelevanceFilterConfig, cache_dir: Path | None = None) -> None:
        self.config = config
        self.llm = None
        if config.llm_mode != "never":
            api_key = os.environ.get(config.llm_api_key_env)
            if api_key:
                self.llm = OpenAIRelevanceClassifier(config=config, api_key=api_key, cache_dir=cache_dir)

    def evaluate(self, title: str, text: str, url: str = "", depth: int = 0) -> RelevanceDecision:
        if not self.config.enabled:
            return RelevanceDecision(True, 0.0, "disabled", "relevance filter disabled")

        keyword_decision = self._evaluate_keywords(title=title, text=text, depth=depth)
        if self._should_call_llm(keyword_decision):
            llm_decision = self.llm.classify(
                title=title,
                text=text,
                url=url,
                keyword_decision=keyword_decision,
            )
            if llm_decision is not None:
                return llm_decision
        return keyword_decision

    def _evaluate_keywords(self, title: str, text: str, depth: int) -> RelevanceDecision:
        normalized_title = normalize_for_matching(title)
        normalized_text = normalize_for_matching(f"{title}\n{text}")
        title_exact = normalize_title_exact(title)

        exclude_title_hits = [
            term
            for term in self.config.exclude_title_exact
            if normalize_title_exact(term) == title_exact
        ]
        exclude_hits = match_terms(normalized_text, self.config.exclude_any)
        if exclude_title_hits or exclude_hits:
            return RelevanceDecision(
                relevant=False,
                score=-10.0,
                method="keywords",
                reason="excluded by semantic filter",
                matched_exclude=exclude_title_hits + exclude_hits,
            )

        required_hits = match_terms(normalized_text, self.config.required_any)
        boost_hits = match_terms(normalized_text, self.config.boost_any)
        score = len(required_hits) * 2.0 + len(boost_hits)
        has_required = bool(required_hits) or not self.config.required_any
        relevant = has_required and score >= self.config.min_score

        if depth == 0 and self.config.always_keep_depth0:
            relevant = True
            reason = "kept seed page after semantic scoring"
        elif relevant:
            reason = "matched semantic keywords"
        elif not has_required:
            reason = "missing required semantic keyword"
        else:
            reason = "semantic score below threshold"

        return RelevanceDecision(
            relevant=relevant,
            score=score,
            method="keywords",
            reason=reason,
            matched_required=required_hits,
            matched_boost=boost_hits,
        )

    def _should_call_llm(self, keyword_decision: RelevanceDecision) -> bool:
        if self.llm is None:
            return False
        if self.config.llm_mode == "always":
            return True
        if self.config.llm_mode != "fallback":
            return False
        if keyword_decision.matched_exclude:
            return False
        distance = abs(keyword_decision.score - self.config.min_score)
        return distance <= self.config.llm_borderline_margin


class OpenAIRelevanceClassifier:
    def __init__(self, config: RelevanceFilterConfig, api_key: str, cache_dir: Path | None) -> None:
        self.config = config
        self.api_key = api_key
        self.cache_dir = cache_dir
        self.calls = 0

    def classify(
        self,
        title: str,
        text: str,
        url: str,
        keyword_decision: RelevanceDecision,
    ) -> RelevanceDecision | None:
        if self.calls >= self.config.max_llm_calls:
            return None
        cache_path = self._cache_path(title=title, text=text, url=url)
        if cache_path and cache_path.exists():
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
        else:
            payload = self._call_api(title=title, text=text, url=url, keyword_decision=keyword_decision)
            if payload is None:
                return None
            if cache_path:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")
            self.calls += 1

        relevant = bool(payload.get("relevant", False))
        confidence = float(payload.get("confidence", 0.0))
        reason = str(payload.get("reason", "llm relevance decision"))
        score = keyword_decision.score + confidence
        return RelevanceDecision(
            relevant=relevant and confidence >= self.config.llm_threshold,
            score=score,
            method="llm",
            reason=reason,
            matched_required=keyword_decision.matched_required,
            matched_boost=keyword_decision.matched_boost,
            matched_exclude=keyword_decision.matched_exclude,
            llm=payload,
        )

    def _call_api(
        self,
        title: str,
        text: str,
        url: str,
        keyword_decision: RelevanceDecision,
    ) -> dict[str, Any] | None:
        prompt = {
            "scope": self.config.query,
            "url": url,
            "title": title,
            "text": collapse_text(text, max_chars=self.config.llm_max_chars),
            "keyword_decision": keyword_decision.to_json(),
        }
        body = {
            "model": self.config.llm_model,
            "input": [
                {
                    "role": "system",
                    "content": (
                        "You are a strict biomedical crawler relevance classifier. "
                        "Return only whether the page is about the requested scope. "
                        "Reject broad background pages unless they are directly about therapeutic antibodies, "
                        "drug targets, medical indications, mechanisms, or pharmacology."
                    ),
                },
                {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "relevance_decision",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "relevant": {"type": "boolean"},
                            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                            "reason": {"type": "string"},
                        },
                        "required": ["relevant", "confidence", "reason"],
                    },
                }
            },
        }
        request = Request(
            "https://api.openai.com/v1/responses",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=30) as response:
                response_payload = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError):
            return None
        try:
            return parse_response_json(response_payload)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None

    def _cache_path(self, title: str, text: str, url: str) -> Path | None:
        if self.cache_dir is None:
            return None
        digest = hashlib.sha256(
            json.dumps(
                {
                    "model": self.config.llm_model,
                    "query": self.config.query,
                    "title": title,
                    "text": collapse_text(text, max_chars=self.config.llm_max_chars),
                    "url": url,
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        return self.cache_dir / f"{digest}.json"


def parse_response_json(response_payload: dict[str, Any]) -> dict[str, Any] | None:
    if isinstance(response_payload.get("output_text"), str):
        return json.loads(response_payload["output_text"])
    for item in response_payload.get("output", []):
        for content in item.get("content", []):
            text = content.get("text")
            if text:
                return json.loads(text)
    return None


def match_terms(normalized_text: str, terms: list[str]) -> list[str]:
    hits = []
    for term in terms:
        normalized_term = normalize_for_matching(term)
        if not normalized_term:
            continue
        if re.search(r"[\u4e00-\u9fff]", normalized_term):
            matched = normalized_term in normalized_text
        else:
            matched = re.search(rf"(?<![a-z0-9]){re.escape(normalized_term)}(?![a-z0-9])", normalized_text) is not None
        if matched:
            hits.append(term)
    return hits


def normalize_for_matching(text: str) -> str:
    normalized = text.lower()
    normalized = normalized.replace("α", "alpha").replace("Α", "alpha")
    normalized = re.sub(r"[_/]+", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized.strip()


def normalize_title_exact(title: str) -> str:
    title = re.sub(r"\s+-\s+.*$", "", title)
    return normalize_for_matching(title)
