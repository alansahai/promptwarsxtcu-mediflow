"""Intent-specific Ask MediFlow response builder over existing analytics services."""

from dataclasses import dataclass
from types import MappingProxyType

from mediflow.config import AppSettings, TransferLimits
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
from mediflow.services.ask_intent import ParsedQuery, parse_query
from mediflow.services.explain import InsightRequest, build_deterministic_insight
from mediflow.services.gemini_adapter import rewrite_with_gemini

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
    """Parse intent/entities deterministically, answer via services, and optionally polish."""
    parsed = parse_query(ctx.query, ctx.facilities, ctx.medicines)
    anchor_fac, anchor_med = _anchor_pair(ctx, parsed.facility, parsed.medicine)
    base = _build_base_insight(ctx, anchor_fac, anchor_med)
    answered = _apply_intent(ctx, base, parsed)
    return _maybe_polish_answer(answered, (anchor_fac, anchor_med), ctx.settings)


def _anchor_pair(
    ctx: AskContext, fac: Facility | None, med: Medicine | None
) -> tuple[Facility, Medicine]:
    """Choose the best representative `(Facility, Medicine)` for the base Insight."""
    if fac is not None and med is not None:
        return fac, med
    fac_id = fac.id if fac else None
    med_id = med.id if med else None
    top = _pick_top_forecast(ctx, fac_id, med_id)
    return _resolve_facility(ctx, fac, top), _resolve_medicine(ctx, med, top)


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


def _update_insight(base: Insight, explanation: str, drivers: list[str] | None = None) -> Insight:
    """Return a copy of `base` with updated deterministic explanation and optional drivers."""
    updates: dict[str, object] = {"explanation": explanation, "explanation_source": "deterministic"}
    if drivers is not None:
        updates["drivers"] = drivers
    return base.model_copy(update=updates)


def _apply_intent(ctx: AskContext, base: Insight, parsed: ParsedQuery) -> Insight:
    """Tailor deterministic explanation and drivers to the parsed intent."""
    if parsed.unknown_target:
        return _format_unknown_answer(parsed.cleaned_query, base)
    if parsed.intent == "expiry":
        return _format_expiry_answer(ctx, base, (parsed.facility, parsed.medicine))
    if parsed.intent == "procurement":
        return _format_procurement_answer(ctx, base, (parsed.facility, parsed.medicine))
    if parsed.intent == "summary" and (parsed.facility is None or parsed.medicine is None):
        return _format_summary_answer(ctx, base, parsed.facility)
    return base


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
    return _update_insight(base, text, drivers)


def _format_expiry_answer(
    ctx: AskContext, base: Insight, matched: tuple[Facility | None, Medicine | None]
) -> Insight:
    """Summarize FEFO near-expiry lots matching the queried scope."""
    scoped = _scoped_expiry_risks(ctx.expiry, matched)
    if not scoped:
        return _update_insight(
            base,
            f"No batches have at-risk expiry quantities for {base.facility_id} "
            f"{base.medicine_id}; wastage avoided across the network is "
            f"{ctx.summary.wastage_avoided_units} units.",
        )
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
    return _update_insight(base, text, drivers)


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
        return _update_insight(
            base,
            f"No replenishment orders are currently triggered for {base.facility_id} "
            f"{base.medicine_id}; net stock covers demand above its reorder point.",
        )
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
    return _update_insight(base, text, drivers)


def _format_summary_answer(ctx: AskContext, base: Insight, fac: Facility | None) -> Insight:
    """Summarize either a single facility overview or region-wide dashboard KPIs."""
    s = ctx.summary
    if fac is not None:
        fac_fc = [f for f in ctx.forecasts.values() if f.facility_id == fac.id]
        risk_cnt = sum(1 for f in fac_fc if f.risk in (RiskLevel.CRITICAL, RiskLevel.HIGH))
        return _update_insight(
            base,
            f"{fac.name} ({fac.id}) has {risk_cnt} items at CRITICAL/HIGH risk across "
            f"{len(fac_fc)} medicines; most urgent is {base.medicine_id} "
            f"({base.risk.value}, {base.usable_stock} usable units).",
        )
    return _update_insight(
        base,
        f"Network status as of {s.as_of.isoformat()}: {s.items_at_risk} items at risk "
        f"({s.critical_items} critical, {s.high_items} high), {s.stockouts_addressable} "
        f"stockouts addressable, {s.open_proposals} open proposals, and "
        f"{s.wastage_avoided_units} expiry units protected.",
    )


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
