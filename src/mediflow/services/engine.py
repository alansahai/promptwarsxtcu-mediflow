"""Orchestration engine with version-keyed snapshot caching and proposal lifecycle."""

import logging
import threading
from dataclasses import dataclass
from datetime import date, timedelta

from mediflow.config import (
    MAX_SPIKE_DAYS,
    AppSettings,
    ExpiryParams,
    ForecastParams,
    ProcurementParams,
    TransferLimits,
    expiry_params,
    forecast_params,
    procurement_params,
    transfer_limits,
)
from mediflow.data.repository import AbstractRepository
from mediflow.domain.clock import Clock
from mediflow.domain.exceptions import ConflictError, DomainValidationError, NotFoundError
from mediflow.domain.models import (
    AuditEntry,
    DashboardSummary,
    ExpiryAssessment,
    Facility,
    InboundOrder,
    InboundSource,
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
from mediflow.services.expiry import assess_expiry
from mediflow.services.explain import build_insight
from mediflow.services.forecasting import forecast_network
from mediflow.services.procurement import plan_procurement
from mediflow.services.redistribution import propose_transfers
from mediflow.services.summary import build_dashboard_summary

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class NetworkSnapshot:
    """Cached computation bundle valid for one repository data version."""

    version: int
    as_of: date
    forecasts: dict[tuple[str, str], ItemForecast]
    expiry: list[ExpiryAssessment]
    proposals: list[TransferProposal]
    procurement: list[ProcurementRecommendation]
    summary: DashboardSummary


class SupplyEngine:
    """Coordinates forecasting, expiry, redistribution, procurement, and decisions."""

    def __init__(
        self,
        repo: AbstractRepository,
        clock: Clock,
        settings: AppSettings,
        f_params: ForecastParams | None = None,
        e_params: ExpiryParams | None = None,
        t_limits: TransferLimits | None = None,
        p_params: ProcurementParams | None = None,
    ) -> None:
        """Initialise engine dependencies, frozen tuning parameters, and snapshot cache."""
        self._repo = repo
        self._clock = clock
        self._settings = settings
        self._f_params = f_params or forecast_params()
        self._e_params = e_params or expiry_params()
        self._t_limits = t_limits or transfer_limits()
        self._p_params = p_params or procurement_params()
        self._cache_lock = threading.RLock()
        self._cached: NetworkSnapshot | None = None
        self._approved_wastage: dict[str, int] = {}

    def snapshot(self) -> NetworkSnapshot:
        """Return the cached network snapshot, recomputing only if data version changed."""
        current_version = self._repo.version()
        with self._cache_lock:
            if self._cached is not None and self._cached.version == current_version:
                return self._cached
            built = self._compute_snapshot(current_version)
            self._cached = built
            return built

    def _compute_snapshot(self, version: int) -> NetworkSnapshot:
        """Run the five analytics services in dependency order."""
        as_of = self._clock.today()
        facilities = self._repo.list_facilities()
        medicines = self._repo.list_medicines()
        batches = self._repo.list_batches()
        inbound = self._repo.list_inbound()
        forecasts = forecast_network(
            facilities, medicines, batches, self._repo.list_consumption(), as_of, self._f_params
        )
        expiry = assess_expiry(
            facilities, batches, forecasts, as_of, self._e_params, self._t_limits
        )
        pending, merged = self._merge_proposals(facilities, medicines, batches, forecasts, inbound)
        procurement = plan_procurement(
            facilities, medicines, forecasts, pending, inbound, as_of, self._p_params
        )
        summary = build_dashboard_summary(
            version,
            as_of,
            facilities,
            medicines,
            expiry,
            forecasts,
            merged,
            procurement,
            self._approved_wastage,
        )
        return NetworkSnapshot(version, as_of, forecasts, expiry, merged, procurement, summary)

    def _merge_proposals(
        self,
        facilities: list[Facility],
        medicines: list[Medicine],
        batches: list[StockBatch],
        forecasts: dict[tuple[str, str], ItemForecast],
        inbound: list[InboundOrder],
    ) -> tuple[list[TransferProposal], list[TransferProposal]]:
        """Generate pending proposals and merge with previously decided ones."""
        pending = propose_transfers(
            facilities,
            medicines,
            batches,
            forecasts,
            inbound,
            self._repo.list_rejected_pairs(),
            self._clock,
            self._t_limits,
        )
        decided = self._repo.list_decided_proposals()
        decided_ids = {prop.id for prop in decided}
        merged = [prop for prop in pending if prop.id not in decided_ids] + decided
        return pending, merged

    def list_facilities(self) -> list[Facility]:
        """Return all facilities in catalogue order."""
        return self._repo.list_facilities()

    def list_medicines(self) -> list[Medicine]:
        """Return all medicines in catalogue order."""
        return self._repo.list_medicines()

    def list_batches(
        self, facility_id: str | None = None, medicine_id: str | None = None
    ) -> list[StockBatch]:
        """Return stock batches filtered optionally by facility or medicine."""
        batches = self._repo.list_batches()
        if facility_id is not None:
            batches = [b for b in batches if b.facility_id == facility_id]
        if medicine_id is not None:
            batches = [b for b in batches if b.medicine_id == medicine_id]
        return batches

    def list_forecasts(
        self,
        facility_id: str | None = None,
        medicine_id: str | None = None,
        risk: RiskLevel | None = None,
    ) -> list[ItemForecast]:
        """Return cached forecasts matching optional filters."""
        items = list(self.snapshot().forecasts.values())
        if facility_id is not None:
            items = [item for item in items if item.facility_id == facility_id]
        if medicine_id is not None:
            items = [item for item in items if item.medicine_id == medicine_id]
        if risk is not None:
            items = [item for item in items if item.risk == risk]
        return sorted(items, key=self._forecast_sort_key)

    @staticmethod
    def _forecast_sort_key(item: ItemForecast) -> tuple[float, str, str]:
        """Sort shortest days-to-stockout first."""
        days = item.days_to_stockout if item.days_to_stockout is not None else float("inf")
        return (days, item.facility_id, item.medicine_id)

    def list_expiry_risk(
        self, facility_id: str | None = None, medicine_id: str | None = None
    ) -> list[ExpiryAssessment]:
        """Return batch expiry assessments matching optional filters."""
        items = self.snapshot().expiry
        if facility_id is not None:
            items = [item for item in items if item.facility_id == facility_id]
        if medicine_id is not None:
            items = [item for item in items if item.medicine_id == medicine_id]
        return items

    def list_proposals(self, status: TransferStatus | None = None) -> list[TransferProposal]:
        """Return transfer proposals optionally filtered by status."""
        items = self.snapshot().proposals
        if status is not None:
            items = [item for item in items if item.status == status]
        return items

    def list_procurement(self) -> list[ProcurementRecommendation]:
        """Return procurement recommendations from the current snapshot."""
        return self.snapshot().procurement

    def get_dashboard_summary(self) -> DashboardSummary:
        """Return cached regional KPIs."""
        return self.snapshot().summary

    def get_insight(self, facility_id: str, medicine_id: str) -> Insight:
        """Build or enhance the decision explanation for one facility-medicine pair."""
        facility = self._repo.get_facility(facility_id)
        medicine = self._repo.get_medicine(medicine_id)
        snap = self.snapshot()
        proc = next(
            (
                p
                for p in snap.procurement
                if p.facility_id == facility.id and p.medicine_id == medicine.id
            ),
            None,
        )
        return build_insight(
            facility,
            medicine,
            snap.forecasts[(facility.id, medicine.id)],
            snap.forecasts,
            self._repo.list_facilities(),
            self._repo.list_batches(),
            snap.proposals,
            proc,
            snap.as_of,
            self._t_limits,
            self._settings,
        )

    def approve_transfer(self, proposal_id: str, reviewer: str, reason: str) -> TransferProposal:
        """Approve a pending transfer, deduct donor batch stock, and record inbound transit."""
        snap = self.snapshot()
        proposal = self._locate_pending_proposal(proposal_id)
        batch_risk = next(
            (e.at_risk_quantity for e in snap.expiry if e.batch_id == proposal.batch_id), 0
        )
        self._approved_wastage[proposal.id] = min(proposal.quantity, batch_risk)
        self._repo.deduct_batch(proposal.batch_id, proposal.quantity)
        self._repo.add_inbound(self._build_transfer_inbound(proposal))
        audit = AuditEntry(
            action=TransferStatus.APPROVED, reviewer=reviewer, reason=reason, at=self._clock.now()
        )
        updated = proposal.model_copy(
            update={"status": TransferStatus.APPROVED, "audits": [*proposal.audits, audit]}
        )
        self._repo.save_decided_proposal(updated)
        logger.info("Approved proposal %s by %s", proposal.id, reviewer)
        return updated

    @staticmethod
    def _build_transfer_inbound(proposal: TransferProposal) -> InboundOrder:
        """Create the inbound transit order representing an approved transfer."""
        return InboundOrder(
            id=f"TR-{proposal.id}",
            facility_id=proposal.receiver_facility_id,
            medicine_id=proposal.medicine_id,
            quantity=proposal.quantity,
            eta=proposal.arrival_date,
            source=InboundSource.TRANSFER,
            expiry_date=proposal.expiry_date,
        )

    def reject_transfer(self, proposal_id: str, reviewer: str, reason: str) -> TransferProposal:
        """Reject a pending transfer and suppress re-proposing the same lane."""
        proposal = self._locate_pending_proposal(proposal_id)
        audit = AuditEntry(
            action=TransferStatus.REJECTED, reviewer=reviewer, reason=reason, at=self._clock.now()
        )
        updated = proposal.model_copy(
            update={"status": TransferStatus.REJECTED, "audits": [*proposal.audits, audit]}
        )
        self._repo.save_decided_proposal(updated, reject_pair_key=proposal.pair_key)
        logger.info("Rejected proposal %s by %s", proposal.id, reviewer)
        return updated

    def _locate_pending_proposal(self, proposal_id: str) -> TransferProposal:
        """Find a proposal and enforce that it is still PENDING_APPROVAL."""
        decided = self._repo.get_decided_proposal(proposal_id)
        if decided is not None:
            raise ConflictError(f"Proposal {proposal_id} has already been {decided.status.value}.")
        for prop in self.snapshot().proposals:
            if prop.id == proposal_id:
                return prop
        raise NotFoundError(f"Transfer proposal {proposal_id} was not found.")

    def simulate_spike(
        self, facility_id: str, medicine_id: str, extra_units_per_day: int, days: int
    ) -> SpikeResult:
        """Inject extra recent demand and recompute forecasts and recommendations."""
        if extra_units_per_day <= 0:
            raise DomainValidationError("extra_units_per_day must be positive.")
        if not 1 <= days <= MAX_SPIKE_DAYS:
            raise DomainValidationError(f"days must be between 1 and {MAX_SPIKE_DAYS}.")
        self._repo.get_facility(facility_id)
        self._repo.get_medicine(medicine_id)
        as_of = self._clock.today()
        for offset in range(1, days + 1):
            self._repo.add_consumption(
                facility_id, medicine_id, as_of - timedelta(days=offset), extra_units_per_day
            )
        fc = self.snapshot().forecasts[(facility_id, medicine_id)]
        logger.info("Simulated spike on %s/%s -> risk=%s", facility_id, medicine_id, fc.risk.value)
        return SpikeResult(
            facility_id=facility_id,
            medicine_id=medicine_id,
            units_injected=extra_units_per_day * days,
            days=days,
            risk=fc.risk,
            days_to_stockout=fc.days_to_stockout,
            stockout_date=fc.stockout_date,
        )
