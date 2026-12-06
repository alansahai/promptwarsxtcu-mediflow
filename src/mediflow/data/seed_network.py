"""Generated essential-medicine network data and story-override helpers."""

import math
import random
from datetime import date, timedelta

from mediflow.config import (
    ESSENTIAL_MEDICINES,
    GENERATED_DEMAND_MAX,
    GENERATED_DEMAND_MIN,
    GENERATED_EARLY_EXPIRY_MAX_DAYS,
    GENERATED_EXPIRED_CHANCE,
    GENERATED_EXPIRED_MAX_QTY,
    GENERATED_EXPIRED_MIN_QTY,
    GENERATED_EXPIRED_OFFSET_DAYS,
    GENERATED_EXPIRY_MAX_DAYS,
    GENERATED_EXPIRY_MIN_DAYS,
    GENERATED_LATE_EXPIRY_MIN_DAYS,
    GENERATED_NOISE_MAX,
    GENERATED_NOISE_MIN,
    GENERATED_SEASON_AMPLITUDE,
    GENERATED_SPLIT_THRESHOLD,
    GENERATED_STOCK_MAX,
    GENERATED_STOCK_MIN,
    OVERRIDE_HIGH_DAILY,
    OVERRIDE_LOW_STOCK,
    OVERRIDE_NEAR_EXPIRY_DAYS,
    OVERRIDE_NEAR_EXPIRY_QTY,
    OVERRIDE_SHORTAGE_EXPIRY_DAYS,
    OVERRIDE_SPARSE_DAYS,
)
from mediflow.domain.models import ConsumptionRecord, Facility, StockBatch

_SPARSE_FACILITY = "FAC-06"
_SPARSE_MEDICINE = "MED-ADRN"
_ZERO_FACILITY = "FAC-11"
_ZERO_MEDICINE = "MED-ARTA"
_SHORTAGE_FACILITY = "FAC-04"
_SHORTAGE_MEDICINE = "MED-INSU"
_EXPIRY_FACILITY = "FAC-05"
_EXPIRY_MEDICINE = "MED-OXYT"


def add_essential_network(
    facilities: tuple[Facility, ...],
    dates: list[date],
    as_of: date,
    rng: random.Random,
    batches: list[StockBatch],
    consumption: list[ConsumptionRecord],
) -> None:
    """Populate seeded stock and 90-day consumption for essential medicines."""
    for fac in facilities:
        for med in ESSENTIAL_MEDICINES:
            _seed_essential_batches(fac.id, med.id, as_of, rng, batches)
            _seed_essential_demand(fac.id, med.id, dates, rng, consumption)


def _make_batch(
    facility_id: str,
    medicine_id: str,
    suffix: str,
    quantity: int,
    expiry_date: date,
) -> StockBatch:
    """Build a StockBatch with consistent lot numbering."""
    med_code = medicine_id.removeprefix("MED-")
    fac_code = facility_id.removeprefix("FAC-")
    return StockBatch(
        id=f"B-{facility_id}-{medicine_id}-{suffix}",
        facility_id=facility_id,
        medicine_id=medicine_id,
        batch_number=f"LOT-{med_code}-{fac_code}-{suffix}",
        quantity=quantity,
        expiry_date=expiry_date,
    )


def _seed_essential_batches(
    facility_id: str,
    medicine_id: str,
    as_of: date,
    rng: random.Random,
    batches: list[StockBatch],
) -> None:
    """Create 1 or 2 usable lots (and occasional expired lot) for one essential pair."""
    total_qty = rng.randint(GENERATED_STOCK_MIN, GENERATED_STOCK_MAX)
    first_qty = total_qty // 2 if total_qty >= GENERATED_SPLIT_THRESHOLD else total_qty
    second_qty = total_qty - first_qty

    exp_1 = as_of + timedelta(
        days=rng.randint(GENERATED_EXPIRY_MIN_DAYS, GENERATED_EARLY_EXPIRY_MAX_DAYS)
    )
    batches.append(_make_batch(facility_id, medicine_id, "1", first_qty, exp_1))
    if second_qty > 0:
        exp_2 = as_of + timedelta(
            days=rng.randint(GENERATED_LATE_EXPIRY_MIN_DAYS, GENERATED_EXPIRY_MAX_DAYS)
        )
        batches.append(_make_batch(facility_id, medicine_id, "2", second_qty, exp_2))
    if rng.random() < GENERATED_EXPIRED_CHANCE:
        exp_qty = rng.randint(GENERATED_EXPIRED_MIN_QTY, GENERATED_EXPIRED_MAX_QTY)
        exp_past = as_of + timedelta(days=GENERATED_EXPIRED_OFFSET_DAYS)
        batches.append(_make_batch(facility_id, medicine_id, "E", exp_qty, exp_past))


