"""Unit tests for smart redistribution constraints and scoring."""

from datetime import date, timedelta

from mediflow.config import DEPARTURE_HOUR, transfer_limits
from mediflow.domain.clock import FixedClock
from mediflow.domain.models import (
    Facility,
    FacilityType,
    ItemForecast,
    Medicine,
    RiskLevel,
    StockBatch,
)
from mediflow.services.redistribution import TransferRequest, propose_transfers


def _fac(fac_id: str, lat: float, lon: float) -> Facility:
    return Facility(
        id=fac_id,
        name=f"Site {fac_id}",
        facility_type=FacilityType.HOSPITAL,
        latitude=lat,
        longitude=lon,
        district="Region",
    )


def _med(med_id: str = "MED-X", lead: int = 10) -> Medicine:
    return Medicine(
        id=med_id,
        name=f"Med {med_id}",
        form="unit",
        unit_value=20.0,
        lead_time_days=lead,
    )


def _fc(
    fac_id: str,
    med_id: str,
    stock: int,
    demand: float,
    as_of: date,
    std: float = 0.2,
) -> ItemForecast:
    days = None if demand <= 0 else stock / demand
    if days is None:
        risk = RiskLevel.LOW
        out = None
    elif days <= 5.0:
        risk = RiskLevel.CRITICAL
        out = as_of + timedelta(days=int(days))
    elif days <= 10.0:
        risk = RiskLevel.HIGH
        out = as_of + timedelta(days=int(days))
    elif days <= 21.0:
        risk = RiskLevel.MEDIUM
        out = as_of + timedelta(days=int(days))
    else:
        risk = RiskLevel.LOW
        out = as_of + timedelta(days=int(days))
    return ItemForecast(
        facility_id=fac_id,
        medicine_id=med_id,
        usable_stock=stock,
        expired_stock=0,
        average_daily_demand=demand,
        history_mean=demand,
        demand_std=std,
        trend_per_day=0.0,
        spike_detected=False,
        days_to_stockout=days,
        stockout_date=out,
        risk=risk,
        confidence=0.9,
        daily_forecast=[demand] * 30,
    )


def test_redistribution_respects_donor_safety_reserve(sim_date: date) -> None:
    """Donor must retain safety stock + lead-time demand after proposed transfer."""
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    fac_a = _fac("FAC-A", 17.40, 78.50)
    fac_b = _fac("FAC-B", 17.55, 78.50)
    med = _med("MED-X", lead=10)
    # Donor B: demand=1.0/day, lead=10, std=0 -> reserve = 10; stock = 18 -> max export = 8.
    batches = [
        StockBatch(
            id="B-A",
            facility_id="FAC-A",
            medicine_id="MED-X",
            batch_number="L-A",
            quantity=2,
            expiry_date=sim_date + timedelta(days=100),
        ),
        StockBatch(
            id="B-B",
            facility_id="FAC-B",
            medicine_id="MED-X",
            batch_number="L-B",
            quantity=18,
            expiry_date=sim_date + timedelta(days=100),
        ),
    ]
    forecasts = {
        ("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", 2, 2.0, sim_date),
        ("FAC-B", "MED-X"): _fc("FAC-B", "MED-X", 18, 1.0, sim_date, std=0.0),
    }
    props = propose_transfers(
        TransferRequest(
            [fac_a, fac_b], [med], batches, forecasts, [], set(), clock, transfer_limits()
        )
    )
    assert len(props) == 1
    assert props[0].quantity <= 8
    assert 0.0 <= props[0].score <= 100.0


def test_redistribution_prefers_earliest_usable_expiring_batch(sim_date: date) -> None:
    """Between two donor lots, the earlier-expiring usable lot is chosen first."""
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    fac_a = _fac("FAC-A", 17.40, 78.50)
    fac_b = _fac("FAC-B", 17.50, 78.50)
    med = _med("MED-X", lead=5)
    batches = [
        StockBatch(
            id="B-A",
            facility_id="FAC-A",
            medicine_id="MED-X",
            batch_number="LA",
            quantity=3,
            expiry_date=sim_date + timedelta(days=100),
        ),
        StockBatch(
            id="B-B-LATE",
            facility_id="FAC-B",
            medicine_id="MED-X",
            batch_number="L-LATE",
            quantity=60,
            expiry_date=sim_date + timedelta(days=300),
        ),
        StockBatch(
            id="B-B-SOON",
            facility_id="FAC-B",
            medicine_id="MED-X",
            batch_number="L-SOON",
            quantity=40,
            expiry_date=sim_date + timedelta(days=45),
        ),
    ]
    forecasts = {
        ("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", 3, 1.5, sim_date),
        ("FAC-B", "MED-X"): _fc("FAC-B", "MED-X", 100, 0.5, sim_date),
    }
    props = propose_transfers(
        TransferRequest(
            [fac_a, fac_b], [med], batches, forecasts, [], set(), clock, transfer_limits()
        )
    )
    assert props[0].batch_id == "B-B-SOON"


