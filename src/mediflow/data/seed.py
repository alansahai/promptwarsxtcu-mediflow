"""Deterministic network: the brief's three-site scenario plus a fixed-seed region.

Opening usable stock for the demo medicines is exactly the brief:

- Medicine X: A=5, B=100, C=20
- Medicine Y: A=80, B=10, C=15
- Medicine Z: A=20, B=15, C=120

One extra expired batch of Medicine Y at Facility A is added on top of the 80
so expiry exclusion can be seen without changing those usable balances.
"""

import math
import random
from dataclasses import dataclass
from datetime import date, timedelta

from mediflow.config import (
    DEMO_BATCHES,
    DEMO_DEMAND,
    DEMO_FACILITIES,
    DEMO_INBOUND,
    DEMO_MEDICINES,
    ESSENTIAL_MEDICINES,
    FACILITY_ID_PATTERN,
    GENERATED_DEMAND_MAX,
    GENERATED_DEMAND_MIN,
    GENERATED_EXPIRED_CHANCE,
    GENERATED_EXPIRED_OFFSET_DAYS,
    GENERATED_EXPIRY_MAX_DAYS,
    GENERATED_EXPIRY_MIN_DAYS,
    GENERATED_FACILITIES,
    GENERATED_FACILITY_COUNT,
    GENERATED_NOISE_MAX,
    GENERATED_NOISE_MIN,
    GENERATED_SEASON_AMPLITUDE,
    GENERATED_STOCK_MAX,
    GENERATED_STOCK_MIN,
    HISTORY_DAYS,
    HUB_LATITUDE,
    HUB_LONGITUDE,
    LATITUDE_SPREAD,
    LONGITUDE_SPREAD,
    OVERRIDE_HIGH_DAILY,
    OVERRIDE_LOW_STOCK,
    OVERRIDE_NEAR_EXPIRY_DAYS,
    OVERRIDE_NEAR_EXPIRY_QTY,
    OVERRIDE_SPARSE_DAYS,
    RANDOM_SEED,
    FacilitySpec,
)
from mediflow.domain.models import (
    ConsumptionRecord,
    Facility,
    FacilityType,
    InboundOrder,
    InboundSource,
    Medicine,
    StockBatch,
)

DEMO_MEDICINE_IDS = frozenset({"MED-X", "MED-Y", "MED-Z"})
_SPARSE_FACILITY = "FAC-06"
_SPARSE_MEDICINE = "MED-ADRN"
_ZERO_FACILITY = "FAC-11"
_ZERO_MEDICINE = "MED-ARTA"
_SHORTAGE_FACILITY = "FAC-04"
_SHORTAGE_MEDICINE = "MED-INSU"
_EXPIRY_FACILITY = "FAC-05"
_EXPIRY_MEDICINE = "MED-OXYT"


@dataclass(frozen=True, slots=True)
class SeedBundle:
    """Everything the repository needs to open the simulated network.

    Args:
        facilities: Demo sites followed by the generated network.
        medicines: Demo medicines followed by essential medicines.
        batches: Opening lots, including already-expired stock.
        consumption: Non-zero daily consumption rows.
        inbound: Purchase orders already in transit.
    """

    facilities: tuple[Facility, ...]
    medicines: tuple[Medicine, ...]
    batches: tuple[StockBatch, ...]
    consumption: tuple[ConsumptionRecord, ...]
    inbound: tuple[InboundOrder, ...]


def build_seed(as_of: date) -> SeedBundle:
    """Build the full simulated network relative to a simulation date.

    Args:
        as_of: Date treated as today. History is the 90 days before it.

    Returns:
        An immutable snapshot the repository copies into mutable storage.

    Raises:
        ValueError: If the generated-facility table does not match its count.
    """
    if len(GENERATED_FACILITIES) != GENERATED_FACILITY_COUNT:
        raise ValueError("Generated facility table does not match the configured count.")
    _ = FACILITY_ID_PATTERN
    rng = random.Random(RANDOM_SEED)
    facilities = (*_demo_facilities(), *_placed_facilities(rng))
    medicines = _medicines()
    dates = _history_dates(as_of)
    batches = _demo_batches(as_of)
    consumption = _demo_consumption(dates)
    _add_essential(facilities, dates, as_of, rng, batches, consumption)
    _apply_story_overrides(as_of, dates, batches, consumption)
    return SeedBundle(
        facilities=facilities,
        medicines=medicines,
        batches=tuple(batches),
        consumption=tuple(consumption),
        inbound=tuple(_inbound(as_of)),
    )


def _history_dates(as_of: date) -> list[date]:
    """Return the history window ending the day before `as_of`.

    Args:
        as_of: Simulation date.

    Returns:
        `HISTORY_DAYS` dates, oldest first.
    """
    start = as_of - timedelta(days=HISTORY_DAYS)
    return [start + timedelta(days=offset) for offset in range(HISTORY_DAYS)]


