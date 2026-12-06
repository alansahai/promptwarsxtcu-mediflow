"""Integration tests for seeded demo scenario, caching, and repository errors."""

import pytest

from mediflow.data.repository import InMemoryRepository
from mediflow.data.seed import build_seed
from mediflow.domain.exceptions import ConflictError, DomainValidationError, NotFoundError
from mediflow.domain.models import RiskLevel, TransferStatus
from mediflow.services.engine import SupplyEngine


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
    """Snapshot object is reused when version is unchanged and rebuilt on spike/approval."""
    snap_1 = seeded_engine.snapshot()
    snap_2 = seeded_engine.snapshot()
    assert snap_1 is snap_2

    seeded_engine.simulate_spike("FAC-C", "MED-X", extra_units_per_day=5, days=3)
    snap_3 = seeded_engine.snapshot()
    assert snap_3 is not snap_1
    assert snap_3.version > snap_1.version


def test_repository_and_engine_error_guards(seeded_engine: SupplyEngine, sim_date) -> None:
    """Invalid operations raise explicit domain exceptions."""
    repo = InMemoryRepository(build_seed(sim_date))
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
    assert summary.stockouts_prevented <= summary.items_at_risk

    exp_at_risk = {e.batch_id: e.at_risk_quantity for e in snap.expiry}
    total_batch_risk = sum(exp_at_risk.values())
    assert 0 < summary.wastage_avoided_units <= total_batch_risk
    assert summary.wastage_avoided_units < 200  # Previously overstated at 315

    # Every counted stockout_prevented pair must have a covering proposal arriving before stockout.
    covered_pairs = {
        (p.receiver_facility_id, p.medicine_id)
        for p in snap.proposals
        if p.status in {TransferStatus.PENDING_APPROVAL, TransferStatus.APPROVED}
        and snap.forecasts[(p.receiver_facility_id, p.medicine_id)].risk
        in {RiskLevel.CRITICAL, RiskLevel.HIGH}
        and (
            (
                snap.forecasts[(p.receiver_facility_id, p.medicine_id)].stockout_date is not None
                and p.arrival_date
                < snap.forecasts[(p.receiver_facility_id, p.medicine_id)].stockout_date
            )
            or (p.is_emergency and p.arrival_date == snap.as_of)
        )
    }
    assert summary.stockouts_prevented == len(covered_pairs)

    # Approving one proposal must not inflate stockouts_prevented above items_at_risk.
    first = snap.proposals[0]
    seeded_engine.approve_transfer(first.id, "Dr. Priya Nair", "Approve check")
    after_approve = seeded_engine.get_dashboard_summary()
    assert after_approve.stockouts_prevented <= after_approve.items_at_risk

    # Rejecting an active proposal drops stockouts_prevented when no replacement lane covers it.
    remaining = seeded_engine.list_proposals(status=TransferStatus.PENDING_APPROVAL)
    if remaining:
        seeded_engine.reject_transfer(remaining[0].id, "Dr. Priya Nair", "Reject check")
        after_reject = seeded_engine.get_dashboard_summary()
        assert after_reject.stockouts_prevented <= after_reject.items_at_risk