def test_redistribution_rejects_batch_beyond_max_distance(sim_date: date) -> None:
    """Facilities farther apart than max_distance_km cannot transfer."""
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    fac_a = _fac("FAC-A", 17.40, 78.50)
    fac_far = _fac("FAC-FAR", 20.00, 80.50)  # > 300 km
    med = _med("MED-X", lead=5)
    batches = [
        StockBatch(
            id="B-A",
            facility_id="FAC-A",
            medicine_id="MED-X",
            batch_number="LA",
            quantity=3,
            expiry_date=sim_date + timedelta(days=100),
        ),
        StockBatch(
            id="B-FAR",
            facility_id="FAC-FAR",
            medicine_id="MED-X",
            batch_number="LF",
            quantity=120,
            expiry_date=sim_date + timedelta(days=100),
        ),
    ]
    forecasts = {
        ("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", 3, 1.5, sim_date),
        ("FAC-FAR", "MED-X"): _fc("FAC-FAR", "MED-X", 120, 0.5, sim_date),
    }
    props = propose_transfers(
        TransferRequest(
            [fac_a, fac_far], [med], batches, forecasts, [], set(), clock, transfer_limits()
        )
    )
    assert props == []


def test_redistribution_requires_arrival_before_stockout_and_usable_shelf_life(
    sim_date: date,
) -> None:
    """Short shelf life at destination or late arrival blocks unsafe proposals."""
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    fac_a = _fac("FAC-A", 17.40, 78.50)
    fac_b = _fac("FAC-B", 17.50, 78.50)
    med = _med("MED-X", lead=5)
    batches = [
        StockBatch(
            id="B-A",
            facility_id="FAC-A",
            medicine_id="MED-X",
            batch_number="LA",
            quantity=4,
            expiry_date=sim_date + timedelta(days=100),
        ),
        StockBatch(
            id="B-B-EXPIRING",
            facility_id="FAC-B",
            medicine_id="MED-X",
            batch_number="LB",
            quantity=50,
            expiry_date=sim_date + timedelta(days=1),
        ),
    ]
    forecasts = {
        ("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", 4, 1.0, sim_date),
        ("FAC-B", "MED-X"): _fc("FAC-B", "MED-X", 50, 0.2, sim_date),
    }
    props = propose_transfers(
        TransferRequest(
            [fac_a, fac_b], [med], batches, forecasts, [], set(), clock, transfer_limits()
        )
    )
    assert props == []


def test_redistribution_respects_vehicle_capacity_and_no_double_allocation(
    sim_date: date,
) -> None:
    """Each trip is capped at vehicle_capacity and donor pool cannot be double allocated."""
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    limits = transfer_limits()
    fac_a = _fac("FAC-A", 17.40, 78.50)
    fac_c = _fac("FAC-C", 17.42, 78.52)
    fac_b = _fac("FAC-B", 17.45, 78.50)
    med = _med("MED-X", lead=5)
    batches = [
        StockBatch(
            id="B-A",
            facility_id="FAC-A",
            medicine_id="MED-X",
            batch_number="LA",
            quantity=5,
            expiry_date=sim_date + timedelta(days=300),
        ),
        StockBatch(
            id="B-C",
            facility_id="FAC-C",
            medicine_id="MED-X",
            batch_number="LC",
            quantity=8,
            expiry_date=sim_date + timedelta(days=300),
        ),
        StockBatch(
            id="B-B",
            facility_id="FAC-B",
            medicine_id="MED-X",
            batch_number="LB",
            quantity=120,
            expiry_date=sim_date + timedelta(days=300),
        ),
    ]
    forecasts = {
        ("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", 5, 8.0, sim_date),
        ("FAC-C", "MED-X"): _fc("FAC-C", "MED-X", 8, 8.0, sim_date),
        ("FAC-B", "MED-X"): _fc("FAC-B", "MED-X", 120, 1.0, sim_date, std=0.0),
    }
    props = propose_transfers(
        TransferRequest([fac_a, fac_c, fac_b], [med], batches, forecasts, [], set(), clock, limits)
    )
    assert all(p.quantity <= limits.vehicle_capacity for p in props)
    total_allocated = sum(p.quantity for p in props if p.donor_facility_id == "FAC-B")
    assert total_allocated <= 115  # 120 - 5 reserve


