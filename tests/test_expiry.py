"""Unit tests for FEFO expiry intelligence."""

from datetime import date, timedelta

from mediflow.config import expiry_params, transfer_limits
from mediflow.domain.models import (
    ExpiryAction,
    Facility,
    FacilityType,
    ItemForecast,
    RiskLevel,
    StockBatch,
)
from mediflow.services.expiry import ExpiryRequest, assess_expiry


def _fac(fac_id: str, lat: float = 17.40, lon: float = 78.50) -> Facility:
    return Facility(
        id=fac_id,
        name=f"Facility {fac_id}",
        facility_type=FacilityType.HOSPITAL,
        latitude=lat,
        longitude=lon,
        district="Central",
    )


def _fc(
    fac_id: str,
    med_id: str,
    stock: int,
    demand: float,
    risk: RiskLevel = RiskLevel.LOW,
) -> ItemForecast:
    days = None if demand <= 0 else stock / demand
    return ItemForecast(
        facility_id=fac_id,
        medicine_id=med_id,
        usable_stock=stock,
        expired_stock=0,
        average_daily_demand=demand,
        history_mean=demand,
        demand_std=0.2,
        trend_per_day=0.0,
        spike_detected=False,
        days_to_stockout=days,
        stockout_date=None,
        risk=risk,
        confidence=0.85,
        daily_forecast=[demand] * 30,
    )


def test_expiry_consumes_fefo_within_window_recommends_use_first(sim_date: date) -> None:
    """A near-expiry batch fully consumed by local demand is marked FEFO."""
    fac = _fac("FAC-A")
    batch = StockBatch(
        id="B-1",
        facility_id="FAC-A",
        medicine_id="MED-X",
        batch_number="LOT-1",
        quantity=30,
        expiry_date=sim_date + timedelta(days=40),
    )
    forecasts = {("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", 30, 1.0)}
    result = assess_expiry(
        ExpiryRequest([fac], [batch], forecasts, sim_date, expiry_params(), transfer_limits())
    )
    assert len(result) == 1
    assert result[0].at_risk_quantity == 0
    assert result[0].projected_consumption == 30
    assert result[0].action == ExpiryAction.USE_FIRST


def test_expiry_recommends_transfer_when_nearby_facility_has_higher_demand(
    sim_date: date,
) -> None:
    """Surplus near-expiry stock with a nearby higher-demand peer recommends TRANSFER."""
    fac_b = _fac("FAC-B", 17.70, 78.50)
    fac_a = _fac("FAC-A", 17.40, 78.50)
    batch = StockBatch(
        id="B-1",
        facility_id="FAC-B",
        medicine_id="MED-X",
        batch_number="LOT-1",
        quantity=40,
        expiry_date=sim_date + timedelta(days=30),
    )
    forecasts = {
        ("FAC-B", "MED-X"): _fc("FAC-B", "MED-X", 40, 0.5, RiskLevel.LOW),
        ("FAC-A", "MED-X"): _fc("FAC-A", "MED-X", 4, 2.0, RiskLevel.CRITICAL),
    }
    result = assess_expiry(
        ExpiryRequest(
            [fac_b, fac_a], [batch], forecasts, sim_date, expiry_params(), transfer_limits()
        )
    )
    assert result[0].at_risk_quantity == 24
    assert result[0].action == ExpiryAction.TRANSFER


def test_expiry_recommends_discount_or_return_when_no_transfer_target(sim_date: date) -> None:
    """Unusable at-risk stock with no nearby higher-demand peer recommends DISCOUNT_OR_RETURN."""
    fac_b = _fac("FAC-B", 17.70, 78.50)
    fac_far = _fac("FAC-FAR", 22.00, 82.00)
    batch = StockBatch(
        id="B-1",
        facility_id="FAC-B",
        medicine_id="MED-X",
        batch_number="LOT-1",
        quantity=40,
        expiry_date=sim_date + timedelta(days=20),
    )
    forecasts = {
        ("FAC-B", "MED-X"): _fc("FAC-B", "MED-X", 40, 0.5, RiskLevel.LOW),
        ("FAC-FAR", "MED-X"): _fc("FAC-FAR", "MED-X", 5, 3.0, RiskLevel.CRITICAL),
    }
    result = assess_expiry(
        ExpiryRequest(
            [fac_b, fac_far], [batch], forecasts, sim_date, expiry_params(), transfer_limits()
        )
    )
    assert result[0].at_risk_quantity == 30
    assert result[0].action == ExpiryAction.DISCOUNT_OR_RETURN


def test_expiry_already_expired_batch_has_zero_projected_use(sim_date: date) -> None:
    """Expired stock is flagged in full for return/quarantine."""
    fac = _fac("FAC-A")
    batch = StockBatch(
        id="B-EXP",
        facility_id="FAC-A",
        medicine_id="MED-Y",
        batch_number="LOT-E",
        quantity=12,
        expiry_date=sim_date - timedelta(days=3),
    )
    forecasts = {("FAC-A", "MED-Y"): _fc("FAC-A", "MED-Y", 0, 2.0)}
    result = assess_expiry(
        ExpiryRequest([fac], [batch], forecasts, sim_date, expiry_params(), transfer_limits())
    )
    assert result[0].days_to_expiry == -3
    assert result[0].projected_consumption == 0
    assert result[0].at_risk_quantity == 12
    assert result[0].action == ExpiryAction.DISCOUNT_OR_RETURN
