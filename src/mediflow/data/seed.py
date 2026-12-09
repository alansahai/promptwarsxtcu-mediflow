"""Deterministic network: the brief's three-site scenario plus a fixed-seed region."""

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
    GENERATED_FACILITIES,
    GENERATED_FACILITY_COUNT,
    HISTORY_DAYS,
    HUB_LATITUDE,
    HUB_LONGITUDE,
    LATITUDE_SPREAD,
    LONGITUDE_SPREAD,
    RANDOM_SEED,
    FacilitySpec,
)
from mediflow.data.seed_network import (
    SeedMutableState,
    add_essential_network,
    apply_story_overrides,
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


@dataclass(frozen=True, slots=True)
class SeedBundle:
    """Everything the repository needs to open the simulated network."""

    facilities: tuple[Facility, ...]
    medicines: tuple[Medicine, ...]
    batches: tuple[StockBatch, ...]
    consumption: tuple[ConsumptionRecord, ...]
    inbound: tuple[InboundOrder, ...]


def build_seed(as_of: date) -> SeedBundle:
    """Build the full simulated network relative to `as_of`."""
    if len(GENERATED_FACILITIES) != GENERATED_FACILITY_COUNT:
        raise ValueError("Generated facility table does not match the configured count.")
    rng = random.Random(RANDOM_SEED)
    facilities = (*_demo_facilities(), *_placed_facilities(rng))
    medicines = _medicines()
    dates = _history_dates(as_of)
    batches = _demo_batches(as_of)
    consumption = _demo_consumption(dates)
    state = SeedMutableState(
        as_of=as_of, dates=dates, rng=rng, batches=batches, consumption=consumption
    )
    add_essential_network(facilities, state)
    apply_story_overrides(state)
    return SeedBundle(
        facilities=facilities,
        medicines=medicines,
        batches=tuple(batches),
        consumption=tuple(consumption),
        inbound=tuple(_inbound(as_of)),
    )


def _history_dates(as_of: date) -> list[date]:
    """Return `HISTORY_DAYS` dates ending the day before `as_of`."""
    start = as_of - timedelta(days=HISTORY_DAYS)
    return [start + timedelta(days=offset) for offset in range(HISTORY_DAYS)]


def _medicines() -> tuple[Medicine, ...]:
    """Return demo medicines followed by the essential catalogue."""
    return tuple(
        Medicine(
            id=spec.id,
            name=spec.name,
            form=spec.form,
            unit_value=spec.unit_value,
            lead_time_days=spec.lead_time_days,
            cold_chain_required=spec.cold_chain_required,
        )
        for spec in (*DEMO_MEDICINES, *ESSENTIAL_MEDICINES)
    )


def _demo_facilities() -> tuple[Facility, ...]:
    """Return the three facilities named in the brief."""
    return tuple(_facility(spec) for spec in DEMO_FACILITIES)


def _placed_facilities(rng: random.Random) -> tuple[Facility, ...]:
    """Place the generated facilities around the regional hub."""
    placed: list[Facility] = []
    for spec in GENERATED_FACILITIES:
        latitude = HUB_LATITUDE + rng.uniform(-LATITUDE_SPREAD, LATITUDE_SPREAD)
        longitude = HUB_LONGITUDE + rng.uniform(-LONGITUDE_SPREAD, LONGITUDE_SPREAD)
        placed.append(_facility(spec, latitude, longitude))
    return tuple(placed)


def _facility(
    spec: FacilitySpec, latitude: float | None = None, longitude: float | None = None
) -> Facility:
    """Convert a facility spec into a domain Facility."""
    return Facility(
        id=spec.id,
        name=spec.name,
        facility_type=FacilityType(spec.facility_type),
        latitude=spec.latitude if latitude is None else latitude,
        longitude=spec.longitude if longitude is None else longitude,
        district=spec.district,
        cold_chain_capable=spec.cold_chain_capable,
    )


def _demo_batches(as_of: date) -> list[StockBatch]:
    """Build opening batches for the three demo medicines across A, B, and C."""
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
    """Build repeating daily consumption history for the demo pairs."""
    records: list[ConsumptionRecord] = []
    for (facility_id, medicine_id), pattern in DEMO_DEMAND.items():
        period = len(pattern)
        for idx, day in enumerate(dates):
            qty = pattern[idx % period]
            if qty > 0:
                records.append(
                    ConsumptionRecord(
                        facility_id=facility_id, medicine_id=medicine_id, day=day, quantity=qty
                    )
                )
    return records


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