def test_redistribution_allows_facility_as_both_donor_and_receiver_across_medicines(
    sim_date: date,
) -> None:
    """A facility short on MED-X and long on MED-Y can both receive X and donate Y."""
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    fac_a = _fac("FAC-A", 17.40, 78.50)
    fac_b = _fac("FAC-B", 17.50, 78.50)
    med_x = _med("MED-X", lead=5)
    med_y = _med("MED-Y", lead=5)
    batches = [
        StockBatch(
            id="BAX",
            facility_id="FAC-A",
            medicine_id="MED-X",
            batch_number="LAX",
            quantity=3,
            expiry_date=sim_date + timedelta(days=200),
        ),
        StockBatch(
            id="BBX",
            facility_id="FAC-B",
            medicine_id="MED-X",
            batch_number="LBX",
            quantity=80,
            expiry_date=sim_date + timedelta(days=200),
        ),
        StockBatch(
            id="BAY",
            facility_id="FAC-A",
            medicine_id="MED-Y",
            batch_number="LAY",
            quantity=80,
            expiry_date=sim_date + timedelta(days=200),
        ),
        StockBatch(
            id="BBY",
            facility_id="FAC-B",
            medicine_id="MED-Y",
            batch_number="LBY",
            quantity=3,
            expiry_date=sim_date + timedelta(days=200),
        ),
    ]
    forecasts = {
        ("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", 3, 1.5, sim_date),
        ("FAC-B", "MED-X"): _fc("FAC-B", "MED-X", 80, 0.5, sim_date),
        ("FAC-A", "MED-Y"): _fc("FAC-A", "MED-Y", 80, 0.5, sim_date),
        ("FAC-B", "MED-Y"): _fc("FAC-B", "MED-Y", 3, 1.5, sim_date),
    }
    props = propose_transfers(
        TransferRequest(
            [fac_a, fac_b], [med_x, med_y], batches, forecasts, [], set(), clock, transfer_limits()
        )
    )
    receivers = {(p.receiver_facility_id, p.medicine_id) for p in props}
    donors = {(p.donor_facility_id, p.medicine_id) for p in props}
    assert ("FAC-A", "MED-X") in receivers
    assert ("FAC-A", "MED-Y") in donors


def test_redistribution_skips_rejected_pair_keys(sim_date: date) -> None:
    """Pairs present in rejected_pairs are suppressed from future proposals."""
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    fac_a = _fac("FAC-A", 17.40, 78.50)
    fac_b = _fac("FAC-B", 17.50, 78.50)
    med = _med("MED-X", lead=5)
    batches = [
        StockBatch(
            id="B-A",
            facility_id="FAC-A",
            medicine_id="MED-X",
            batch_number="LA",
            quantity=2,
            expiry_date=sim_date + timedelta(days=100),
        ),
        StockBatch(
            id="B-B",
            facility_id="FAC-B",
            medicine_id="MED-X",
            batch_number="LB",
            quantity=80,
            expiry_date=sim_date + timedelta(days=100),
        ),
    ]
    forecasts = {
        ("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", 2, 1.5, sim_date),
        ("FAC-B", "MED-X"): _fc("FAC-B", "MED-X", 80, 0.5, sim_date),
    }
    first = propose_transfers(
        TransferRequest(
            [fac_a, fac_b], [med], batches, forecasts, [], set(), clock, transfer_limits()
        )
    )
    assert len(first) == 1
    suppressed = propose_transfers(
        TransferRequest(
            [fac_a, fac_b],
            [med],
            batches,
            forecasts,
            [],
            {first[0].pair_key},
            clock,
            transfer_limits(),
        )
    )
    assert suppressed == []


def test_redistribution_rejecting_one_batch_suppresses_entire_lane(sim_date: date) -> None:
    """Rejection key omits batch_id so a second batch on the same lane is also suppressed."""
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    fac_a = _fac("FAC-A", 17.40, 78.50)
    fac_b = _fac("FAC-B", 17.50, 78.50)
    med = _med("MED-X", lead=5)
    batches = [
        StockBatch(
            id="B-A",
            facility_id="FAC-A",
            medicine_id="MED-X",
            batch_number="LA",
            quantity=2,
            expiry_date=sim_date + timedelta(days=100),
        ),
        StockBatch(
            id="B-B-1",
            facility_id="FAC-B",
            medicine_id="MED-X",
            batch_number="LB1",
            quantity=50,
            expiry_date=sim_date + timedelta(days=40),
        ),
        StockBatch(
            id="B-B-2",
            facility_id="FAC-B",
            medicine_id="MED-X",
            batch_number="LB2",
            quantity=50,
            expiry_date=sim_date + timedelta(days=200),
        ),
    ]
    forecasts = {
        ("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", 2, 1.5, sim_date),
        ("FAC-B", "MED-X"): _fc("FAC-B", "MED-X", 100, 0.5, sim_date),
    }
    first = propose_transfers(
        TransferRequest(
            [fac_a, fac_b], [med], batches, forecasts, [], set(), clock, transfer_limits()
        )
    )
    assert len(first) == 1
    assert first[0].batch_id == "B-B-1"
    assert first[0].pair_key == "MED-X:FAC-B->FAC-A"

    after_reject = propose_transfers(
        TransferRequest(
            [fac_a, fac_b],
            [med],
            batches,
            forecasts,
            [],
            {first[0].pair_key},
            clock,
            transfer_limits(),
        )
    )
    assert after_reject == []


