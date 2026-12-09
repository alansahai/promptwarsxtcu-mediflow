"""Seed catalogue definitions and deterministic network generator knobs."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class MedicineSpec:
    """Catalogue row used by the seeder."""

    id: str
    name: str
    form: str
    unit_value: float
    lead_time_days: int
    cold_chain_required: bool = False


@dataclass(frozen=True, slots=True)
class FacilitySpec:
    """Fixed or generated facility specification used by the seeder."""

    id: str
    name: str
    facility_type: str
    latitude: float
    longitude: float
    district: str
    cold_chain_capable: bool = True


@dataclass(frozen=True, slots=True)
class BatchSpec:
    """One opening batch in the demo scenario."""

    facility_id: str
    medicine_id: str
    suffix: str
    quantity: int
    expiry_offset_days: int


@dataclass(frozen=True, slots=True)
class InboundSpec:
    """One seeded purchase already on the road."""

    id: str
    facility_id: str
    medicine_id: str
    quantity: int
    eta_offset_days: int


DEMO_MEDICINES: tuple[MedicineSpec, ...] = (
    MedicineSpec("MED-X", "Medicine X", "unit", 25.0, 10),
    MedicineSpec("MED-Y", "Medicine Y", "unit", 40.0, 6),
    MedicineSpec("MED-Z", "Medicine Z", "unit", 18.0, 8),
)

ESSENTIAL_MEDICINES: tuple[MedicineSpec, ...] = (
    MedicineSpec("MED-PARA", "Paracetamol 500mg", "tablet", 2.0, 5),
    MedicineSpec("MED-AMOX", "Amoxicillin 500mg", "capsule", 8.0, 7),
    MedicineSpec("MED-ORS", "ORS (WHO formula)", "sachet", 3.0, 4),
    MedicineSpec("MED-INSU", "Soluble insulin 100 IU/ml", "vial", 120.0, 14, True),
    MedicineSpec("MED-METF", "Metformin 500mg", "tablet", 4.0, 6),
    MedicineSpec("MED-AMLO", "Amlodipine 5mg", "tablet", 5.0, 6),
    MedicineSpec("MED-SALB", "Salbutamol inhaler 100mcg", "inhaler", 35.0, 8),
    MedicineSpec("MED-OXYT", "Oxytocin 10 IU/ml", "ampoule", 15.0, 5, True),
    MedicineSpec("MED-ZINC", "Zinc sulfate 20mg", "tablet", 2.0, 4),
    MedicineSpec("MED-ARTA", "Artemether-lumefantrine", "tablet", 18.0, 10),
    MedicineSpec("MED-CIPR", "Ciprofloxacin 500mg", "tablet", 7.0, 7),
    MedicineSpec("MED-ADRN", "Adrenaline 1mg/ml", "ampoule", 20.0, 3),
)

DEMO_FACILITIES: tuple[FacilitySpec, ...] = (
    FacilitySpec("FAC-A", "Riverside District Hospital", "HOSPITAL", 17.40, 78.50, "Riverside"),
    FacilitySpec("FAC-B", "Market Ward Pharmacy", "PHARMACY", 17.70, 78.50, "Market"),
    FacilitySpec("FAC-C", "Hillside Primary Health Centre", "PHC", 17.40, 79.15, "Hillside"),
)

GENERATED_FACILITIES: tuple[FacilitySpec, ...] = (
    FacilitySpec("FAC-04", "Cedar Hill Hospital", "HOSPITAL", 0.0, 0.0, "Cedar"),
    FacilitySpec("FAC-05", "Lakeside Primary Health Centre", "PHC", 0.0, 0.0, "Lakeside"),
    FacilitySpec("FAC-06", "Old Market Pharmacy", "PHARMACY", 0.0, 0.0, "Market", False),
    FacilitySpec("FAC-07", "North Gate Hospital", "HOSPITAL", 0.0, 0.0, "North Gate"),
    FacilitySpec("FAC-08", "Riverbend Primary Health Centre", "PHC", 0.0, 0.0, "Riverbend"),
    FacilitySpec("FAC-09", "Station Road Pharmacy", "PHARMACY", 0.0, 0.0, "Station", False),
    FacilitySpec("FAC-10", "Westfield Hospital", "HOSPITAL", 0.0, 0.0, "Westfield"),
    FacilitySpec("FAC-11", "Greenbelt Primary Health Centre", "PHC", 0.0, 0.0, "Greenbelt", False),
)

DEMO_BATCHES: tuple[BatchSpec, ...] = (
    BatchSpec("FAC-A", "MED-X", "1", 5, 300),
    BatchSpec("FAC-B", "MED-X", "1", 40, 45),
    BatchSpec("FAC-B", "MED-X", "2", 60, 450),
    BatchSpec("FAC-C", "MED-X", "1", 20, 200),
    BatchSpec("FAC-A", "MED-Y", "1", 80, 400),
    BatchSpec("FAC-A", "MED-Y", "E", 5, -5),
    BatchSpec("FAC-B", "MED-Y", "1", 10, 220),
    BatchSpec("FAC-C", "MED-Y", "1", 15, 180),
    BatchSpec("FAC-A", "MED-Z", "1", 20, 260),
    BatchSpec("FAC-B", "MED-Z", "1", 15, 240),
    BatchSpec("FAC-C", "MED-Z", "1", 50, 30),
    BatchSpec("FAC-C", "MED-Z", "2", 70, 500),
)

DEMO_DEMAND: Mapping[tuple[str, str], tuple[int, ...]] = MappingProxyType(
    {
        ("FAC-A", "MED-X"): (1, 1, 1, 2),
        ("FAC-B", "MED-X"): (0, 1),
        ("FAC-C", "MED-X"): (2,),
        ("FAC-A", "MED-Y"): (1, 1, 0),
        ("FAC-B", "MED-Y"): (2,),
        ("FAC-C", "MED-Y"): (1, 2),
        ("FAC-A", "MED-Z"): (1, 2),
        ("FAC-B", "MED-Z"): (1, 1, 2),
        ("FAC-C", "MED-Z"): (1, 0),
    }
)

DEMO_INBOUND: tuple[InboundSpec, ...] = (InboundSpec("PO-1001", "FAC-B", "MED-Y", 6, 4),)

GENERATED_STOCK_MIN = 8
GENERATED_STOCK_MAX = 160
GENERATED_SPLIT_THRESHOLD = 20
GENERATED_DEMAND_MIN = 0.4
GENERATED_DEMAND_MAX = 3.2
GENERATED_NOISE_MIN = 0.85
GENERATED_NOISE_MAX = 1.15
GENERATED_SEASON_AMPLITUDE = 0.12
GENERATED_EXPIRY_MIN_DAYS = 20
GENERATED_EARLY_EXPIRY_MAX_DAYS = 180
GENERATED_LATE_EXPIRY_MIN_DAYS = 181
GENERATED_EXPIRY_MAX_DAYS = 420
GENERATED_EXPIRED_CHANCE = 0.08
GENERATED_EXPIRED_OFFSET_DAYS = -12
GENERATED_EXPIRED_MIN_QTY = 2
GENERATED_EXPIRED_MAX_QTY = 8
OVERRIDE_LOW_STOCK = 6
OVERRIDE_SHORTAGE_EXPIRY_DAYS = 120
OVERRIDE_HIGH_DAILY = 4
OVERRIDE_NEAR_EXPIRY_QTY = 24
OVERRIDE_NEAR_EXPIRY_DAYS = 18
OVERRIDE_SPARSE_DAYS = 3
