from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from .http_cache import HttpClient
from .text import clean_wikitext


WIKI_API_BY_LANGUAGE = {
    "en": "https://en.wikipedia.org/w/api.php",
    "zh": "https://zh.wikipedia.org/w/api.php",
}

SECTION_ALIASES = {
    "medical_uses": {
        "en": ["medical uses", "uses", "indications"],
        "zh": ["医疗用途", "用途", "适应症"],
    },
    "mechanism": {
        "en": ["mechanism of action", "mechanism", "pharmacology"],
        "zh": ["作用机制", "药理学", "药理"],
    },
}


@dataclass
class WikiSection:
    kind: str
    language: str
    page_title: str
    page_id: int | None
    section_title: str
    section_index: str
    url: str
    wikitext: str
    text: str

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "language": self.language,
            "page_title": self.page_title,
            "page_id": self.page_id,
            "section_title": self.section_title,
            "section_index": self.section_index,
            "url": self.url,
            "wikitext": self.wikitext,
            "text": self.text,
        }


@dataclass
class WikiResult:
    requested_title: str
    requested_languages: list[str]
    sections: dict[str, WikiSection] = field(default_factory=dict)
    pages_tried: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def section_text(self, kind: str) -> str:
        section = self.sections.get(kind)
        return section.text if section else ""

    @property
    def primary_page_title(self) -> str:
        if self.sections:
            return next(iter(self.sections.values())).page_title
        for page in self.pages_tried:
            if page.get("page_title"):
                return str(page["page_title"])
        return ""

    @property
    def primary_url(self) -> str:
        if self.sections:
            return next(iter(self.sections.values())).url
        return ""

    @property
    def languages_used(self) -> list[str]:
        languages = []
        for section in self.sections.values():
            if section.language not in languages:
                languages.append(section.language)
        return languages

    def to_json(self) -> dict[str, Any]:
        return {
            "requested_title": self.requested_title,
            "requested_languages": self.requested_languages,
            "languages_used": self.languages_used,
            "primary_page_title": self.primary_page_title,
            "primary_url": self.primary_url,
            "pages_tried": self.pages_tried,
            "errors": self.errors,
            "sections": {key: value.to_json() for key, value in self.sections.items()},
        }


class WikiClient:
    def __init__(self, http_client: HttpClient) -> None:
        self.http = http_client

    def fetch_sections(self, title: str, languages: list[str]) -> WikiResult:
        result = WikiResult(requested_title=title, requested_languages=languages)
        missing = {"medical_uses", "mechanism"}

        for language in languages:
            api_url = WIKI_API_BY_LANGUAGE.get(language)
            if not api_url:
                result.errors.append(f"unsupported wiki language: {language}")
                continue

            toc_payload = self._fetch_toc(api_url, title)
            if "error" in toc_payload:
                result.pages_tried.append(
                    {"language": language, "error": toc_payload["error"].get("info", "unknown")}
                )
                continue

            parse = toc_payload.get("parse", {})
            page_title = parse.get("title", title)
            page_id = parse.get("pageid")
            sections = parse.get("tocdata", {}).get("sections", [])
            result.pages_tried.append(
                {
                    "language": language,
                    "page_title": page_title,
                    "page_id": page_id,
                    "matched_kinds": sorted(missing),
                }
            )

            for kind in list(missing):
                selected = select_section(sections, SECTION_ALIASES[kind].get(language, []))
                if not selected:
                    continue
                wikitext_payload = self._fetch_wikitext(api_url, page_title, selected["index"])
                section_wikitext = (
                    wikitext_payload.get("parse", {}).get("wikitext", {}).get("*", "")
                )
                if not section_wikitext:
                    continue
                result.sections[kind] = WikiSection(
                    kind=kind,
                    language=language,
                    page_title=page_title,
                    page_id=page_id,
                    section_title=selected.get("line", ""),
                    section_index=str(selected["index"]),
                    url=wiki_page_url(language, page_title),
                    wikitext=section_wikitext,
                    text=clean_wikitext(section_wikitext),
                )
                missing.remove(kind)

            if not missing:
                break

        return result

    def _fetch_toc(self, api_url: str, title: str) -> dict[str, Any]:
        return self.http.get_json(
            api_url,
            {
                "action": "parse",
                "page": title,
                "prop": "tocdata",
                "format": "json",
                "redirects": "1",
                "origin": "*",
            },
        )

    def _fetch_wikitext(self, api_url: str, title: str, section_index: str) -> dict[str, Any]:
        return self.http.get_json(
            api_url,
            {
                "action": "parse",
                "page": title,
                "prop": "wikitext",
                "section": section_index,
                "format": "json",
                "redirects": "1",
                "origin": "*",
            },
        )


def select_section(sections: list[dict[str, Any]], aliases: list[str]) -> dict[str, Any] | None:
    normalized_aliases = [_normalize_section_title(alias) for alias in aliases]
    candidates = [
        section
        for section in sections
        if str(section.get("index", "")) and _normalize_section_title(section.get("line", ""))
    ]

    for alias in normalized_aliases:
        for section in candidates:
            if _normalize_section_title(section.get("line", "")) == alias:
                return section

    for alias in normalized_aliases:
        for section in candidates:
            line = _normalize_section_title(section.get("line", ""))
            if alias in line or line in alias:
                return section

    return None


def wiki_page_url(language: str, title: str) -> str:
    encoded_title = quote(title.replace(" ", "_"))
    return f"https://{language}.wikipedia.org/wiki/{encoded_title}"


def _normalize_section_title(title: str) -> str:
    return " ".join(str(title).strip().lower().split())
