"""SDK oficial Python da API v2 da Quantilica."""

from quantilica._version import __version__
from quantilica.client import (
    AsyncQuantilica,
    BatchResult,
    ObservationsResult,
    Quantilica,
    RevisionsResult,
)
from quantilica.errors import (
    InsufficientScopeError,
    InvalidParameterError,
    NotFoundError,
    PayloadTooLargeError,
    PlanUpgradeRequiredError,
    QuantilicaError,
    QuotaExceededError,
    RateLimitError,
    ServiceUnavailableError,
    VintageCoverageError,
    VintageNotSupportedError,
    VintageTooRecentError,
)

__all__ = [
    "__version__",
    "AsyncQuantilica",
    "BatchResult",
    "InsufficientScopeError",
    "InvalidParameterError",
    "NotFoundError",
    "ObservationsResult",
    "PayloadTooLargeError",
    "PlanUpgradeRequiredError",
    "Quantilica",
    "QuantilicaError",
    "QuotaExceededError",
    "RateLimitError",
    "RevisionsResult",
    "ServiceUnavailableError",
    "VintageCoverageError",
    "VintageNotSupportedError",
    "VintageTooRecentError",
]
