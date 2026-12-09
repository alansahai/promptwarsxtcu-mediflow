"""Integration tests for seeded demo scenario, caching, and repository errors."""

from datetime import timedelta

import pytest

from mediflow.config import DEPARTURE_HOUR
from mediflow.data.repository import InMemoryRepository
from mediflow.data.seed import build_seed
from mediflow.domain.clock import FixedClock
from mediflow.domain.exceptions import ConflictError, DomainValidationError, NotFoundError
from mediflow.domain.models import (
    Facility,
    FacilityType,
    ItemForecast,
    Medicine,
    ProcurementRecommendation,
    RiskLevel,
    TransferProposal,
    TransferStatus,
    Urgency,
)
from mediflow.services.engine import SupplyEngine
from mediflow.services.summary import SummaryRequest, build_dashboard_summary


def test_seed_matches_exact_demo_balances_and_reproducibility(sim_date) -> None:
    """Seeded demo quantities and coordinates are deterministic across runs."""
    seed_1 = build_seed(sim_date)
    seed_2 = build_seed(sim_date)
    assert seed_1 == seed_2
    assert len(seed_1.facilities) == 11
    assert len(seed_1.medicines) == 15

    def usable_sum(fac_id: str, med_id: str) -> int:
        return sum(
            b.quantity
            for b in seed_1.batches
            if b.facility_id == fac_id and b.medicine_id == med_id and b.expiry_date >= sim_date
        )

    assert usable_sum("FAC-A", "MED-X") == 5
    assert usable_sum("FAC-B", "MED-X") == 100
    assert usable_sum("FAC-C", "MED-X") == 20
    assert usable_sum("FAC-A", "MED-Y") == 80
    assert usable_sum("FAC-B", "MED-Y") == 10
    assert usable_sum("FAC-C", "MED-Y") == 15
    assert usable_sum("FAC-A", "MED-Z") == 20
    assert usable_sum("FAC-B", "MED-Z") == 15
    assert usable_sum("FAC-C", "MED-Z") == 120


def test_demo_scenario_facility_a_stockout_and_b_donor_proposal(
    seeded_engine: SupplyEngine,
) -> None:
    """Facility A runs out of Medicine X in ~4 days and B is proposed as donor."""
    snap = seeded_engine.snapshot()
    fc_ax = snap.forecasts[("FAC-A", "MED-X")]
    assert fc_ax.risk == RiskLevel.CRITICAL
    assert fc_ax.days_to_stockout is not None
    assert 3.5 <= fc_ax.days_to_stockout <= 4.5

    ax_props = [
        p for p in snap.proposals if p.receiver_facility_id == "FAC-A" and p.medicine_id == "MED-X"
    ]
    assert len(ax_props) >= 1
    assert ax_props[0].donor_facility_id == "FAC-B"
    assert ax_props[0].status == TransferStatus.PENDING_APPROVAL

    # Verify Facility B MED-X near-expiry lot is flagged by expiry intelligence.
    b_expiry = [
        e
        for e in snap.expiry
        if e.facility_id == "FAC-B" and e.medicine_id == "MED-X" and e.at_risk_quantity > 0
    ]
    assert len(b_expiry) == 1


def test_engine_caches_by_version_and_invalidates_on_mutation(
    seeded_engine: SupplyEngine,
) -> None:
    """Snapshot is reused across reads and what-if simulations, and rebuilt on approval."""
    snap_1 = seeded_engine.snapshot()
    snap_2 = seeded_engine.snapshot()
    assert snap_1 is snap_2

    seeded_engine.simulate_spike("FAC-C", "MED-X", extra_units_per_day=5, days=3)
    assert seeded_engine.snapshot() is snap_1

    prop_id = snap_1.proposals[0].id
    seeded_engine.approve_transfer(prop_id, "Dr. Priya Nair", "Confirm cache invalidation")
    snap_3 = seeded_engine.snapshot()
    assert snap_3 is not snap_1
    assert snap_3.version > snap_1.version


def test_simulate_spike_returns_deltas_without_mutating_live_snapshot(
    seeded_engine: SupplyEngine,
) -> None:
    """What-if spike simulation returns forecast, proposals, and deltas without mutation."""
    before = seeded_engine.snapshot()
    result = seeded_engine.simulate_spike("FAC-C", "MED-Z", extra_units_per_day=30, days=3)
    after = seeded_engine.snapshot()

    assert result.simulated_only is True
    assert result.units_injected == 90
    assert result.forecast.risk in {RiskLevel.CRITICAL, RiskLevel.HIGH, RiskLevel.MEDIUM}
    assert result.kpi_deltas.items_at_risk_delta >= 0
    assert isinstance(result.proposals, list)
    assert after is before
    assert after.version == before.version
    assert after.summary == before.summary
    assert after.forecasts == before.forecasts
    assert after.proposals == before.proposals


