"""Thread-safe in-memory repository implementing AbstractRepository."""

import threading
from datetime import date

from mediflow.data.interface import AbstractRepository
from mediflow.data.seed import SeedBundle
from mediflow.domain.exceptions import ConflictError, DomainValidationError, NotFoundError
from mediflow.domain.models import (
    ConsumptionRecord,
    Facility,
    InboundOrder,
    Medicine,
    StockBatch,
    TransferProposal,
)

__all__ = ["AbstractRepository", "InMemoryRepository"]


class InMemoryRepository(AbstractRepository):
    """Thread-safe repository initialised from a seed bundle."""

    def __init__(self, seed: SeedBundle) -> None:
        """Initialise mutable indices and stock tables from `seed`."""
        self._lock = threading.RLock()
        self._facilities = list(seed.facilities)
        self._medicines = list(seed.medicines)
        self._facility_index = {item.id: item for item in self._facilities}
        self._medicine_index = {item.id: item for item in self._medicines}
        self._batches = list(seed.batches)
        self._inbound = list(seed.inbound)
        self._consumption = self._index_consumption(seed.consumption)
        self._version = 1
        self._sequence = 0
        self._decided_proposals: dict[str, TransferProposal] = {}
        self._rejected_pairs: set[str] = set()

    @staticmethod
    def _index_consumption(
        records: tuple[ConsumptionRecord, ...],
    ) -> dict[tuple[str, str, date], int]:
        """Aggregate initial consumption records into a mutable lookup map."""
        table: dict[tuple[str, str, date], int] = {}
        for row in records:
            key = (row.facility_id, row.medicine_id, row.day)
            table[key] = table.get(key, 0) + row.quantity
        return table

    def version(self) -> int:
        """Return the mutation counter."""
        with self._lock:
            return self._version

    def list_facilities(self) -> list[Facility]:
        """Return a copy of the facilities."""
        with self._lock:
            return list(self._facilities)

    def list_medicines(self) -> list[Medicine]:
        """Return a copy of the medicines."""
        with self._lock:
            return list(self._medicines)

    def list_batches(self) -> list[StockBatch]:
        """Return a copy of the batches."""
        with self._lock:
            return list(self._batches)

    def list_inbound(self) -> list[InboundOrder]:
        """Return a copy of in-transit orders."""
        with self._lock:
            return list(self._inbound)

    def list_consumption(self) -> list[ConsumptionRecord]:
        """Return non-zero consumption sorted for stable output."""
        with self._lock:
            items = [
                ConsumptionRecord(facility_id=fac, medicine_id=med, day=day, quantity=qty)
                for (fac, med, day), qty in self._consumption.items()
                if qty > 0
            ]
        return sorted(items, key=lambda row: (row.day, row.facility_id, row.medicine_id))

    def get_facility(self, facility_id: str) -> Facility:
        """Return a facility or raise NotFoundError."""
        with self._lock:
            found = self._facility_index.get(facility_id)
        if found is None:
            raise NotFoundError(f"Facility {facility_id} was not found.")
        return found

    def get_medicine(self, medicine_id: str) -> Medicine:
        """Return a medicine or raise NotFoundError."""
        with self._lock:
            found = self._medicine_index.get(medicine_id)
        if found is None:
            raise NotFoundError(f"Medicine {medicine_id} was not found.")
        return found

    def add_consumption(self, facility_id: str, medicine_id: str, day: date, quantity: int) -> None:
        """Add dispensed units onto one day."""
        if quantity < 0:
            raise DomainValidationError("Consumption quantity cannot be negative.")
        if quantity == 0:
            return
        self.get_facility(facility_id)
        self.get_medicine(medicine_id)
        key = (facility_id, medicine_id, day)
        with self._lock:
            self._consumption[key] = self._consumption.get(key, 0) + quantity
            self._version += 1

    def deduct_batch(self, batch_id: str, quantity: int) -> StockBatch:
        """Remove units from a batch and bump the data version."""
        if quantity <= 0:
            raise DomainValidationError("Deduction quantity must be positive.")
        with self._lock:
            idx, batch = self._find_batch_locked(batch_id)
            if batch.quantity < quantity:
                raise ConflictError(
                    f"Batch {batch.batch_number} has {batch.quantity} units, "
                    f"less than the {quantity} requested."
                )
            updated = batch.model_copy(update={"quantity": batch.quantity - quantity})
            self._batches[idx] = updated
            self._version += 1
            return updated

    def _find_batch_locked(self, batch_id: str) -> tuple[int, StockBatch]:
        """Locate a batch index and model while holding `self._lock`."""
        for index, batch in enumerate(self._batches):
            if batch.id == batch_id:
                return index, batch
        raise NotFoundError(f"Batch {batch_id} was not found.")

    def add_batch(self, batch: StockBatch) -> None:
        """Store a received batch."""
        self.get_facility(batch.facility_id)
        self.get_medicine(batch.medicine_id)
        with self._lock:
            if any(item.id == batch.id for item in self._batches):
                raise ConflictError(f"Batch {batch.id} already exists.")
            self._batches.append(batch)
            self._version += 1

    def add_inbound(self, order: InboundOrder) -> None:
        """Store an in-transit order."""
        self.get_facility(order.facility_id)
        self.get_medicine(order.medicine_id)
        with self._lock:
            if any(item.id == order.id for item in self._inbound):
                raise ConflictError(f"Inbound order {order.id} already exists.")
            self._inbound.append(order)
            self._version += 1

    def next_batch_id(self) -> str:
        """Return a new batch id for stock received from an approved transfer."""
        with self._lock:
            self._sequence += 1
            return f"B-RCV-{self._sequence}"

    def list_decided_proposals(self) -> list[TransferProposal]:
        """Return approved and rejected proposals in decision order."""
        with self._lock:
            return list(self._decided_proposals.values())

    def get_decided_proposal(self, proposal_id: str) -> TransferProposal | None:
        """Return a previously approved or rejected proposal, if any."""
        with self._lock:
            return self._decided_proposals.get(proposal_id)

    def save_decided_proposal(
        self, proposal: TransferProposal, reject_pair_key: str | None = None
    ) -> None:
        """Persist an approved or rejected proposal and optionally block its lane."""
        with self._lock:
            if proposal.id in self._decided_proposals:
                existing = self._decided_proposals[proposal.id]
                raise ConflictError(f"Proposal {proposal.id} is already {existing.status.value}.")
            self._decided_proposals[proposal.id] = proposal
            if reject_pair_key is not None:
                self._rejected_pairs.add(reject_pair_key)
            self._version += 1

    def list_rejected_pairs(self) -> set[str]:
        """Return lane keys rejected by an authorised reviewer."""
        with self._lock:
            return set(self._rejected_pairs)
