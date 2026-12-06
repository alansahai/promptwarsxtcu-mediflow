"""Domain enumerations shared across models, services, and API schemas."""

from enum import Enum


class FacilityType(str, Enum):
    """Kind of supply point in the regional network."""

    HOSPITAL = "HOSPITAL"
    PHC = "PHC"
    PHARMACY = "PHARMACY"


class RiskLevel(str, Enum):
    """How soon usable stock is projected to run out."""

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class ExpiryAction(str, Enum):
    """What to do with a batch that may not be used before it expires."""

    USE_FIRST = "FEFO"
    TRANSFER = "TRANSFER"
    DISCOUNT_OR_RETURN = "DISCOUNT_OR_RETURN"
    MONITOR = "MONITOR"


class TransferStatus(str, Enum):
    """Approval state of a redistribution proposal."""

    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class RecommendedAction(str, Enum):
    """Action that most reduces shortage or wastage risk."""

    TRANSFER = "TRANSFER"
    PROCURE = "PROCURE"
    BOTH = "BOTH"
    MONITOR = "MONITOR"


class Urgency(str, Enum):
    """How quickly a purchase order needs to be placed."""

    IMMEDIATE = "IMMEDIATE"
    SOON = "SOON"
    PLANNED = "PLANNED"


class InboundSource(str, Enum):
    """Why stock is on its way to a facility."""

    PURCHASE = "PURCHASE"
    TRANSFER = "TRANSFER"