def test_repository_and_engine_error_guards(seeded_engine: SupplyEngine, sim_date) -> None:
    """Invalid operations raise explicit domain exceptions."""
    repo = InMemoryRepository(build_seed(sim_date))
    repo.add_consumption("FAC-A", "MED-X", sim_date, 2)
    with pytest.raises(DomainValidationError):
        repo.add_consumption("FAC-A", "MED-X", sim_date, -1)
    with pytest.raises(NotFoundError):
        repo.get_facility("FAC-NOPE")
    with pytest.raises(NotFoundError):
        repo.get_medicine("MED-NOPE")
    with pytest.raises(ConflictError):
        repo.deduct_batch("B-FAC-A-MED-X-1", 9999)
    with pytest.raises(DomainValidationError):
        seeded_engine.simulate_spike("FAC-A", "MED-X", 0, 3)


def test_story_overrides_exercise_sparse_zero_and_near_expiry(
    seeded_engine: SupplyEngine,
) -> None:
    """Seeded network includes sparse history, zero demand, and near-expiry edge cases."""
    snap = seeded_engine.snapshot()
    sparse_fc = snap.forecasts[("FAC-06", "MED-ADRN")]
    assert sparse_fc.confidence < 0.5

    zero_fc = snap.forecasts[("FAC-11", "MED-ARTA")]
    assert zero_fc.average_daily_demand == 0.0
    assert zero_fc.days_to_stockout is None
    assert zero_fc.risk == RiskLevel.LOW

    shortage_fc = snap.forecasts[("FAC-04", "MED-INSU")]
    assert shortage_fc.risk == RiskLevel.CRITICAL

    near_exp = [
        e
        for e in snap.expiry
        if e.facility_id == "FAC-05" and e.medicine_id == "MED-OXYT" and e.days_to_expiry <= 20
    ]
    assert len(near_exp) >= 1


def test_demo_kpis_are_consistent_and_avoid_double_counting(
    seeded_engine: SupplyEngine,
) -> None:
    """KPIs count real expiry overlap and distinct covered at-risk pairs <= items_at_risk."""
    snap = seeded_engine.snapshot()
    summary = snap.summary
    assert summary.stockouts_addressable <= summary.items_at_risk

    exp_at_risk = {e.batch_id: e.at_risk_quantity for e in snap.expiry}
    total_batch_risk = sum(exp_at_risk.values())
    assert 0 < summary.wastage_avoided_units <= total_batch_risk
    assert summary.wastage_avoided_units < 200  # Previously overstated at 315

    # Every counted stockout_addressable pair must cover lead time or have procurement.
    med_leads = {m.id: m.lead_time_days for m in seeded_engine.list_medicines()}
    proc_keys = {(r.facility_id, r.medicine_id) for r in snap.procurement}
    covered_pairs: set[tuple[str, str]] = set()
    for (fac_id, med_id), fc in snap.forecasts.items():
        if fc.risk not in {RiskLevel.CRITICAL, RiskLevel.HIGH}:
            continue
        inbound_qty = sum(
            p.quantity
            for p in snap.proposals
            if p.receiver_facility_id == fac_id
            and p.medicine_id == med_id
            and p.status in {TransferStatus.PENDING_APPROVAL, TransferStatus.APPROVED}
            and (
                (fc.stockout_date is not None and p.arrival_date < fc.stockout_date)
                or (p.is_emergency and p.arrival_date == snap.as_of)
            )
        )
        if (fac_id, med_id) in proc_keys or (
            inbound_qty > 0
            and fc.average_daily_demand > 0
            and (fc.usable_stock + inbound_qty) / fc.average_daily_demand >= med_leads[med_id]
        ):
            covered_pairs.add((fac_id, med_id))
    assert summary.stockouts_addressable == len(covered_pairs)

    # Approving one proposal must not inflate stockouts_addressable above items_at_risk.
    first = snap.proposals[0]
    seeded_engine.approve_transfer(first.id, "Dr. Priya Nair", "Approve check")
    after_approve = seeded_engine.get_dashboard_summary()
    assert after_approve.stockouts_addressable <= after_approve.items_at_risk

    # Rejecting an active proposal keeps stockouts_addressable consistent.
    remaining = seeded_engine.list_proposals(status=TransferStatus.PENDING_APPROVAL)
    if remaining:
        seeded_engine.reject_transfer(remaining[0].id, "Dr. Priya Nair", "Reject check")
        after_reject = seeded_engine.get_dashboard_summary()
        assert after_reject.stockouts_addressable <= after_reject.items_at_risk


