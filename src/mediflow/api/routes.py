"""Versioned REST routes under /api/v1 with zero business logic."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from mediflow.api.deps import (
    ForecastFilters,
    PageParams,
    PairFilters,
    build_health_status,
    enforce_mutation_rate_limit,
    get_engine,
    get_forecast_filters,
    get_page_params,
    get_pair_filters,
    paginate,
)
from mediflow.api.schemas import (
    PaginatedResponse,
    SpikeSimulationRequest,
    TransferDecisionRequest,
)
from mediflow.config import (
    FACILITY_ID_PATTERN,
    MAX_ASK_QUERY_LENGTH,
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
    SpikeResult,
    StockBatch,
    TransferProposal,
    TransferStatus,
)
from mediflow.services.engine import SupplyEngine

router = APIRouter(prefix="/api/v1", tags=["mediflow"])

FacilityPath = Annotated[str, Path(pattern=FACILITY_ID_PATTERN)]
MedicinePath = Annotated[str, Path(pattern=MEDICINE_ID_PATTERN)]
ProposalPath = Annotated[str, Path(pattern=PROPOSAL_ID_PATTERN)]
EngineDep = Annotated[SupplyEngine, Depends(get_engine)]
PageDep = Annotated[PageParams, Depends(get_page_params)]
PairFilterDep = Annotated[PairFilters, Depends(get_pair_filters)]
ForecastFilterDep = Annotated[ForecastFilters, Depends(get_forecast_filters)]


@router.get("/health", response_model=HealthStatus)
def get_health(engine: EngineDep) -> HealthStatus:
    """Return service liveness, simulation date, and active repository version."""
    return build_health_status(engine)


@router.get("/facilities", response_model=PaginatedResponse[Facility])
def list_facilities(engine: EngineDep, page: PageDep) -> PaginatedResponse[Facility]:
    """List facilities in the regional health network."""
    return paginate(engine.list_facilities(), page)


@router.get("/medicines", response_model=PaginatedResponse[Medicine])
def list_medicines(engine: EngineDep, page: PageDep) -> PaginatedResponse[Medicine]:
    """List tracked essential medicines and demo SKUs."""
    return paginate(engine.list_medicines(), page)


@router.get("/inventory", response_model=PaginatedResponse[StockBatch])
def list_inventory(
    engine: EngineDep, filters: PairFilterDep, page: PageDep
) -> PaginatedResponse[StockBatch]:
    """List physical stock batches, optionally filtered by facility or medicine."""
    items = engine.list_batches(facility_id=filters.facility_id, medicine_id=filters.medicine_id)
    return paginate(items, page)


@router.get("/forecast", response_model=PaginatedResponse[ItemForecast])
def list_forecasts(
    engine: EngineDep, filters: ForecastFilterDep, page: PageDep
) -> PaginatedResponse[ItemForecast]:
    """List demand and stockout forecasts with optional facility, medicine, and risk filters."""
    items = engine.list_forecasts(
        facility_id=filters.facility, medicine_id=filters.medicine, risk=filters.risk
    )
    return paginate(items, page)


@router.get("/expiry-risk", response_model=PaginatedResponse[ExpiryAssessment])
def list_expiry_risk(
    engine: EngineDep, filters: PairFilterDep, page: PageDep
) -> PaginatedResponse[ExpiryAssessment]:
    """List FEFO batch expiry assessments and wastage-reduction actions."""
    items = engine.list_expiry_risk(
        facility_id=filters.facility_id, medicine_id=filters.medicine_id
    )
    return paginate(items, page)


@router.get("/transfers/proposals", response_model=PaginatedResponse[TransferProposal])
def list_transfer_proposals(
    engine: EngineDep, page: PageDep, status: TransferStatus | None = None
) -> PaginatedResponse[TransferProposal]:
    """List redistribution proposals with optional status filtering."""
    return paginate(engine.list_proposals(status=status), page)


@router.post(
    "/transfers/{proposal_id}/approve",
    response_model=TransferProposal,
    dependencies=[Depends(enforce_mutation_rate_limit)],
)
def approve_transfer_proposal(
    proposal_id: ProposalPath, payload: TransferDecisionRequest, engine: EngineDep
) -> TransferProposal:
    """Approve a pending transfer proposal with reviewer audit metadata."""
    return engine.approve_transfer(
        proposal_id=proposal_id, reviewer=payload.reviewer, reason=payload.reason
    )


@router.post(
    "/transfers/{proposal_id}/reject",
    response_model=TransferProposal,
    dependencies=[Depends(enforce_mutation_rate_limit)],
)
def reject_transfer_proposal(
    proposal_id: ProposalPath, payload: TransferDecisionRequest, engine: EngineDep
) -> TransferProposal:
    """Reject a pending transfer proposal with reviewer audit metadata."""
    return engine.reject_transfer(
        proposal_id=proposal_id, reviewer=payload.reviewer, reason=payload.reason
    )


@router.get(
    "/procurement/recommendations",
    response_model=PaginatedResponse[ProcurementRecommendation],
)
def list_procurement_recommendations(
    engine: EngineDep, page: PageDep
) -> PaginatedResponse[ProcurementRecommendation]:
    """List transfer-aware procurement recommendations."""
    return paginate(engine.list_procurement(), page)


@router.get("/insights/{facility_id}/{medicine_id}", response_model=Insight)
def get_decision_insight(
    facility_id: FacilityPath, medicine_id: MedicinePath, engine: EngineDep
) -> Insight:
    """Return a plain-language decision explanation and chart projection for one item."""
    return engine.get_insight(facility_id=facility_id, medicine_id=medicine_id)


@router.get(
    "/ask",
    response_model=Insight,
    dependencies=[Depends(enforce_mutation_rate_limit)],
)
def ask_mediflow(
    engine: EngineDep,
    q: Annotated[str, Query(min_length=1, max_length=MAX_ASK_QUERY_LENGTH)],
) -> Insight:
    """Answer a natural-language supply query over forecasts, expiry, and procurement."""
    return engine.ask(q)


@router.get("/dashboard/summary", response_model=DashboardSummary)
def get_dashboard_summary(engine: EngineDep) -> DashboardSummary:
    """Return region-wide KPIs for the coordinator overview."""
    return engine.get_dashboard_summary()


@router.post(
    "/simulate/consumption-spike",
    response_model=SpikeResult,
    dependencies=[Depends(enforce_mutation_rate_limit)],
)
def simulate_consumption_spike(payload: SpikeSimulationRequest, engine: EngineDep) -> SpikeResult:
    """Inject a recent demand spike and recompute forecasts, proposals, and procurement."""
    return engine.simulate_spike(
        facility_id=payload.facility_id,
        medicine_id=payload.medicine_id,
        extra_units_per_day=payload.extra_units_per_day,
        days=payload.days,
    )
