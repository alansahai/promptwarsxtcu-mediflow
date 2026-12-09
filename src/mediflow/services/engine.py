"""Orchestration engine with version-keyed SnapshotCache and proposal lifecycle."""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from mediflow.config import MAX_SPIKE_DAYS, AppSettings, EngineParams
from mediflow.data.repository import AbstractRepository
from mediflow.domain.clock import Clock
from mediflow.domain.exceptions import ConflictError, DomainValidationError, NotFoundError
from mediflow.domain.models import (
    AuditEntry,
    ConsumptionRecord,
    DashboardSummary,
    ExpiryAssessment,
    Facility,
    InboundOrder,
    InboundSource,
    Insight,
    ItemForecast,
    KpiDelta,
    Medicine,
    ProcurementRecommendation,
    RiskLevel,
    SpikeResult,
    StockBatch,
    TransferProposal,
    TransferStatus,
)
from mediflow.services.ask import AskContext, answer_query
from mediflow.services.expiry import ExpiryRequest, assess_expiry
from mediflow.services.explain import InsightRequest, build_insight
from mediflow.services.forecasting import NetworkForecastInput, forecast_network
from mediflow.services.procurement import ProcurementRequest, plan_procurement
from mediflow.services.redistribution import TransferRequest, propose_transfers
from mediflow.services.summary import SummaryRequest, build_dashboard_summary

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


class SnapshotCache:
    """Thread-safe cache holding the latest NetworkSnapshot keyed by data version."""

    def __init__(self) -> None:
        """Initialise an empty re-entrant-locked snapshot cache."""
        self._lock = threading.RLock()
        self._cached: NetworkSnapshot | None = None

    def get_or_build(
        self, current_version: int, builder: Callable[[int], NetworkSnapshot]
    ) -> NetworkSnapshot:
        """Return cached snapshot if version matches, otherwise build and store it."""
        with self._lock:
            if self._cached is not None and self._cached.version == current_version:
                return self._cached
            built = builder(current_version)
            self._cached = built
            return built

    def invalidate(self) -> None:
        """Clear any cached snapshot so the next read forces recomputation."""
        with self._lock:
            self._cached = None


@dataclass(frozen=True, slots=True)
class _SnapshotInputs:
    """Raw repository state read once for building a NetworkSnapshot."""

    as_of: date
    facilities: list[Facility]
    medicines: list[Medicine]
    batches: list[StockBatch]
    inbound: list[InboundOrder]