def test_stockouts_addressable_excludes_proposal_with_insufficient_lead_time_cover(
    sim_date,
) -> None:
    """A proposal covering fewer days than lead_time_days (with no procurement) is NOT counted."""
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    fac_a = Facility(
        id="FAC-A",
        name="Site A",
        facility_type=FacilityType.HOSPITAL,
        latitude=17.4,
        longitude=78.5,
        district="Central",
    )
    fac_b = fac_a.model_copy(update={"id": "FAC-B", "name": "Site B"})
    med = Medicine(id="MED-X", name="Med X", form="unit", unit_value=10.0, lead_time_days=10)

    fc_short = ItemForecast(
        facility_id="FAC-A",
        medicine_id="MED-X",
        usable_stock=2,
        expired_stock=0,
        average_daily_demand=2.0,
        history_mean=2.0,
        demand_std=0.2,
        trend_per_day=0.0,
        spike_detected=False,
        days_to_stockout=1.0,
        stockout_date=sim_date + timedelta(days=1),
        risk=RiskLevel.CRITICAL,
        confidence=0.9,
        daily_forecast=[2.0] * 30,
    )
    # (2 + 6) / 2.0 = 4.0 days < 10 lead_time_days -> NOT addressable without procurement.
    small_prop = TransferProposal(
        id="PROP-X-B-A-1-1",
        medicine_id="MED-X",
        donor_facility_id="FAC-B",
        receiver_facility_id="FAC-A",
        batch_id="B-1",
        batch_number="L-1",
        quantity=6,
        distance_km=10.0,
        transit_hours=1.5,
        arrival_date=sim_date,
        expiry_date=sim_date + timedelta(days=90),
        score=80.0,
        status=TransferStatus.PENDING_APPROVAL,
        rationale="Partial cover",
        pair_key="MED-X:FAC-B->FAC-A",
        created_at=clock.now(),
    )
    summary_insufficient = build_dashboard_summary(
        SummaryRequest(
            version=1,
            as_of=sim_date,
            facilities=[fac_a, fac_b],
            medicines=[med],
            expiry=[],
            forecasts={("FAC-A", "MED-X"): fc_short},
            proposals=[small_prop],
            procurement=[],
            approved_wastage={},
        )
    )
    assert summary_insufficient.items_at_risk == 1
    assert summary_insufficient.stockouts_addressable == 0

    # Increasing proposal to 18 units ((2+18)/2.0 = 10 >= 10) or adding procurement covers it.
    full_prop = small_prop.model_copy(update={"quantity": 18})
    summary_full_tx = build_dashboard_summary(
        SummaryRequest(
            version=1,
            as_of=sim_date,
            facilities=[fac_a, fac_b],
            medicines=[med],
            expiry=[],
            forecasts={("FAC-A", "MED-X"): fc_short},
            proposals=[full_prop],
            procurement=[],
            approved_wastage={},
        )
    )
    assert summary_full_tx.stockouts_addressable == 1

    proc = ProcurementRecommendation(
        facility_id="FAC-A",
        medicine_id="MED-X",
        average_daily_demand=2.0,
        demand_std=0.2,
        lead_time_days=10,
        safety_stock=1.0,
        reorder_point=21.0,
        order_up_to=57.0,
        usable_stock=2,
        inbound_transfers=6,
        inbound_orders=0,
        outbound_transfers=0,
        net_position=8.0,
        order_quantity=49,
        order_by=sim_date,
        urgency=Urgency.IMMEDIATE,
        reason="Order needed",
    )
    summary_with_proc = build_dashboard_summary(
        SummaryRequest(
            version=1,
            as_of=sim_date,
            facilities=[fac_a, fac_b],
            medicines=[med],
            expiry=[],
            forecasts={("FAC-A", "MED-X"): fc_short},
            proposals=[small_prop],
            procurement=[proc],
            approved_wastage={},
        )
    )
    assert summary_with_proc.stockouts_addressable == 1


def test_seed_cold_chain_flags_keep_demo_scenario_intact(sim_date) -> None:
    """Insulin & Oxytocin require cold chain, 3 clinics lack it, and X/Y/Z stay non-cold."""
    seed = build_seed(sim_date)
    med_map = {m.id: m for m in seed.medicines}
    fac_map = {f.id: f for f in seed.facilities}
    assert med_map["MED-INSU"].cold_chain_required is True
    assert med_map["MED-OXYT"].cold_chain_required is True
    assert all(med_map[mid].cold_chain_required is False for mid in ("MED-X", "MED-Y", "MED-Z"))
    assert fac_map["FAC-A"].cold_chain_capable is True
    assert fac_map["FAC-B"].cold_chain_capable is True
    assert [f.id for f in seed.facilities if not f.cold_chain_capable] == [
        "FAC-06",
        "FAC-09",
        "FAC-11",
    ]
