"""Deterministic query normalisation, intent classification, and entity matching."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TypeVar

from mediflow.config import MAX_ASK_QUERY_LENGTH
from mediflow.domain.exceptions import DomainValidationError
from mediflow.domain.models import Facility, Medicine

EntityT = TypeVar("EntityT")

INTENT_KEYWORDS: MappingProxyType[str, tuple[str, ...]] = MappingProxyType(
    {
        "expiry": ("expiry", "expire", "expiring", "expired", "fefo", "wastage", "waste", "shelf"),
        "procurement": ("procure", "procurement", "order", "reorder", "purchase", "replenish"),
        "stockout": (
            "stockout",
            "stock-out",
            "shortage",
            "risk",
            "critical",
            "high",
            "transfer",
            "move",
            "cover",
            "forecast",
        ),
        "summary": ("summary", "overview", "status", "kpi", "network", "dashboard", "report"),
    }
)
NETWORK_WORDS = frozenset(
    {"network", "region", "regional", "overall", "all", "everything", "across", "top", "any"}
)
STOP_WORDS = frozenset(
    {
        "what",
        "which",
        "where",
        "when",
        "how",
        "much",
        "many",
        "need",
        "needs",
        "needed",
        "does",
        "about",
        "show",
        "give",
        "tell",
        "check",
        "find",
        "with",
        "from",
        "that",
        "this",
        "have",
        "running",
        "out",
        "soon",
        "batches",
        "batch",
        "items",
        "item",
        "facilities",
        "facility",
        "medicines",
        "medicine",
        "hospital",
        "clinic",
        "health",
        "centre",
        "center",
        "district",
        "pharmacy",
        "stock",
        "tablet",
        "tablets",
        "syrup",
        "solution",
        "oral",
        "injection",
    }
)
KNOWN_TERMS = (
    frozenset(kw for words in INTENT_KEYWORDS.values() for kw in words) | NETWORK_WORDS | STOP_WORDS
)


@dataclass(frozen=True, slots=True)
class ParsedQuery:
    """Structured result of deterministic Ask MediFlow query parsing."""

    cleaned_query: str
    intent: str
    facility: Facility | None
    medicine: Medicine | None
    unknown_target: bool


def parse_query(
    query: str, facilities: Sequence[Facility], medicines: Sequence[Medicine]
) -> ParsedQuery:
    """Validate, normalise, and parse intent plus facility/medicine entities."""
    cleaned = normalize_query(query)
    intent = detect_intent(cleaned)
    facility = match_entity(cleaned, facilities, lambda f: (f.id, f.name))
    medicine = match_entity(cleaned, medicines, lambda m: (m.id, m.name))
    unknown = facility is None and medicine is None and has_unknown_target(cleaned)
    return ParsedQuery(
        cleaned_query=cleaned,
        intent=intent,
        facility=facility,
        medicine=medicine,
        unknown_target=unknown,
    )


def normalize_query(query: str) -> str:
    """Trim whitespace and enforce length bounds on a natural-language query."""
    cleaned = query.strip()
    if not cleaned or len(cleaned) > MAX_ASK_QUERY_LENGTH:
        raise DomainValidationError(
            f"Query must be between 1 and {MAX_ASK_QUERY_LENGTH} characters."
        )
    return cleaned


def tokenize(text: str) -> list[str]:
    """Extract lowercase alphanumeric/hyphen tokens from free text."""
    return re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())


def detect_intent(query: str) -> str:
    """Classify natural-language query intent from deterministic keyword matches."""
    lower = query.lower()
    tokens = set(tokenize(lower))
    for intent in ("expiry", "procurement", "stockout", "summary"):
        if any(kw in tokens or kw in lower for kw in INTENT_KEYWORDS[intent]):
            return intent
    return "summary"


def match_entity(
    query: str, items: Sequence[EntityT], key_fn: Callable[[EntityT], tuple[str, str]]
) -> EntityT | None:
    """Match the most specific entity referenced by ID or distinctive name token."""
    lower = query.lower()
    tokens = set(tokenize(lower))
    for item in items:
        entity_id, _ = key_fn(item)
        if entity_id.lower() in tokens:
            return item
    return _match_by_name(lower, tokens, items, key_fn)


def _match_by_name(
    lower_query: str,
    tokens: set[str],
    items: Sequence[EntityT],
    key_fn: Callable[[EntityT], tuple[str, str]],
) -> EntityT | None:
    """Match an entity by full name substring or distinctive non-stopword token."""
    for item in items:
        _, name = key_fn(item)
        if name.lower() in lower_query:
            return item
        words = [w for w in tokenize(name) if len(w) >= 3 and w not in STOP_WORDS]
        if any(w in tokens for w in words):
            return item
    return None


def has_unknown_target(query: str) -> bool:
    """Return True when unmatched queries name specific unrecognized words."""
    tokens = tokenize(query)
    if any(t in NETWORK_WORDS for t in tokens):
        return False
    return any(len(t) >= 3 and t not in KNOWN_TERMS for t in tokens)
