"""API request and response schemas with strict validation."""

from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from mediflow.config import (
    FACILITY_ID_PATTERN,
    MAX_SPIKE_DAYS,
    MAX_SPIKE_UNITS_PER_DAY,
    MEDICINE_ID_PATTERN,
    REASON_MAX_LENGTH,
    REASON_MIN_LENGTH,
    REVIEWER_PATTERN,
)

ItemT = TypeVar("ItemT")


class ApiErrorDetail(BaseModel):
    """Consistent error body returned for all handled failures."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    code: str
    message: str


class ApiErrorResponse(BaseModel):
    """Top-level error envelope."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    error: ApiErrorDetail


class PaginatedResponse(BaseModel, Generic[ItemT]):
    """Paged collection wrapper."""

    model_config = ConfigDict(frozen=True)
    items: list[ItemT]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class TransferDecisionRequest(BaseModel):
    """Payload to approve or reject a pending transfer proposal."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    reviewer: str = Field(pattern=REVIEWER_PATTERN)
    reason: str = Field(min_length=REASON_MIN_LENGTH, max_length=REASON_MAX_LENGTH)

    @field_validator("reviewer", "reason", mode="before")
    @classmethod
    def _strip_whitespace(cls, value: object) -> object:
        """Trim surrounding whitespace before length and pattern validation."""
        if isinstance(value, str):
            return value.strip()
        return value


class SpikeSimulationRequest(BaseModel):
    """Payload to inject a temporary consumption surge for a facility-medicine pair."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    facility_id: str = Field(pattern=FACILITY_ID_PATTERN)
    medicine_id: str = Field(pattern=MEDICINE_ID_PATTERN)
    extra_units_per_day: int = Field(ge=1, le=MAX_SPIKE_UNITS_PER_DAY)
    days: int = Field(default=3, ge=1, le=MAX_SPIKE_DAYS)
