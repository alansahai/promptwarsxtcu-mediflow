"""Unit tests for transfer-aware procurement planning."""

from datetime import date, timedelta

from mediflow.config import DEPARTURE_HOUR, procurement_params
from mediflow.domain.clock import FixedClock
from mediflow.domain.models import (
    Facility,
    FacilityType,
    InboundOrder,
    InboundSource,
    ItemForecast,
    Medicine,
    RiskLevel,
    TransferProposal,
    TransferStatus,
    Urgency,
)
from mediflow.services.procurement import ProcurementRequest, plan_procurement


def _fac(fac_id: str) -> Facility:
    return Facility(
        id=fac_id,
        name=fac_id,
        facility_type=FacilityType.PHC,
        latitude=17.4,
        longitude=78.5,
        district="Central",
    )


def _med(med_id: str = "MED-X", lead: int = 10) -> Medicine:
    return Medicine(
        id=med_id,
        name=med_id,
        form="unit",
        unit_value=10.0,
        lead_time_days=lead,
    )


def _fc(fac_id: str, med_id: str, stock: int, demand: float, std: float = 1.0) -> ItemForecast:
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
        days_to_stockout=None if demand <= 0 else stock / demand,
        stockout_date=None,
        risk=RiskLevel.CRITICAL if demand > 0 and stock / demand <= 5 else RiskLevel.LOW,
        confidence=0.9,
        daily_forecast=[demand] * 30,
    )


def test_procurement_reorder_point_and_no_double_counting(sim_date: date) -> None:
    """Pending transfer and in-transit purchase orders reduce or satisfy order quantity."""
    clock = FixedClock(sim_date, DEPARTURE_HOUR)
    fac = _fac("FAC-A")
    med = _med("MED-X", lead=10)
    forecasts = {("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", stock=5, demand=2.0, std=0.5)}
    proposal = TransferProposal(
        id="PROP-X-B-A-1-1",
        medicine_id="MED-X",
        donor_facility_id="FAC-B",
        receiver_facility_id="FAC-A",
        batch_id="B-1",
        batch_number="L-1",
        quantity=25,
        distance_km=20.0,
        transit_hours=1.5,
        arrival_date=sim_date,
        expiry_date=sim_date + timedelta(days=90),
        score=85.0,
        status=TransferStatus.PENDING_APPROVAL,
        rationale="Bridge stock",
        pair_key="k",
        created_at=clock.now(),
    )
    inbound = [
        InboundOrder(
            id="PO-1",
            facility_id="FAC-A",
            medicine_id="MED-X",
            quantity=30,
            eta=sim_date + timedelta(days=2),
            source=InboundSource.PURCHASE,
        )
    ]
    # Net position = 5 + 25 + 30 = 60 > reorder_point (~22.6) -> no duplicate order!
    recs = plan_procurement(
        ProcurementRequest(
            [fac], [med], forecasts, [proposal], inbound, sim_date, procurement_params()
        )
    )
    assert recs == []


def test_procurement_recommends_immediate_order_when_no_donor_exists(sim_date: date) -> None:
    """With no inbound transfer or order, critical stock raises IMMEDIATE order."""
    fac = _fac("FAC-A")
    med = _med("MED-X", lead=10)
    forecasts = {("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", stock=4, demand=2.0, std=0.5)}
    recs = plan_procurement(
        ProcurementRequest([fac], [med], forecasts, [], [], sim_date, procurement_params())
    )
    assert len(recs) == 1
    assert recs[0].urgency == Urgency.IMMEDIATE
    assert recs[0].order_by == sim_date
    assert recs[0].order_quantity >= 50
    assert recs[0].net_position == 4.0


def test_procurement_skips_zero_demand_items(sim_date: date) -> None:
    """Zero-demand pairs must not trigger purchase recommendations."""
    fac = _fac("FAC-A")
    med = _med("MED-X", lead=10)
    forecasts = {("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", stock=0, demand=0.0, std=0.0)}
    recs = plan_procurement(
        ProcurementRequest([fac], [med], forecasts, [], [], sim_date, procurement_params())
    )
    assert recs == []


def test_procurement_assigns_soon_and_planned_urgencies(sim_date: date) -> None:
    """Slack above lead time maps to SOON within margin and PLANNED beyond."""
    fac_soon = _fac("FAC-A")
    fac_plan = _fac("FAC-B")
    med = _med("MED-X", lead=5)
    # Lead=5, demand=2, std=4 -> ROP~24.8; net=18 -> slack=4d (SOON).
    # Lead=10, demand=1, std=12 -> ROP~72.6; net=26 -> slack=16d (PLANNED).
    med_long = _med("MED-Y", lead=10)
    forecasts = {
        ("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", stock=18, demand=2.0, std=4.0),
        ("FAC-B", "MED-Y"): _fc("FAC-B", "MED-Y", stock=26, demand=1.0, std=12.0),
    }
    recs = plan_procurement(
        ProcurementRequest(
            [fac_soon, fac_plan],
            [med, med_long],
            forecasts,
            [],
            [],
            sim_date,
            procurement_params(),
        )
    )
    by_key = {(r.facility_id, r.medicine_id): r for r in recs}
    assert by_key[("FAC-A", "MED-X")].urgency == Urgency.SOON
    assert by_key[("FAC-B", "MED-Y")].urgency == Urgency.PLANNED