def _medicines() -> tuple[Medicine, ...]:
    """Return demo medicines and then the essential catalogue.

    Returns:
        Medicines in display order.
    """
    return tuple(
        Medicine(
            id=spec.id,
            name=spec.name,
            form=spec.form,
            unit_value=spec.unit_value,
            lead_time_days=spec.lead_time_days,
        )
        for spec in (*DEMO_MEDICINES, *ESSENTIAL_MEDICINES)
    )


def _demo_facilities() -> tuple[Facility, ...]:
    """Return the three facilities named in the brief, with fixed coordinates.

    Returns:
        Facilities A, B, and C.
    """
    return tuple(_facility(spec) for spec in DEMO_FACILITIES)


def _placed_facilities(rng: random.Random) -> tuple[Facility, ...]:
    """Place the generated facilities around the regional hub.

    Args:
        rng: Seeded generator shared with the rest of the build.

    Returns:
        Eight facilities with reproducible coordinates.
    """
    placed: list[Facility] = []
    for spec in GENERATED_FACILITIES:
        latitude = HUB_LATITUDE + rng.uniform(-LATITUDE_SPREAD, LATITUDE_SPREAD)
        longitude = HUB_LONGITUDE + rng.uniform(-LONGITUDE_SPREAD, LONGITUDE_SPREAD)
        placed.append(_facility(spec, latitude, longitude))
    return tuple(placed)


def _facility(
    spec: FacilitySpec, latitude: float | None = None, longitude: float | None = None
) -> Facility:
    """Convert a facility spec into a domain facility.

    Args:
        spec: A `FacilitySpec` definition.
        latitude: Override latitude. Uses the spec when omitted.
        longitude: Override longitude. Uses the spec when omitted.

    Returns:
        A validated facility.
    """
    return Facility(
        id=spec.id,
        name=spec.name,
        facility_type=FacilityType(spec.facility_type),
        latitude=spec.latitude if latitude is None else latitude,
        longitude=spec.longitude if longitude is None else longitude,
        district=spec.district,
    )


def _demo_batches(as_of: date) -> list[StockBatch]:
    """Build opening batches for the three demo medicines across A, B, and C.

    Args:
        as_of: Simulation date used to resolve expiry offsets.

    Returns:
        List of demo stock batches.
    """
    batches: list[StockBatch] = []
    for spec in DEMO_BATCHES:
        med_code = spec.medicine_id.removeprefix("MED-")
        fac_code = spec.facility_id.removeprefix("FAC-")
        batches.append(
            StockBatch(
                id=f"B-{spec.facility_id}-{spec.medicine_id}-{spec.suffix}",
                facility_id=spec.facility_id,
                medicine_id=spec.medicine_id,
                batch_number=f"LOT-{med_code}-{fac_code}-{spec.suffix}",
                quantity=spec.quantity,
                expiry_date=as_of + timedelta(days=spec.expiry_offset_days),
            )
        )
    return batches


def _demo_consumption(dates: list[date]) -> list[ConsumptionRecord]:
    """Build repeating daily consumption history for the demo pairs.

    Args:
        dates: Ordered history calendar days.

    Returns:
        Non-zero consumption records.
    """
    records: list[ConsumptionRecord] = []
    for (facility_id, medicine_id), pattern in DEMO_DEMAND.items():
        period = len(pattern)
        for idx, day in enumerate(dates):
            qty = pattern[idx % period]
            if qty > 0:
                records.append(
                    ConsumptionRecord(
                        facility_id=facility_id,
                        medicine_id=medicine_id,
                        day=day,
                        quantity=qty,
                    )
                )
    return records


def _add_essential(
    facilities: tuple[Facility, ...],
    dates: list[date],
    as_of: date,
    rng: random.Random,
    batches: list[StockBatch],
    consumption: list[ConsumptionRecord],
) -> None:
    """Populate seeded stock and 90-day consumption for essential medicines.

    Args:
        facilities: All facilities in the network.
        dates: Ordered 90-day history dates.
        as_of: Simulation date.
        rng: Seeded random generator.
        batches: Mutable list to append generated batches into.
        consumption: Mutable list to append generated consumption into.
    """
    for fac in facilities:
        for med in ESSENTIAL_MEDICINES:
            _seed_essential_batches(fac.id, med.id, as_of, rng, batches)
            _seed_essential_demand(fac.id, med.id, dates, rng, consumption)


