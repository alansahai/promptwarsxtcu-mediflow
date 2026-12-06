"""Versioned REST routes under /api/v1 with zero business logic."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from mediflow.api.deps import enforce_mutation_rate_limit, get_engine, paginate
from mediflow.api.schemas import (
    PaginatedResponse,
    SpikeSimulationRequest,
    TransferDecisionRequest,
)
from mediflow.config import (
    DEFAULT_PAGE_SIZE,
    FACILITY_ID_PATTERN,
    MAX_PAGE_SIZE,
    MEDICINE_ID_PATTERN,
    PROPOSAL_ID_PATTERN,
)
from mediflow.domain.models import (
    DashboardSummary,
    ExpiryAssessment,
    Facility,
    HealthStatus,
    Insight,
    ItemForecast,
    Medicine,
    ProcurementRecommendation,
    RiskLevel,
    SpikeResult,
    StockBatch,
    TransferProposal,
    TransferStatus,
)
from mediflow.services.engine import SupplyEngine

router = APIRouter(prefix="/api/v1", tags=["mediflow"])

FacilityQuery = Annotated[str | None, Query(pattern=FACILITY_ID_PATTERN)]
MedicineQuery = Annotated[str | None, Query(pattern=MEDICINE_ID_PATTERN)]
LimitQuery = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
OffsetQuery = Annotated[int, Query(ge=0, le=100_000)]
FacilityPath = Annotated[str, Path(pattern=FACILITY_ID_PATTERN)]
MedicinePath = Annotated[str, Path(pattern=MEDICINE_ID_PATTERN)]
ProposalPath = Annotated[str, Path(pattern=PROPOSAL_ID_PATTERN)]


@router.get("/health", response_model=HealthStatus)
def get_health(engine: Annotated[SupplyEngine, Depends(get_engine)]) -> HealthStatus:
    """Return service liveness, simulation date, and active repository version."""
    snap = engine.snapshot()
    return HealthStatus(
        status="ok",
        service="mediflow",
        as_of=snap.as_of,
        data_version=snap.version,
    )


@router.get("/facilities", response_model=PaginatedResponse[Facility])
def list_facilities(
    engine: Annotated[SupplyEngine, Depends(get_engine)],
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
    offset: OffsetQuery = 0,
) -> PaginatedResponse[Facility]:
    """List facilities in the regional health network."""
    items = engine.list_facilities()
    return paginate(list(items), limit, offset)  # type: ignore[return-value]


@router.get("/medicines", response_model=PaginatedResponse[Medicine])
def list_medicines(
    engine: Annotated[SupplyEngine, Depends(get_engine)],
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
    offset: OffsetQuery = 0,
) -> PaginatedResponse[Medicine]:
    """List tracked essential medicines and demo SKUs."""
    items = engine.list_medicines()
    return paginate(list(items), limit, offset)  # type: ignore[return-value]


@router.get("/inventory", response_model=PaginatedResponse[StockBatch])
def list_inventory(
    engine: Annotated[SupplyEngine, Depends(get_engine)],
    facility_id: FacilityQuery = None,
    medicine_id: MedicineQuery = None,
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
    offset: OffsetQuery = 0,
) -> PaginatedResponse[StockBatch]:
    """List physical stock batches, optionally filtered by facility or medicine."""
    items = engine.list_batches(facility_id=facility_id, medicine_id=medicine_id)
    return paginate(list(items), limit, offset)  # type: ignore[return-value]


@router.get("/forecast", response_model=PaginatedResponse[ItemForecast])
def list_forecasts(
    engine: Annotated[SupplyEngine, Depends(get_engine)],
    facility: FacilityQuery = None,
    medicine: MedicineQuery = None,
    risk: RiskLevel | None = None,
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
    offset: OffsetQuery = 0,
) -> PaginatedResponse[ItemForecast]:
    """List demand and stockout forecasts with optional facility, medicine, and risk filters."""
    items = engine.list_forecasts(facility_id=facility, medicine_id=medicine, risk=risk)
    return paginate(list(items), limit, offset)  # type: ignore[return-value]


@router.get("/expiry-risk", response_model=PaginatedResponse[ExpiryAssessment])
def list_expiry_risk(
    engine: Annotated[SupplyEngine, Depends(get_engine)],
    facility_id: FacilityQuery = None,
    medicine_id: MedicineQuery = None,
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
    offset: OffsetQuery = 0,
) -> PaginatedResponse[ExpiryAssessment]:
    """List FEFO batch expiry assessments and wastage-reduction actions."""
    items = engine.list_expiry_risk(facility_id=facility_id, medicine_id=medicine_id)
    return paginate(list(items), limit, offset)  # type: ignore[return-value]


@router.get("/transfers/proposals", response_model=PaginatedResponse[TransferProposal])
def list_transfer_proposals(
    engine: Annotated[SupplyEngine, Depends(get_engine)],
    status: TransferStatus | None = None,
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
    offset: OffsetQuery = 0,
) -> PaginatedResponse[TransferProposal]:
    """List redistribution proposals with optional status filtering."""
    items = engine.list_proposals(status=status)
    return paginate(list(items), limit, offset)  # type: ignore[return-value]


@router.post(
    "/transfers/{proposal_id}/approve",
    response_model=TransferProposal,
    dependencies=[Depends(enforce_mutation_rate_limit)],
)
def approve_transfer_proposal(
    proposal_id: ProposalPath,
    payload: TransferDecisionRequest,
    engine: Annotated[SupplyEngine, Depends(get_engine)],
) -> TransferProposal:
    """Approve a pending transfer proposal with reviewer audit metadata."""
    return engine.approve_transfer(
        proposal_id=proposal_id,
        reviewer=payload.reviewer,
        reason=payload.reason,
    )


@router.post(
    "/transfers/{proposal_id}/reject",
    response_model=TransferProposal,
    dependencies=[Depends(enforce_mutation_rate_limit)],
)
def reject_transfer_proposal(
    proposal_id: ProposalPath,
    payload: TransferDecisionRequest,
    engine: Annotated[SupplyEngine, Depends(get_engine)],
) -> TransferProposal:
    """Reject a pending transfer proposal with reviewer audit metadata."""
    return engine.reject_transfer(
        proposal_id=proposal_id,
        reviewer=payload.reviewer,
        reason=payload.reason,
    )


@router.get(
    "/procurement/recommendations",
    response_model=PaginatedResponse[ProcurementRecommendation],
)
def list_procurement_recommendations(
    engine: Annotated[SupplyEngine, Depends(get_engine)],
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
    offset: OffsetQuery = 0,
) -> PaginatedResponse[ProcurementRecommendation]:
    """List transfer-aware procurement recommendations."""
    items = engine.list_procurement()
    return paginate(list(items), limit, offset)  # type: ignore[return-value]


@router.get("/insights/{facility_id}/{medicine_id}", response_model=Insight)
def get_decision_insight(
    facility_id: FacilityPath,
    medicine_id: MedicinePath,
    engine: Annotated[SupplyEngine, Depends(get_engine)],
) -> Insight:
    """Return a plain-language decision explanation and chart projection for one item."""
    return engine.get_insight(facility_id=facility_id, medicine_id=medicine_id)


@router.get("/dashboard/summary", response_model=DashboardSummary)
def get_dashboard_summary(
    engine: Annotated[SupplyEngine, Depends(get_engine)],
) -> DashboardSummary:
    """Return region-wide KPIs for the coordinator overview."""
    return engine.get_dashboard_summary()


@router.post(
    "/simulate/consumption-spike",
    response_model=SpikeResult,
    dependencies=[Depends(enforce_mutation_rate_limit)],
)
def simulate_consumption_spike(
    payload: SpikeSimulationRequest,
    engine: Annotated[SupplyEngine, Depends(get_engine)],
) -> SpikeResult:
    """Inject a recent demand spike and recompute forecasts, proposals, and procurement."""
    return engine.simulate_spike(
        facility_id=payload.facility_id,
        medicine_id=payload.medicine_id,
        extra_units_per_day=payload.extra_units_per_day,
        days=payload.days,
    )
