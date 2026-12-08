"""Natural-language Q&A service using deterministic intent and entity matching."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TypeVar

from mediflow.config import MAX_ASK_QUERY_LENGTH, AppSettings, TransferLimits
from mediflow.domain.exceptions import DomainValidationError
from mediflow.domain.models import (
    DashboardSummary,
    ExpiryAssessment,
    Facility,
    Insight,
    ItemForecast,
    Medicine,
    ProcurementRecommendation,
    RiskLevel,
    StockBatch,
    TransferProposal,
)
from mediflow.services.explain import InsightRequest, build_deterministic_insight
from mediflow.services.gemini_adapter import rewrite_with_gemini

EntityT = TypeVar("EntityT")

_INTENT_KEYWORDS: MappingProxyType[str, tuple[str, ...]] = MappingProxyType(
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
_NETWORK_WORDS = frozenset(
    {"network", "region", "regional", "overall", "all", "everything", "across", "top", "any"}
)
_STOP_WORDS = frozenset(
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
_KNOWN_TERMS = (
    frozenset(kw for words in _INTENT_KEYWORDS.values() for kw in words)
    | _NETWORK_WORDS
    | _STOP_WORDS
)
_RISK_ORDER = MappingProxyType(
    {RiskLevel.CRITICAL: 0, RiskLevel.HIGH: 1, RiskLevel.MEDIUM: 2, RiskLevel.LOW: 3}
)


@dataclass(frozen=True, slots=True)
class AskContext:
    """Read-only network snapshot and runtime settings for query answering."""

    query: str
    forecasts: dict[tuple[str, str], ItemForecast]
    expiry: list[ExpiryAssessment]
    proposals: list[TransferProposal]
    procurement: list[ProcurementRecommendation]
    summary: DashboardSummary
    facilities: list[Facility]
    medicines: list[Medicine]
    batches: list[StockBatch]
    transfer_limits: TransferLimits
    settings: AppSettings


def answer_query(ctx: AskContext) -> Insight:
    """Resolve intent and entities deterministically, then optionally polish via Gemini."""
    cleaned = ctx.query.strip()
    if not cleaned or len(cleaned) > MAX_ASK_QUERY_LENGTH:
        raise DomainValidationError(
            f"Query must be between 1 and {MAX_ASK_QUERY_LENGTH} characters."
        )
    intent = detect_intent(cleaned)
    fac = _match_entity(cleaned, ctx.facilities, lambda f: (f.id, f.name))
    med = _match_entity(cleaned, ctx.medicines, lambda m: (m.id, m.name))
    anchor_fac, anchor_med = _anchor_pair(ctx, fac, med)
    base = _build_base_insight(ctx, anchor_fac, anchor_med)
    answered = _apply_intent(ctx, base, intent, (fac, med))
    return _maybe_polish_answer(answered, (anchor_fac, anchor_med), ctx.settings)


def detect_intent(query: str) -> str:
    """Classify natural-language query intent from deterministic keyword matches."""
    lower = query.lower()
    tokens = set(_tokenize(lower))
    for intent in ("expiry", "procurement", "stockout", "summary"):
        if any(kw in tokens or kw in lower for kw in _INTENT_KEYWORDS[intent]):
            return intent
    return "summary"


def _tokenize(text: str) -> list[str]:
    """Extract lowercase alphanumeric/hyphen tokens from free text."""
    return re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())


def _match_entity(
    query: str, items: Sequence[EntityT], key_fn: Callable[[EntityT], tuple[str, str]]
) -> EntityT | None:
    """Match the most specific entity referenced by ID or distinctive name token."""
    lower = query.lower()
    tokens = set(_tokenize(lower))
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
        words = [w for w in _tokenize(name) if len(w) >= 3 and w not in _STOP_WORDS]
        if any(w in tokens for w in words):
            return item
    return None


def _anchor_pair(
    ctx: AskContext, fac: Facility | None, med: Medicine | None
) -> tuple[Facility, Medicine]:
    """Choose the best representative `(Facility, Medicine)` for the base Insight."""
    if fac is not None and med is not None:
        return fac, med
    fac_id = fac.id if fac else None
    med_id = med.id if med else None
    top = _pick_top_forecast(ctx, fac_id, med_id)
    resolved_fac = _resolve_facility(ctx, fac, top)
    resolved_med = _resolve_medicine(ctx, med, top)
    return resolved_fac, resolved_med


def _resolve_facility(ctx: AskContext, fac: Facility | None, top: ItemForecast | None) -> Facility:
    """Resolve explicit, top-forecast, or default facility."""
    if fac is not None:
        return fac
    if top is None:
        return ctx.facilities[0]
    return {f.id: f for f in ctx.facilities}[top.facility_id]


def _resolve_medicine(ctx: AskContext, med: Medicine | None, top: ItemForecast | None) -> Medicine:
    """Resolve explicit, top-forecast, or default medicine."""
    if med is not None:
        return med
    if top is None:
        return ctx.medicines[0]
    return {m.id: m for m in ctx.medicines}[top.medicine_id]


def _pick_top_forecast(
    ctx: AskContext, fac_id: str | None, med_id: str | None
) -> ItemForecast | None:
    """Pick the highest-risk matching forecast, breaking ties by shortest cover."""
    matches = [
        fc
        for fc in ctx.forecasts.values()
        if (fac_id is None or fc.facility_id == fac_id)
        and (med_id is None or fc.medicine_id == med_id)
    ]
    if not matches:
        return None
    return min(
        matches,
        key=lambda f: (
            _RISK_ORDER[f.risk],
            f.days_to_stockout if f.days_to_stockout is not None else 1e9,
        ),
    )


def _build_base_insight(ctx: AskContext, fac: Facility, med: Medicine) -> Insight:
    """Build deterministic Insight for `(fac, med)` over current snapshot data."""
    proc = next(
        (p for p in ctx.procurement if p.facility_id == fac.id and p.medicine_id == med.id),
        None,
    )
    req = InsightRequest(
        facility=fac,
        medicine=med,
        forecast=ctx.forecasts[(fac.id, med.id)],
        all_forecasts=ctx.forecasts,
        facilities=ctx.facilities,
        batches=ctx.batches,
        proposals=ctx.proposals,
        procurement=proc,
        as_of=ctx.summary.as_of,
        limits=ctx.transfer_limits,
        settings=ctx.settings,
    )
    return build_deterministic_insight(req)


def _apply_intent(
    ctx: AskContext, base: Insight, intent: str, matched: tuple[Facility | None, Medicine | None]
) -> Insight:
    """Tailor deterministic explanation and drivers to the detected intent."""
    fac, med = matched
    if fac is None and med is None and _has_unknown_target(ctx.query):
        return _format_unknown_answer(ctx.query.strip(), base)
    if intent == "expiry":
        return _format_expiry_answer(ctx, base, matched)
    if intent == "procurement":
        return _format_procurement_answer(ctx, base, matched)
    if intent == "summary" and (fac is None or med is None):
        return _format_summary_answer(ctx, base, fac)
    return base


def _has_unknown_target(query: str) -> bool:
    """Return True when unmatched queries name specific unrecognized words."""
    tokens = _tokenize(query)
    if any(t in _NETWORK_WORDS for t in tokens):
        return False
    unknown = [t for t in tokens if len(t) >= 3 and t not in _KNOWN_TERMS]
    return bool(unknown)


def _format_unknown_answer(cleaned_query: str, base: Insight) -> Insight:
    """Explain clearly when no facility or medicine matched the user's question."""
    text = (
        f"No facility or medicine in the regional catalogue matched '{cleaned_query}'. "
        "Try an ID such as FAC-A..FAC-11 or MED-X..MED-ADRN, or ask for a network summary. "
        f"Top urgent baseline item: {base.facility_id} / {base.medicine_id} ({base.risk.value})."
    )
    drivers = [
        "No matching facility or medicine entity detected in query",
        "Known facility codes: FAC-A, FAC-B, FAC-C, FAC-04..FAC-11",
        f"Current highest-risk item: {base.facility_id} ({base.medicine_id})",
    ]
    return base.model_copy(
        update={"explanation": text, "drivers": drivers, "explanation_source": "deterministic"}
    )