def test_redistribution_allows_same_day_emergency_when_zero_stock(sim_date: date) -> None:
    """Zero usable stock permits same-day emergency transfer; non-zero keeps strict rule."""
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    fac_a = _fac("FAC-A", 17.40, 78.50)
    fac_b = _fac("FAC-B", 17.50, 78.50)
    med = _med("MED-X", lead=5)
    batches = [
        StockBatch(
            id="B-B",
            facility_id="FAC-B",
            medicine_id="MED-X",
            batch_number="LB",
            quantity=80,
            expiry_date=sim_date + timedelta(days=120),
        ),
    ]
    forecasts = {
        ("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", 0, 2.0, sim_date),
        ("FAC-B", "MED-X"): _fc("FAC-B", "MED-X", 80, 0.5, sim_date),
    }
    props = propose_transfers(
        TransferRequest(
            [fac_a, fac_b], [med], batches, forecasts, [], set(), clock, transfer_limits()
        )
    )
    assert len(props) == 1
    assert props[0].is_emergency is True
    assert props[0].arrival_date == sim_date
    assert "[EMERGENCY]" in props[0].rationale

    # Non-zero stock where transit takes >1 day (next-day arrival >= stockout_date) stays blocked.
    fac_far_day = _fac("FAC-C", 18.45, 78.50)
    # ~117 km -> 2.6h (same day); 1 unit at 2/day -> stockout_date == sim_date.
    # Non-zero stock enforces strict arrival < stockout_date, so it stays blocked.
    forecasts_half = {
        ("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", 1, 2.0, sim_date),
        ("FAC-C", "MED-X"): _fc("FAC-C", "MED-X", 80, 0.5, sim_date),
    }
    batches_c = [
        StockBatch(
            id="B-C",
            facility_id="FAC-C",
            medicine_id="MED-X",
            batch_number="LC",
            quantity=80,
            expiry_date=sim_date + timedelta(days=120),
        )
    ]
    blocked = propose_transfers(
        TransferRequest(
            [fac_a, fac_far_day],
            [med],
            batches_c,
            forecasts_half,
            [],
            set(),
            clock,
            transfer_limits(),
        )
    )
    assert blocked == []


def test_redistribution_enforces_cold_chain_capability_on_both_ends(sim_date: date) -> None:
    """Cold-chain medicines only move when both donor and receiver support 2-8C storage."""
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    cold_med = Medicine(
        id="MED-INSU",
        name="Soluble insulin",
        form="vial",
        unit_value=120.0,
        lead_time_days=10,
        cold_chain_required=True,
    )
    batches = [
        StockBatch(
            id="B-A",
            facility_id="FAC-A",
            medicine_id="MED-INSU",
            batch_number="LA",
            quantity=2,
            expiry_date=sim_date + timedelta(days=120),
        ),
        StockBatch(
            id="B-B",
            facility_id="FAC-B",
            medicine_id="MED-INSU",
            batch_number="LB",
            quantity=80,
            expiry_date=sim_date + timedelta(days=120),
        ),
    ]
    forecasts = {
        ("FAC-A", "MED-INSU"): _fc("FAC-A", "MED-INSU", 2, 1.5, sim_date),
        ("FAC-B", "MED-INSU"): _fc("FAC-B", "MED-INSU", 80, 0.5, sim_date),
    }

    cap_a = _fac("FAC-A", 17.40, 78.50)
    cap_b = _fac("FAC-B", 17.50, 78.50)
    allowed = propose_transfers(
        TransferRequest(
            [cap_a, cap_b], [cold_med], batches, forecasts, [], set(), clock, transfer_limits()
        )
    )
    assert len(allowed) == 1

    nocold_a = cap_a.model_copy(update={"cold_chain_capable": False})
    blocked_rx = propose_transfers(
        TransferRequest(
            [nocold_a, cap_b],
            [cold_med],
            batches,
            forecasts,
            [],
            set(),
            clock,
            transfer_limits(),
        )
    )
    assert blocked_rx == []

    nocold_b = cap_b.model_copy(update={"cold_chain_capable": False})
    blocked_tx = propose_transfers(
        TransferRequest(
            [cap_a, nocold_b],
            [cold_med],
            batches,
            forecasts,
            [],
            set(),
            clock,
            transfer_limits(),
        )
    )
    assert blocked_tx == []
