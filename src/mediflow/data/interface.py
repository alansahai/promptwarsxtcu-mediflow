"""Abstract repository contract for the simulated supply network."""

from abc import ABC, abstractmethod
from datetime import date

from mediflow.domain.models import (
    ConsumptionRecord,
    Facility,
    InboundOrder,
    Medicine,
    StockBatch,
    TransferProposal,
)


class AbstractRepository(ABC):
    """Read and write contract for the simulated network."""

    @abstractmethod
    def version(self) -> int:
        """Return a counter that increases on every mutation."""

    @abstractmethod
    def list_facilities(self) -> list[Facility]:
        """Return facilities in catalogue order."""

    @abstractmethod
    def list_medicines(self) -> list[Medicine]:
        """Return medicines in catalogue order."""

    @abstractmethod
    def list_batches(self) -> list[StockBatch]:
        """Return every batch, including expired and zero-quantity lots."""

    @abstractmethod
    def list_inbound(self) -> list[InboundOrder]:
        """Return purchase orders and approved transfers still in transit."""

    @abstractmethod
    def list_consumption(self) -> list[ConsumptionRecord]:
        """Return non-zero consumption rows sorted for determinism."""

    @abstractmethod
    def get_facility(self, facility_id: str) -> Facility:
        """Return one facility or raise NotFoundError."""

    @abstractmethod
    def get_medicine(self, medicine_id: str) -> Medicine:
        """Return one medicine or raise NotFoundError."""

    @abstractmethod
    def add_consumption(self, facility_id: str, medicine_id: str, day: date, quantity: int) -> None:
        """Add dispensed units onto one day."""

    @abstractmethod
    def deduct_batch(self, batch_id: str, quantity: int) -> StockBatch:
        """Remove units from a batch."""

    @abstractmethod
    def add_batch(self, batch: StockBatch) -> None:
        """Receive a new batch onto a facility's shelf."""

    @abstractmethod
    def add_inbound(self, order: InboundOrder) -> None:
        """Record stock that is on the way."""

    @abstractmethod
    def list_decided_proposals(self) -> list[TransferProposal]:
        """Return approved and rejected proposals in decision order."""

    @abstractmethod
    def get_decided_proposal(self, proposal_id: str) -> TransferProposal | None:
        """Return a previously approved or rejected proposal, if any."""

    @abstractmethod
    def save_decided_proposal(
        self, proposal: TransferProposal, reject_pair_key: str | None = None
    ) -> None:
        """Persist an approved or rejected proposal and optionally block its lane."""

    @abstractmethod
    def list_rejected_pairs(self) -> set[str]:
        """Return lane keys rejected by an authorised reviewer."""
