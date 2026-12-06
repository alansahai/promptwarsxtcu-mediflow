"""In-memory stock store behind a small abstract interface.

The interface is what services depend on. Tests can substitute a fake, and the
clock stays outside this class so dates are injected by the caller.
"""

import threading
from abc import ABC, abstractmethod
from datetime import date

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


class AbstractRepository(ABC):
    """Read and write model for the simulated network."""

    @abstractmethod
    def version(self) -> int:
        """Return a counter that increases on every mutation.

        Returns:
            The current data version. Caches key on this.
        """

    @abstractmethod
    def list_facilities(self) -> list[Facility]:
        """Return facilities in catalogue order.

        Returns:
            A copy of the facility list.
        """

    @abstractmethod
    def list_medicines(self) -> list[Medicine]:
        """Return medicines in catalogue order.

        Returns:
            A copy of the medicine list.
        """

    @abstractmethod
    def list_batches(self) -> list[StockBatch]:
        """Return every batch, including expired and zero-quantity lots.

        Returns:
            A copy of the batch list.
        """

    @abstractmethod
    def list_inbound(self) -> list[InboundOrder]:
        """Return purchase orders and approved transfers still in transit.

        Returns:
            A copy of the inbound list.
        """

    @abstractmethod
    def list_consumption(self) -> list[ConsumptionRecord]:
        """Return non-zero consumption rows.

        Returns:
            Rows sorted by day, facility, and medicine.
        """

    @abstractmethod
    def get_facility(self, facility_id: str) -> Facility:
        """Return one facility.

        Args:
            facility_id: Facility code.

        Returns:
            The facility.

        Raises:
            NotFoundError: If the code is unknown.
        """

    @abstractmethod
    def get_medicine(self, medicine_id: str) -> Medicine:
        """Return one medicine.

        Args:
            medicine_id: Medicine code.

        Returns:
            The medicine.

        Raises:
            NotFoundError: If the code is unknown.
        """

    @abstractmethod
    def add_consumption(self, facility_id: str, medicine_id: str, day: date, quantity: int) -> None:
        """Add units to the consumption already recorded on a day.

        Args:
            facility_id: Facility that dispensed the extra units.
            medicine_id: Medicine dispensed.
            day: Day to add the units to.
            quantity: Extra units. Zero is ignored. Negative is rejected.

        Raises:
            DomainValidationError: If the quantity is negative.
            NotFoundError: If the facility or medicine does not exist.
        """

    @abstractmethod
    def deduct_batch(self, batch_id: str, quantity: int) -> StockBatch:
        """Remove units from a batch.

        Args:
            batch_id: Batch to reduce.
            quantity: Units to remove.

        Returns:
            The batch after the deduction.

        Raises:
            DomainValidationError: If the quantity is not positive.
            NotFoundError: If the batch does not exist.
            ConflictError: If the batch does not have enough units.
        """

    @abstractmethod
    def add_batch(self, batch: StockBatch) -> None:
        """Receive a new batch onto a facility's shelf.

        Args:
            batch: The batch to store.

        Raises:
            ConflictError: If the batch id already exists.
            NotFoundError: If the facility or medicine does not exist.
        """

    @abstractmethod
    def add_inbound(self, order: InboundOrder) -> None:
        """Record stock that is on the way.

        Args:
            order: In-transit order.

        Raises:
            ConflictError: If the order id already exists.
            NotFoundError: If the facility or medicine does not exist.
        """

    @abstractmethod
    def list_decided_proposals(self) -> list[TransferProposal]:
        """Return approved and rejected proposals in decision order.

        Returns:
            Copy of decided proposals.
        """

    @abstractmethod
    def get_decided_proposal(self, proposal_id: str) -> TransferProposal | None:
        """Return a previously approved or rejected proposal, if any.

        Args:
            proposal_id: Proposal identifier.

        Returns:
            The decided proposal, or None if not yet decided.
        """

    @abstractmethod
    def save_decided_proposal(
        self, proposal: TransferProposal, reject_pair_key: str | None = None
    ) -> None:
        """Persist an approved or rejected proposal and optionally block its pair key.

        Args:
            proposal: Proposal with updated status and audit trail.
            reject_pair_key: Pair key to suppress from future proposals on rejection.
        """

    @abstractmethod
    def list_rejected_pairs(self) -> set[str]:
        """Return pair keys that have been rejected by an authorised reviewer.

        Returns:
            Set of rejected pair keys.
        """