class SupplyEngine:
    """Coordinates forecasting, expiry, redistribution, procurement, and decisions."""

    def __init__(
        self,
        repo: AbstractRepository,
        clock: Clock,
        settings: AppSettings,
        params: EngineParams | None = None,
    ) -> None:
        """Initialise engine dependencies, frozen tuning parameters, and snapshot cache."""
        self._repo = repo
        self._clock = clock
        self._settings = settings
        self._params = params or EngineParams()
        self._cache = SnapshotCache()
        self._approved_wastage: dict[str, int] = {}

    def snapshot(self) -> NetworkSnapshot:
        """Return the cached network snapshot, recomputing only if data version changed."""
        return self._cache.get_or_build(self._repo.version(), self._compute_snapshot)

    def _compute_snapshot(self, version: int) -> NetworkSnapshot:
        """Run the five analytics services in dependency order."""
        return self._build_snapshot(version, self._repo.list_consumption())

    def _build_snapshot(
        self, version: int, consumption: list[ConsumptionRecord]
    ) -> NetworkSnapshot:
        """Execute analytics services over explicit consumption records without mutating state."""
        inputs = self._load_snapshot_inputs()
        forecasts = self._forecast_snapshot(inputs, consumption)
        expiry = assess_expiry(
            ExpiryRequest(
                inputs.facilities,
                inputs.batches,
                forecasts,
                inputs.as_of,
                self._params.expiry,
                self._params.transfer,
                inputs.medicines,
            )
        )
        pending, merged = self._merge_proposals(inputs, forecasts)
        procurement = self._plan_snapshot_procurement(inputs, forecasts, pending)
        summary = self._build_snapshot_summary(
            version, inputs, (expiry, forecasts, merged, procurement)
        )
        return NetworkSnapshot(
            version, inputs.as_of, forecasts, expiry, merged, procurement, summary
        )

    def _load_snapshot_inputs(self) -> _SnapshotInputs:
        """Fetch raw domain records from the repository for one snapshot."""
        return _SnapshotInputs(
            as_of=self._clock.today(),
            facilities=self._repo.list_facilities(),
            medicines=self._repo.list_medicines(),
            batches=self._repo.list_batches(),
            inbound=self._repo.list_inbound(),
        )

    def _forecast_snapshot(
        self, inputs: _SnapshotInputs, consumption: list[ConsumptionRecord]
    ) -> dict[tuple[str, str], ItemForecast]:
        """Compute demand forecasts for all pairs in the snapshot."""
        return forecast_network(
            NetworkForecastInput(
                inputs.facilities,
                inputs.medicines,
                inputs.batches,
                consumption,
                inputs.as_of,
                self._params.forecast,
            )
        )

    def _plan_snapshot_procurement(
        self,
        inputs: _SnapshotInputs,
        forecasts: dict[tuple[str, str], ItemForecast],
        pending: list[TransferProposal],
    ) -> list[ProcurementRecommendation]:
        """Compute procurement recommendations after considering pending transfers."""
        return plan_procurement(
            ProcurementRequest(
                inputs.facilities,
                inputs.medicines,
                forecasts,
                pending,
                inputs.inbound,
                inputs.as_of,
                self._params.procurement,
            )
        )

    def _build_snapshot_summary(
        self,
        version: int,
        inputs: _SnapshotInputs,
        results: tuple[
            list[ExpiryAssessment],
            dict[tuple[str, str], ItemForecast],
            list[TransferProposal],
            list[ProcurementRecommendation],
        ],
    ) -> DashboardSummary:
        """Assemble executive dashboard summary metrics for a snapshot."""
        expiry, forecasts, merged, procurement = results
        return build_dashboard_summary(
            SummaryRequest(
                version,
                inputs.as_of,
                inputs.facilities,
                inputs.medicines,
                expiry,
                forecasts,
                merged,
                procurement,
                self._approved_wastage,
            )
        )

    def _merge_proposals(
        self, inputs: _SnapshotInputs, forecasts: dict[tuple[str, str], ItemForecast]
    ) -> tuple[list[TransferProposal], list[TransferProposal]]:
        """Generate pending proposals and merge with previously decided ones."""
        tx_req = TransferRequest(
            inputs.facilities,
            inputs.medicines,
            inputs.batches,
            forecasts,
            inputs.inbound,
            self._repo.list_rejected_pairs(),
            self._clock,
            self._params.transfer,
        )
        pending = propose_transfers(tx_req)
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
        return [
            b
            for b in self._repo.list_batches()
            if (facility_id is None or b.facility_id == facility_id)
            and (medicine_id is None or b.medicine_id == medicine_id)
        ]

    def list_forecasts(
        self,
        facility_id: str | None = None,
        medicine_id: str | None = None,
        risk: RiskLevel | None = None,
    ) -> list[ItemForecast]:
        """Return cached forecasts matching optional filters."""
        items = [
            fc
            for fc in self.snapshot().forecasts.values()
            if self._matches_forecast(fc, facility_id, medicine_id, risk)
        ]
        return sorted(items, key=self._forecast_sort_key)

    @staticmethod
    def _matches_forecast(
        fc: ItemForecast,
        facility_id: str | None,
        medicine_id: str | None,
        risk: RiskLevel | None,
    ) -> bool:
        """Return True when `fc` satisfies all active forecast filters."""
        if facility_id is not None and fc.facility_id != facility_id:
            return False
        if medicine_id is not None and fc.medicine_id != medicine_id:
            return False
        return risk is None or fc.risk == risk

    @staticmethod
    def _forecast_sort_key(item: ItemForecast) -> tuple[float, str, str]:
        """Sort shortest days-to-stockout first."""
        days = item.days_to_stockout if item.days_to_stockout is not None else float("inf")
        return (days, item.facility_id, item.medicine_id)

    def list_expiry_risk(
        self, facility_id: str | None = None, medicine_id: str | None = None
    ) -> list[ExpiryAssessment]:
        """Return batch expiry assessments matching optional filters."""
        return [
            item
            for item in self.snapshot().expiry
            if (facility_id is None or item.facility_id == facility_id)
            and (medicine_id is None or item.medicine_id == medicine_id)
        ]

    def list_proposals(self, status: TransferStatus | None = None) -> list[TransferProposal]:
        """Return transfer proposals optionally filtered by status."""
        items = self.snapshot().proposals
        return items if status is None else [item for item in items if item.status == status]

    def list_procurement(self) -> list[ProcurementRecommendation]:
        """Return procurement recommendations from the current snapshot."""
        return self.snapshot().procurement

    def get_dashboard_summary(self) -> DashboardSummary:
        """Return cached regional KPIs."""
        return self.snapshot().summary

    def build_insight_request(self, facility_id: str, medicine_id: str) -> InsightRequest:
        """Assemble the immutable request object needed to explain one pair."""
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
        return InsightRequest(
            facility,
            medicine,
            snap.forecasts[(facility.id, medicine.id)],
            snap.forecasts,
            self._repo.list_facilities(),
            self._repo.list_batches(),
            snap.proposals,
            proc,
            snap.as_of,
            self._params.transfer,
            self._settings,
        )

    def get_insight(self, facility_id: str, medicine_id: str) -> Insight:
        """Build or enhance the decision explanation for one facility-medicine pair."""
        return build_insight(self.build_insight_request(facility_id, medicine_id))

    def ask(self, query: str) -> Insight:
        """Answer a natural-language supply question over the current snapshot."""
        snap = self.snapshot()
        ctx = AskContext(
            query=query,
            forecasts=snap.forecasts,
            expiry=snap.expiry,
            proposals=snap.proposals,
            procurement=snap.procurement,
            summary=snap.summary,
            facilities=self._repo.list_facilities(),
            medicines=self._repo.list_medicines(),
            batches=self._repo.list_batches(),
            transfer_limits=self._params.transfer,
            settings=self._settings,
        )
        return answer_query(ctx)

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
        """Run a non-mutating what-if surge and return simulated forecast, proposals, and deltas."""
        if extra_units_per_day <= 0:
            raise DomainValidationError("extra_units_per_day must be positive.")
        if not 1 <= days <= MAX_SPIKE_DAYS:
            raise DomainValidationError(f"days must be between 1 and {MAX_SPIKE_DAYS}.")
        self._repo.get_facility(facility_id)
        self._repo.get_medicine(medicine_id)
        baseline = self.snapshot()
        overlaid = self._overlay_consumption((facility_id, medicine_id), extra_units_per_day, days)
        sim_snap = self._build_snapshot(baseline.version, overlaid)
        fc = sim_snap.forecasts[(facility_id, medicine_id)]
        logger.info("What-if spike on %s/%s -> risk=%s", facility_id, medicine_id, fc.risk.value)
        return SpikeResult(
            facility_id=facility_id,
            medicine_id=medicine_id,
            units_injected=extra_units_per_day * days,
            days=days,
            simulated_only=True,
            risk=fc.risk,
            days_to_stockout=fc.days_to_stockout,
            stockout_date=fc.stockout_date,
            forecast=fc,
            proposals=sim_snap.proposals,
            kpi_deltas=_compute_kpi_deltas(baseline.summary, sim_snap.summary),
        )

    def _overlay_consumption(
        self, pair: tuple[str, str], extra_units_per_day: int, days: int
    ) -> list[ConsumptionRecord]:
        """Return a new consumption list with simulated spike demand overlaid."""
        facility_id, medicine_id = pair
        table: dict[tuple[str, str, date], int] = {
            (r.facility_id, r.medicine_id, r.day): r.quantity for r in self._repo.list_consumption()
        }
        as_of = self._clock.today()
        for offset in range(1, days + 1):
            key = (facility_id, medicine_id, as_of - timedelta(days=offset))
            table[key] = table.get(key, 0) + extra_units_per_day
        rows = [
            ConsumptionRecord(facility_id=f, medicine_id=m, day=d, quantity=q)
            for (f, m, d), q in table.items()
            if q > 0
        ]
        return sorted(rows, key=lambda row: (row.day, row.facility_id, row.medicine_id))


def _compute_kpi_deltas(baseline: DashboardSummary, simulated: DashboardSummary) -> KpiDelta:
    """Compute signed KPI differences between a simulated scenario and baseline."""
    return KpiDelta(
        items_at_risk_delta=simulated.items_at_risk - baseline.items_at_risk,
        critical_items_delta=simulated.critical_items - baseline.critical_items,
        high_items_delta=simulated.high_items - baseline.high_items,
        stockouts_addressable_delta=(
            simulated.stockouts_addressable - baseline.stockouts_addressable
        ),
        wastage_avoided_units_delta=(
            simulated.wastage_avoided_units - baseline.wastage_avoided_units
        ),
        open_proposals_delta=simulated.open_proposals - baseline.open_proposals,
    )