def _format_expiry_answer(
    ctx: AskContext, base: Insight, matched: tuple[Facility | None, Medicine | None]
) -> Insight:
    """Summarize FEFO near-expiry lots matching the queried scope."""
    scoped = _scoped_expiry_risks(ctx.expiry, matched)
    if not scoped:
        text = (
            f"No batches have at-risk expiry quantities for {base.facility_id} "
            f"{base.medicine_id}; wastage avoided across the network is "
            f"{ctx.summary.wastage_avoided_units} units."
        )
        return base.model_copy(update={"explanation": text, "explanation_source": "deterministic"})
    top = scoped[0]
    total_risk = sum(e.at_risk_quantity for e in scoped)
    text = (
        f"{len(scoped)} batch(es) carry {total_risk} at-risk expiry units in scope: "
        f"highest is {top.facility_id} {top.medicine_id} ({top.batch_number}) with "
        f"{top.at_risk_quantity} at-risk units expiring in {top.days_to_expiry}d "
        f"(recommended: {top.action.value})."
    )
    drivers = [
        f"{e.facility_id} {e.medicine_id} lot {e.batch_number}: "
        f"{e.at_risk_quantity}/{e.quantity} at risk in {e.days_to_expiry}d ({e.action.value})"
        for e in scoped[:3]
    ]
    return base.model_copy(
        update={"explanation": text, "drivers": drivers, "explanation_source": "deterministic"}
    )


