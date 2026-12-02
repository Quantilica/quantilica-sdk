"""SDK oficial Python da API v2 da Quantilica (``quantilica.api``)."""

from quantilica.api._version import __version__
from quantilica.api.client import (
    AsyncQuantilica,
    BatchResult,
    ObservationsResult,
    Quantilica,
    RevisionsResult,
)
from quantilica.api.errors import (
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
