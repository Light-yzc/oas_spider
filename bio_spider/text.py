from __future__ import annotations

import html
import re


_REF_RE = re.compile(r"<ref\b[^>/]*/>|<ref\b[^>]*>.*?</ref>", flags=re.IGNORECASE | re.DOTALL)
_COMMENT_RE = re.compile(r"<!--.*?-->", flags=re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")


def clean_wikitext(wikitext: str) -> str:
    """Convert enough wikitext to plain text for downstream NLP/rules."""
    text = _COMMENT_RE.sub("", wikitext)
    text = _REF_RE.sub("", text)
    text = _remove_tables(text)
    text = _remove_templates(text)
    text = _convert_links(text)
    text = text.replace("'''", "").replace("''", "")
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    text = _strip_markup_lines(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def collapse_text(text: str, max_chars: int | None = None) -> str:
    collapsed = re.sub(r"\s+", " ", text).strip()
    if max_chars is not None and len(collapsed) > max_chars:
        return collapsed[: max_chars - 3].rstrip() + "..."
    return collapsed


def _remove_tables(text: str) -> str:
    return re.sub(r"\{\|.*?\|\}", "", text, flags=re.DOTALL)


def _remove_templates(text: str) -> str:
    result: list[str] = []
    i = 0
    depth = 0
    while i < len(text):
        if text.startswith("{{", i):
            depth += 1
            i += 2
            continue
        if depth and text.startswith("}}", i):
            depth -= 1
            i += 2
            continue
        if depth == 0:
            result.append(text[i])
        i += 1
    return "".join(result)


def _convert_links(text: str) -> str:
    def replace_link(match: re.Match[str]) -> str:
        body = match.group(1)
        lower = body.lower()
        if lower.startswith(("file:", "image:", "category:")):
            return ""
        if "|" in body:
            return body.split("|")[-1]
        return body

    previous = None
    current = text
    while previous != current:
        previous = current
        current = re.sub(r"\[\[([^\[\]]+)\]\]", replace_link, current)
    current = re.sub(r"\[(https?://\S+)\s+([^\]]+)\]", r"\2", current)
    current = re.sub(r"\[(https?://\S+)\]", "", current)
    return current


def _strip_markup_lines(text: str) -> str:
    lines = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        line = re.sub(r"^=+\s*(.*?)\s*=+$", r"\1", line)
        line = re.sub(r"^[#*:;]+\s*", "", line)
        if line:
            lines.append(line)
    return "\n".join(lines)