def _seed_essential_demand(
    facility_id: str,
    medicine_id: str,
    dates: list[date],
    rng: random.Random,
    consumption: list[ConsumptionRecord],
) -> None:
    """Generate seasonal + noisy daily demand for one essential pair."""
    base_rate = rng.uniform(GENERATED_DEMAND_MIN, GENERATED_DEMAND_MAX)
    for idx, day in enumerate(dates):
        seasonal = 1.0 + GENERATED_SEASON_AMPLITUDE * math.sin(2.0 * math.pi * idx / 7.0)
        noise = rng.uniform(GENERATED_NOISE_MIN, GENERATED_NOISE_MAX)
        expected = base_rate * seasonal * noise
        whole = int(expected)
        qty = whole + (1 if rng.random() < (expected - whole) else 0)
        if qty > 0:
            consumption.append(
                ConsumptionRecord(
                    facility_id=facility_id, medicine_id=medicine_id, day=day, quantity=qty
                )
            )


def apply_story_overrides(
    as_of: date,
    dates: list[date],
    batches: list[StockBatch],
    consumption: list[ConsumptionRecord],
) -> None:
    """Inject edge-case stories (shortage, near-expiry, sparse history, zero demand)."""
    _inject_critical_shortage(as_of, dates, batches, consumption)
    batches.append(
        _make_batch(
            _EXPIRY_FACILITY,
            _EXPIRY_MEDICINE,
            "EXP",
            OVERRIDE_NEAR_EXPIRY_QTY,
            as_of + timedelta(days=OVERRIDE_NEAR_EXPIRY_DAYS),
        )
    )
    _keep_sparse_history(dates, consumption)
    _replace_pair_consumption(consumption, _ZERO_FACILITY, _ZERO_MEDICINE, [])


def _inject_critical_shortage(
    as_of: date,
    dates: list[date],
    batches: list[StockBatch],
    consumption: list[ConsumptionRecord],
) -> None:
    """Override one generated pair to exhibit a critical insulin shortage."""
    shortage_batch = _make_batch(
        _SHORTAGE_FACILITY,
        _SHORTAGE_MEDICINE,
        "OVR",
        OVERRIDE_LOW_STOCK,
        as_of + timedelta(days=OVERRIDE_SHORTAGE_EXPIRY_DAYS),
    )
    _replace_pair_batches(batches, _SHORTAGE_FACILITY, _SHORTAGE_MEDICINE, [shortage_batch])
    rows = [
        ConsumptionRecord(
            facility_id=_SHORTAGE_FACILITY,
            medicine_id=_SHORTAGE_MEDICINE,
            day=day,
            quantity=OVERRIDE_HIGH_DAILY,
        )
        for day in dates
    ]
    _replace_pair_consumption(consumption, _SHORTAGE_FACILITY, _SHORTAGE_MEDICINE, rows)


def _keep_sparse_history(dates: list[date], consumption: list[ConsumptionRecord]) -> None:
    """Trim consumption history on one pair to simulate a newly stocked SKU."""
    cutoff = dates[-OVERRIDE_SPARSE_DAYS]
    kept = [
        row
        for row in consumption
        if row.facility_id == _SPARSE_FACILITY
        and row.medicine_id == _SPARSE_MEDICINE
        and row.day >= cutoff
    ]
    _replace_pair_consumption(consumption, _SPARSE_FACILITY, _SPARSE_MEDICINE, kept)


def _replace_pair_batches(
    batches: list[StockBatch], facility_id: str, medicine_id: str, replacement: list[StockBatch]
) -> None:
    """Replace all batches for one facility-medicine pair in place."""
    batches[:] = [
        b for b in batches if not (b.facility_id == facility_id and b.medicine_id == medicine_id)
    ]
    batches.extend(replacement)


def _replace_pair_consumption(
    consumption: list[ConsumptionRecord],
    facility_id: str,
    medicine_id: str,
    replacement: list[ConsumptionRecord],
) -> None:
    """Replace all consumption records for one facility-medicine pair in place."""
    consumption[:] = [
        c
        for c in consumption
        if not (c.facility_id == facility_id and c.medicine_id == medicine_id)
    ]
    consumption.extend(replacement)
