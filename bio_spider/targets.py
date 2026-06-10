from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


ALIAS_TO_SYMBOL = {
    "CD20": "MS4A1",
    "HER2": "ERBB2",
    "HER2/NEU": "ERBB2",
    "ERBB2": "ERBB2",
    "PD-1": "PDCD1",
    "PD1": "PDCD1",
    "PDCD1": "PDCD1",
    "TNF": "TNF",
    "TNF-ALPHA": "TNF",
    "TNF ALPHA": "TNF",
    "TNF-A": "TNF",
    "TNF-Α": "TNF",
    "TNFΑ": "TNF",
    "TNF-α": "TNF",
    "TNFα": "TNF",
    "VEGF": "VEGFA",
    "VEGF-A": "VEGFA",
    "VEGFA": "VEGFA",
    "EGFR": "EGFR",
    "CTLA-4": "CTLA4",
    "CTLA4": "CTLA4",
    "IL-6R": "IL6R",
    "IL6R": "IL6R",
    "IL-17A": "IL17A",
    "IL17A": "IL17A",
}

STOP_TARGETS = {
    "DNA",
    "RNA",
    "IV",
    "G1",
    "CDR",
    "CDRS",
    "MAPK",
    "PI3K",
    "AKT",
}

TARGET_PATTERNS = [
    re.compile(
        r"\b(?:binding\s+to\s+and\s+inhibiting|binds?\s+to\s+and\s+inhibits?|inhibits?|blocks?)\s+"
        r"[^.()]{0,120}\(([A-Z][A-Za-z0-9αΑ/-]{1,24})\)"
    ),
    re.compile(
        r"\b(?:targeted\s+against|directed\s+against|against|targeting|targets?|binds?\s+to|binding\s+to|blocks?|inhibits?)\s+"
        r"(?:the\s+)?(?:human\s+)?([A-Z][A-Za-z0-9αΑ/-]{1,24})\b"
    ),
    re.compile(r"\banti[-\s]?([A-Z][A-Za-z0-9αΑ/-]{1,24})\b"),
]


@dataclass(frozen=True)
class TargetCandidate:
    symbol: str
    alias: str
    source: str
    confidence: float

    def to_json(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "alias": self.alias,
            "source": self.source,
            "confidence": self.confidence,
        }


class TargetResolver:
    def __init__(self, manual_targets: Mapping[str, TargetCandidate] | None = None) -> None:
        self.manual_targets = dict(manual_targets or {})

    def resolve(self, drug_name: str, mechanism_text: str, medical_text: str = "") -> TargetCandidate | None:
        manual = self.manual_targets.get(normalize_drug_key(drug_name))
        if manual:
            return manual

        combined_text = "\n".join(part for part in [mechanism_text, medical_text] if part)
        for pattern in TARGET_PATTERNS:
            for match in pattern.finditer(combined_text):
                alias = clean_target_alias(match.group(1))
                candidate = target_from_alias(alias, source="wiki_rule")
                if candidate:
                    return candidate
        return None


def load_manual_targets(path: Path) -> dict[str, TargetCandidate]:
    targets: dict[str, TargetCandidate] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"drug_name", "target_symbol", "target_alias"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError(f"{path} must contain columns: drug_name,target_symbol,target_alias")
        for row in reader:
            drug_name = (row.get("drug_name") or "").strip()
            symbol = (row.get("target_symbol") or "").strip()
            alias = (row.get("target_alias") or "").strip() or symbol
            if not drug_name or not symbol:
                continue
            targets[normalize_drug_key(drug_name)] = TargetCandidate(
                symbol=symbol,
                alias=alias,
                source="manual",
                confidence=1.0,
            )
    return targets


def target_from_alias(alias: str, source: str) -> TargetCandidate | None:
    cleaned = clean_target_alias(alias)
    if not cleaned:
        return None

    normalized = normalize_target_alias(cleaned)
    if normalized in STOP_TARGETS:
        return None

    symbol = ALIAS_TO_SYMBOL.get(normalized)
    if symbol:
        return TargetCandidate(symbol=symbol, alias=cleaned, source=source, confidence=0.85)

    if _looks_like_target_symbol(cleaned):
        return TargetCandidate(symbol=cleaned.upper(), alias=cleaned, source=source, confidence=0.55)

    return None


def normalize_drug_key(value: str) -> str:
    return " ".join(value.strip().lower().split())


def clean_target_alias(value: str) -> str:
    cleaned = value.strip(" \t\r\n.,;:()[]{}")
    cleaned = cleaned.replace("–", "-").replace("—", "-")
    return cleaned


def normalize_target_alias(value: str) -> str:
    normalized = clean_target_alias(value).upper()
    normalized = normalized.replace("Α", "ALPHA").replace("α", "ALPHA")
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized


def _looks_like_target_symbol(value: str) -> bool:
    normalized = normalize_target_alias(value)
    if normalized in STOP_TARGETS:
        return False
    if len(normalized) < 2 or len(normalized) > 15:
        return False
    return bool(re.fullmatch(r"[A-Z0-9]+(?:[-/][A-Z0-9]+)*", normalized))
