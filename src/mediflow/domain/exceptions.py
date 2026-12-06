"""Domain errors that the API maps to stable, non-leaking responses."""


class MediflowError(Exception):
    """Base error for expected MediFlow failures.

    Args:
        message: Safe, human-readable explanation with no internals.
    """

    code = "error"

    def __init__(self, message: str) -> None:
        """Store a safe, human-readable error message."""
        super().__init__(message)
        self.message = message


class NotFoundError(MediflowError):
    """Raised when a facility, medicine, batch, or proposal does not exist."""

    code = "not_found"


class ConflictError(MediflowError):
    """Raised when a status change or stock move is no longer valid."""

    code = "conflict"


class DomainValidationError(MediflowError):
    """Raised when an input breaks a domain rule Pydantic did not cover."""

    code = "validation_error"


class RateLimitError(MediflowError):
    """Raised when a caller exceeds the mutation rate limit."""

    code = "rate_limited"


class PayloadTooLargeError(MediflowError):
    """Raised when a request body exceeds the configured byte limit."""

    code = "payload_too_large"
