"""Orchestration engine with version-keyed snapshot caching and proposal lifecycle."""

import logging
import threading
from dataclasses import dataclass
from datetime import date, timedelta

from mediflow.config import (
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
    """Coordinates forecasting, expiry, redistribution, procurement, and decisions.

    Args:
        repo: Backing repository.
        clock: Simulation clock.
        settings: Runtime settings (Gemini key, timeouts, etc.).
        f_params: Forecast parameters.
        e_params: Expiry parameters.
        t_limits: Transfer limits and scoring weights.
        p_params: Procurement parameters.
    """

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
        consumption = self._repo.list_consumption()
        inbound = self._repo.list_inbound()
        rejected_pairs = self._repo.list_rejected_pairs()
        decided = self._repo.list_decided_proposals()

        forecasts = forecast_network(
            facilities=facilities,
            medicines=medicines,
            batches=batches,
            consumption=consumption,
            as_of=as_of,
            params=self._f_params,
        )
        expiry = assess_expiry(
            facilities=facilities,
            batches=batches,
            forecasts=forecasts,
            as_of=as_of,
            params=self._e_params,
            limits=self._t_limits,
        )
        pending = propose_transfers(
            facilities=facilities,
            medicines=medicines,
            batches=batches,
            forecasts=forecasts,
            inbound=inbound,
            rejected_pairs=rejected_pairs,
            clock=self._clock,
            limits=self._t_limits,
        )
        decided_ids = {prop.id for prop in decided}
        merged_proposals = [prop for prop in pending if prop.id not in decided_ids] + decided
        procurement = plan_procurement(
            facilities=facilities,
            medicines=medicines,
            forecasts=forecasts,
            proposals=pending,
            inbound=inbound,
            as_of=as_of,
            params=self._p_params,
        )
        summary = self._build_summary(
            version=version,
            as_of=as_of,
            facilities=facilities,
            medicines=medicines,
            expiry=expiry,
            forecasts=forecasts,
            proposals=merged_proposals,
        )
        return NetworkSnapshot(
            version=version,
            as_of=as_of,
            forecasts=forecasts,
            expiry=expiry,
            proposals=merged_proposals,
            procurement=procurement,
            summary=summary,
        )

    def _build_summary(
        self,
        version: int,
        as_of: date,
        facilities: list[Facility],
        medicines: list[Medicine],
        expiry: list[ExpiryAssessment],
        forecasts: dict[tuple[str, str], ItemForecast],
        proposals: list[TransferProposal],
    ) -> DashboardSummary:
        """Aggregate network KPIs for the coordinator overview."""
        med_values = {med.id: med.unit_value for med in medicines}
        batch_at_risk = {item.batch_id: item.at_risk_quantity for item in expiry}

        critical_items = sum(1 for fc in forecasts.values() if fc.risk == RiskLevel.CRITICAL)
        high_items = sum(1 for fc in forecasts.values() if fc.risk == RiskLevel.HIGH)

        covered_at_risk: set[tuple[str, str]] = set()
        open_count = 0
        wastage_units = 0
        wastage_value = 0.0

        for prop in proposals:
            if prop.status == TransferStatus.PENDING_APPROVAL:
                open_count += 1
                available_risk = batch_at_risk.get(prop.batch_id, 0)
                avoided = min(prop.quantity, available_risk)
                batch_at_risk[prop.batch_id] = max(0, available_risk - avoided)
            elif prop.status == TransferStatus.APPROVED:
                avoided = self._approved_wastage.get(prop.id, 0)
            else:
                continue

            wastage_units += avoided
            wastage_value += avoided * med_values.get(prop.medicine_id, 0.0)

            key = (prop.receiver_facility_id, prop.medicine_id)
            fc = forecasts.get(key)
            if fc is not None and fc.risk in {RiskLevel.CRITICAL, RiskLevel.HIGH}:
                arrives_in_time = (
                    fc.stockout_date is not None and prop.arrival_date < fc.stockout_date
                ) or (prop.is_emergency and prop.arrival_date == as_of)
                if arrives_in_time:
                    covered_at_risk.add(key)

        return DashboardSummary(
            as_of=as_of,
            items_at_risk=critical_items + high_items,
            critical_items=critical_items,
            high_items=high_items,
            stockouts_prevented=len(covered_at_risk),
            wastage_avoided_units=wastage_units,
            wastage_avoided_value=round(wastage_value, 2),
            open_proposals=open_count,
            facilities=len(facilities),
            medicines=len(medicines),
            data_version=version,
        )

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
        snap = self.snapshot()
        items = list(snap.forecasts.values())
        if facility_id is not None:
            items = [item for item in items if item.facility_id == facility_id]
        if medicine_id is not None:
            items = [item for item in items if item.medicine_id == medicine_id]
        if risk is not None:
            items = [item for item in items if item.risk == risk]
        return sorted(
            items,
            key=lambda item: (
                item.days_to_stockout if item.days_to_stockout is not None else float("inf"),
                item.facility_id,
                item.medicine_id,
            ),
        )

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
        forecast = snap.forecasts[(facility.id, medicine.id)]
        proc = next(
            (
                item
                for item in snap.procurement
                if item.facility_id == facility.id and item.medicine_id == medicine.id
            ),
            None,
        )
        return build_insight(
            facility=facility,
            medicine=medicine,
            forecast=forecast,
            all_forecasts=snap.forecasts,
            facilities=self._repo.list_facilities(),
            batches=self._repo.list_batches(),
            proposals=snap.proposals,
            procurement=proc,
            as_of=snap.as_of,
            limits=self._t_limits,
            settings=self._settings,
        )

    def approve_transfer(self, proposal_id: str, reviewer: str, reason: str) -> TransferProposal:
        """Approve a pending transfer, deduct donor batch stock, and record inbound transit."""
        snap = self.snapshot()
        proposal = self._locate_pending_proposal(proposal_id)
        batch_risk = next(
            (e.at_risk_quantity for e in snap.expiry if e.batch_id == proposal.batch_id),
            0,
        )
        self._approved_wastage[proposal.id] = min(proposal.quantity, batch_risk)
        self._repo.deduct_batch(proposal.batch_id, proposal.quantity)
        self._repo.add_inbound(
            InboundOrder(
                id=f"TR-{proposal.id}",
                facility_id=proposal.receiver_facility_id,
                medicine_id=proposal.medicine_id,
                quantity=proposal.quantity,
                eta=proposal.arrival_date,
                source=InboundSource.TRANSFER,
                expiry_date=proposal.expiry_date,
            )
        )
        audit = AuditEntry(
            action=TransferStatus.APPROVED,
            reviewer=reviewer,
            reason=reason,
            at=self._clock.now(),
        )
        updated = proposal.model_copy(
            update={"status": TransferStatus.APPROVED, "audits": [*proposal.audits, audit]}
        )
        self._repo.save_decided_proposal(updated)
        logger.info("Approved proposal %s by %s", proposal.id, reviewer)
        return updated

    def reject_transfer(self, proposal_id: str, reviewer: str, reason: str) -> TransferProposal:
        """Reject a pending transfer and suppress re-proposing the same pair."""
        proposal = self._locate_pending_proposal(proposal_id)
        audit = AuditEntry(
            action=TransferStatus.REJECTED,
            reviewer=reviewer,
            reason=reason,
            at=self._clock.now(),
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
        if not 1 <= days <= 14:
            raise DomainValidationError("days must be between 1 and 14.")
        self._repo.get_facility(facility_id)
        self._repo.get_medicine(medicine_id)
        as_of = self._clock.today()
        for offset in range(1, days + 1):
            self._repo.add_consumption(
                facility_id=facility_id,
                medicine_id=medicine_id,
                day=as_of - timedelta(days=offset),
                quantity=extra_units_per_day,
            )
        fc = self.snapshot().forecasts[(facility_id, medicine_id)]
        logger.info(
            "Simulated demand spike on %s/%s (+%d/day for %dd) -> risk=%s",
            facility_id,
            medicine_id,
            extra_units_per_day,
            days,
            fc.risk.value,
        )
        return SpikeResult(
            facility_id=facility_id,
            medicine_id=medicine_id,
            units_injected=extra_units_per_day * days,
            days=days,
            risk=fc.risk,
            days_to_stockout=fc.days_to_stockout,
            stockout_date=fc.stockout_date,
        )