def _scoped_expiry_risks(
    expiry: list[ExpiryAssessment], matched: tuple[Facility | None, Medicine | None]
) -> list[ExpiryAssessment]:
    """Filter expiry assessments with positive risk within the matched facility/medicine."""
    fac, med = matched
    scoped = [
        e
        for e in expiry
        if (fac is None or e.facility_id == fac.id)
        and (med is None or e.medicine_id == med.id)
        and e.at_risk_quantity > 0
    ]
    scoped.sort(key=lambda e: (-e.at_risk_quantity, e.days_to_expiry))
    return scoped


def _format_procurement_answer(
    ctx: AskContext, base: Insight, matched: tuple[Facility | None, Medicine | None]
) -> Insight:
    """Summarize transfer-aware procurement recommendations for the queried scope."""
    fac, med = matched
    scoped = [
        p
        for p in ctx.procurement
        if (fac is None or p.facility_id == fac.id) and (med is None or p.medicine_id == med.id)
    ]
    if not scoped:
        text = (
            f"No replenishment orders are currently triggered for {base.facility_id} "
            f"{base.medicine_id}; net stock covers demand above its reorder point."
        )
        return base.model_copy(update={"explanation": text, "explanation_source": "deterministic"})
    return _build_procurement_insight(base, scoped)


def _build_procurement_insight(base: Insight, scoped: list[ProcurementRecommendation]) -> Insight:
    """Format explanation and drivers from non-empty procurement matches."""
    top = scoped[0]
    text = (
        f"Procurement recommended for {top.facility_id} {top.medicine_id}: order "
        f"{top.order_quantity} units by {top.order_by.isoformat()} ({top.urgency.value}). "
        f"Net position is {top.net_position:.0f} vs reorder point {top.reorder_point:.0f} "
        f"(pending transfers {top.inbound_transfers} units)."
    )
    drivers = [
        f"{p.facility_id} {p.medicine_id}: order {p.order_quantity} units ({p.urgency.value}), "
        f"net {p.net_position:.0f} <= ROP {p.reorder_point:.0f}"
        for p in scoped[:3]
    ]
    return base.model_copy(
        update={"explanation": text, "drivers": drivers, "explanation_source": "deterministic"}
    )


def _format_summary_answer(ctx: AskContext, base: Insight, fac: Facility | None) -> Insight:
    """Summarize either a single facility overview or region-wide dashboard KPIs."""
    s = ctx.summary
    if fac is not None:
        fac_fc = [f for f in ctx.forecasts.values() if f.facility_id == fac.id]
        risk_cnt = sum(1 for f in fac_fc if f.risk in (RiskLevel.CRITICAL, RiskLevel.HIGH))
        text = (
            f"{fac.name} ({fac.id}) has {risk_cnt} items at CRITICAL/HIGH risk across "
            f"{len(fac_fc)} medicines; most urgent is {base.medicine_id} "
            f"({base.risk.value}, {base.usable_stock} usable units)."
        )
        return base.model_copy(update={"explanation": text, "explanation_source": "deterministic"})
    text = (
        f"Network status as of {s.as_of.isoformat()}: {s.items_at_risk} items at risk "
        f"({s.critical_items} critical, {s.high_items} high), {s.stockouts_addressable} "
        f"stockouts addressable, {s.open_proposals} open proposals, and "
        f"{s.wastage_avoided_units} expiry units protected."
    )
    return base.model_copy(update={"explanation": text, "explanation_source": "deterministic"})


def _maybe_polish_answer(
    insight: Insight, pair: tuple[Facility, Medicine], settings: AppSettings
) -> Insight:
    """Optionally polish deterministic answer via Gemini with silent fallback."""
    if not settings.gemini_api_key:
        return insight
    rewritten = rewrite_with_gemini(insight, pair[0], pair[1], settings)
    if rewritten is None:
        return insight
    return insight.model_copy(update={"explanation": rewritten, "explanation_source": "gemini"})