def _seed_essential_batches(
    facility_id: str,
    medicine_id: str,
    as_of: date,
    rng: random.Random,
    batches: list[StockBatch],
) -> None:
    """Create 1 or 2 usable lots (and rare expired lot) for an essential pair."""
    total_qty = rng.randint(GENERATED_STOCK_MIN, GENERATED_STOCK_MAX)
    first_qty = total_qty // 2 if total_qty >= 20 else total_qty
    second_qty = total_qty - first_qty
    med_code = medicine_id.removeprefix("MED-")
    fac_code = facility_id.removeprefix("FAC-")

    expiry_1 = as_of + timedelta(days=rng.randint(GENERATED_EXPIRY_MIN_DAYS, 180))
    batches.append(
        StockBatch(
            id=f"B-{facility_id}-{medicine_id}-1",
            facility_id=facility_id,
            medicine_id=medicine_id,
            batch_number=f"LOT-{med_code}-{fac_code}-1",
            quantity=first_qty,
            expiry_date=expiry_1,
        )
    )
    if second_qty > 0:
        expiry_2 = as_of + timedelta(days=rng.randint(181, GENERATED_EXPIRY_MAX_DAYS))
        batches.append(
            StockBatch(
                id=f"B-{facility_id}-{medicine_id}-2",
                facility_id=facility_id,
                medicine_id=medicine_id,
                batch_number=f"LOT-{med_code}-{fac_code}-2",
                quantity=second_qty,
                expiry_date=expiry_2,
            )
        )
    if rng.random() < GENERATED_EXPIRED_CHANCE:
        batches.append(
            StockBatch(
                id=f"B-{facility_id}-{medicine_id}-E",
                facility_id=facility_id,
                medicine_id=medicine_id,
                batch_number=f"LOT-{med_code}-{fac_code}-E",
                quantity=rng.randint(2, 8),
                expiry_date=as_of + timedelta(days=GENERATED_EXPIRED_OFFSET_DAYS),
            )
        )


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
                    facility_id=facility_id,
                    medicine_id=medicine_id,
                    day=day,
                    quantity=qty,
                )
            )


def _apply_story_overrides(
    as_of: date,
    dates: list[date],
    batches: list[StockBatch],
    consumption: list[ConsumptionRecord],
) -> None:
    """Inject edge-case stories (shortage, near-expiry, sparse history, zero demand)."""
    _replace_pair_batches(
        batches,
        _SHORTAGE_FACILITY,
        _SHORTAGE_MEDICINE,
        [
            StockBatch(
                id=f"B-{_SHORTAGE_FACILITY}-{_SHORTAGE_MEDICINE}-OVR",
                facility_id=_SHORTAGE_FACILITY,
                medicine_id=_SHORTAGE_MEDICINE,
                batch_number="LOT-INSU-04-OVR",
                quantity=OVERRIDE_LOW_STOCK,
                expiry_date=as_of + timedelta(days=120),
            )
        ],
    )
    _replace_pair_consumption(
        consumption,
        _SHORTAGE_FACILITY,
        _SHORTAGE_MEDICINE,
        [
            ConsumptionRecord(
                facility_id=_SHORTAGE_FACILITY,
                medicine_id=_SHORTAGE_MEDICINE,
                day=day,
                quantity=OVERRIDE_HIGH_DAILY,
            )
            for day in dates
        ],
    )

    batches.append(
        StockBatch(
            id=f"B-{_EXPIRY_FACILITY}-{_EXPIRY_MEDICINE}-EXP",
            facility_id=_EXPIRY_FACILITY,
            medicine_id=_EXPIRY_MEDICINE,
            batch_number="LOT-OXYT-05-EXP",
            quantity=OVERRIDE_NEAR_EXPIRY_QTY,
            expiry_date=as_of + timedelta(days=OVERRIDE_NEAR_EXPIRY_DAYS),
        )
    )

    sparse_cutoff = dates[-OVERRIDE_SPARSE_DAYS]
    kept_sparse = [
        row
        for row in consumption
        if row.facility_id == _SPARSE_FACILITY
        and row.medicine_id == _SPARSE_MEDICINE
        and row.day >= sparse_cutoff
    ]
    _replace_pair_consumption(consumption, _SPARSE_FACILITY, _SPARSE_MEDICINE, kept_sparse)
    _replace_pair_consumption(consumption, _ZERO_FACILITY, _ZERO_MEDICINE, [])


def _replace_pair_batches(
    batches: list[StockBatch],
    facility_id: str,
    medicine_id: str,
    replacement: list[StockBatch],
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


def _inbound(as_of: date) -> list[InboundOrder]:
    """Convert seeded inbound specs into domain inbound orders."""
    return [
        InboundOrder(
            id=spec.id,
            facility_id=spec.facility_id,
            medicine_id=spec.medicine_id,
            quantity=spec.quantity,
            eta=as_of + timedelta(days=spec.eta_offset_days),
            source=InboundSource.PURCHASE,
        )
        for spec in DEMO_INBOUND
    ]