class InMemoryRepository(AbstractRepository):
    """Thread-safe repository initialised from a seed bundle.

    Args:
        seed: Immutable opening network.
    """

    def __init__(self, seed: SeedBundle) -> None:
        self._lock = threading.RLock()
        self._facilities = list(seed.facilities)
        self._medicines = list(seed.medicines)
        self._facility_index = {item.id: item for item in self._facilities}
        self._medicine_index = {item.id: item for item in self._medicines}
        self._batches = list(seed.batches)
        self._inbound = list(seed.inbound)
        self._consumption: dict[tuple[str, str, date], int] = {}
        for row in seed.consumption:
            key = (row.facility_id, row.medicine_id, row.day)
            self._consumption[key] = self._consumption.get(key, 0) + row.quantity
        self._version = 1
        self._sequence = 0
        self._decided_proposals: dict[str, TransferProposal] = {}
        self._rejected_pairs: set[str] = set()

    def version(self) -> int:
        """Return the mutation counter.

        Returns:
            The current version.
        """
        with self._lock:
            return self._version

    def list_facilities(self) -> list[Facility]:
        """Return a copy of the facilities.

        Returns:
            Facilities in seed order.
        """
        with self._lock:
            return list(self._facilities)

    def list_medicines(self) -> list[Medicine]:
        """Return a copy of the medicines.

        Returns:
            Medicines in seed order.
        """
        with self._lock:
            return list(self._medicines)

    def list_batches(self) -> list[StockBatch]:
        """Return a copy of the batches.

        Returns:
            All batches.
        """
        with self._lock:
            return list(self._batches)

    def list_inbound(self) -> list[InboundOrder]:
        """Return a copy of in-transit orders.

        Returns:
            All inbound orders.
        """
        with self._lock:
            return list(self._inbound)

    def list_consumption(self) -> list[ConsumptionRecord]:
        """Return non-zero consumption sorted for stable output.

        Returns:
            Consumption records.
        """
        with self._lock:
            items = [
                ConsumptionRecord(facility_id=fac, medicine_id=med, day=day, quantity=qty)
                for (fac, med, day), qty in self._consumption.items()
                if qty > 0
            ]
        return sorted(items, key=lambda row: (row.day, row.facility_id, row.medicine_id))

    def get_facility(self, facility_id: str) -> Facility:
        """Return a facility or raise a clear not-found error.

        Args:
            facility_id: Facility code.

        Returns:
            The facility.

        Raises:
            NotFoundError: If the code is unknown.
        """
        with self._lock:
            found = self._facility_index.get(facility_id)
        if found is None:
            raise NotFoundError(f"Facility {facility_id} was not found.")
        return found

    def get_medicine(self, medicine_id: str) -> Medicine:
        """Return a medicine or raise a clear not-found error.

        Args:
            medicine_id: Medicine code.

        Returns:
            The medicine.

        Raises:
            NotFoundError: If the code is unknown.
        """
        with self._lock:
            found = self._medicine_index.get(medicine_id)
        if found is None:
            raise NotFoundError(f"Medicine {medicine_id} was not found.")
        return found

    def add_consumption(self, facility_id: str, medicine_id: str, day: date, quantity: int) -> None:
        """Add dispensed units onto one day.

        Args:
            facility_id: Facility code.
            medicine_id: Medicine code.
            day: Day to update.
            quantity: Extra units.

        Raises:
            DomainValidationError: If the quantity is negative.
            NotFoundError: If the facility or medicine does not exist.
        """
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
        """Remove units from a batch and bump the data version.

        Args:
            batch_id: Batch identifier.
            quantity: Units to remove.

        Returns:
            The updated batch.

        Raises:
            DomainValidationError: If the quantity is not positive.
            NotFoundError: If the batch does not exist.
            ConflictError: If the remaining quantity is too small.
        """
        if quantity <= 0:
            raise DomainValidationError("Deduction quantity must be positive.")
        with self._lock:
            for index, batch in enumerate(self._batches):
                if batch.id != batch_id:
                    continue
                if batch.quantity < quantity:
                    raise ConflictError(
                        f"Batch {batch.batch_number} has {batch.quantity} units, "
                        f"less than the {quantity} requested."
                    )
                updated = batch.model_copy(update={"quantity": batch.quantity - quantity})
                self._batches[index] = updated
                self._version += 1
                return updated
        raise NotFoundError(f"Batch {batch_id} was not found.")

    def add_batch(self, batch: StockBatch) -> None:
        """Store a received batch.

        Args:
            batch: Batch to add.

        Raises:
            ConflictError: If the id already exists.
            NotFoundError: If the facility or medicine does not exist.
        """
        self.get_facility(batch.facility_id)
        self.get_medicine(batch.medicine_id)
        with self._lock:
            if any(item.id == batch.id for item in self._batches):
                raise ConflictError(f"Batch {batch.id} already exists.")
            self._batches.append(batch)
            self._version += 1

    def add_inbound(self, order: InboundOrder) -> None:
        """Store an in-transit order.

        Args:
            order: Order to add.

        Raises:
            ConflictError: If the id already exists.
            NotFoundError: If the facility or medicine does not exist.
        """
        self.get_facility(order.facility_id)
        self.get_medicine(order.medicine_id)
        with self._lock:
            if any(item.id == order.id for item in self._inbound):
                raise ConflictError(f"Inbound order {order.id} already exists.")
            self._inbound.append(order)
            self._version += 1

    def next_batch_id(self) -> str:
        """Return a new batch id for stock received from an approved transfer.

        Returns:
            An id that does not collide with seeded batches.
        """
        with self._lock:
            self._sequence += 1
            return f"B-RCV-{self._sequence}"

    def list_decided_proposals(self) -> list[TransferProposal]:
        """Return approved and rejected proposals in decision order.

        Returns:
            Copy of decided proposals.
        """
        with self._lock:
            return list(self._decided_proposals.values())

    def get_decided_proposal(self, proposal_id: str) -> TransferProposal | None:
        """Return a previously approved or rejected proposal, if any.

        Args:
            proposal_id: Proposal identifier.

        Returns:
            The decided proposal, or None if not yet decided.
        """
        with self._lock:
            return self._decided_proposals.get(proposal_id)

    def save_decided_proposal(
        self, proposal: TransferProposal, reject_pair_key: str | None = None
    ) -> None:
        """Persist an approved or rejected proposal and optionally block its pair key.

        Args:
            proposal: Proposal with updated status and audit trail.
            reject_pair_key: Pair key to suppress on rejection.

        Raises:
            ConflictError: If the proposal was already decided.
        """
        with self._lock:
            if proposal.id in self._decided_proposals:
                existing = self._decided_proposals[proposal.id]
                raise ConflictError(f"Proposal {proposal.id} is already {existing.status.value}.")
            self._decided_proposals[proposal.id] = proposal
            if reject_pair_key is not None:
                self._rejected_pairs.add(reject_pair_key)
            self._version += 1

    def list_rejected_pairs(self) -> set[str]:
        """Return pair keys that have been rejected by an authorised reviewer.

        Returns:
            Copy of the rejected pair-key set.
        """
        with self._lock:
            return set(self._rejected_pairs)
