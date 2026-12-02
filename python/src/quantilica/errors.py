"""Erros do SDK: Problem Details (RFC 9457) da API v2 viram exceções tipadas."""

from __future__ import annotations

from typing import Any

PROBLEM_TYPE_BASE = "https://docs.quantilica.com/problems/"


class QuantilicaError(Exception):
    """Resposta de erro da API (``application/problem+json``)."""

    def __init__(
        self,
        status: int,
        *,
        problem_type: str = "",
        title: str = "",
        detail: str = "",
        instance: str | None = None,
        retry_after: float | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{status} {title or problem_type}: {detail}".strip())
        self.status = status
        self.problem_type = problem_type
        self.title = title
        self.detail = detail
        self.instance = instance
        self.retry_after = retry_after
        self.extra = extra or {}

    @property
    def problem(self) -> dict[str, Any]:
        """Corpo Problem Details reconstruído (inclui campos extras)."""
        return {
            "type": PROBLEM_TYPE_BASE + self.problem_type,
            "title": self.title,
            "status": self.status,
            "detail": self.detail,
            "instance": self.instance,
            **self.extra,
        }


class InsufficientScopeError(QuantilicaError):
    """403 ``insufficient-scope``; ``required_scope`` indica o escopo faltante."""

    @property
    def required_scope(self) -> str | None:
        return self.extra.get("required_scope")


class NotFoundError(QuantilicaError):
    """404 ``not-found``."""


class InvalidParameterError(QuantilicaError):
    """400 ``invalid-parameter`` / ``invalid-qsid`` / ``batch-too-large``."""


class VintageNotSupportedError(QuantilicaError):
    """400 ``vintage-nao-suportado``: a fonte da série não guarda revisões."""


class VintageCoverageError(QuantilicaError):
    """400 ``vintage-sem-cobertura``: o instante pedido é anterior ao histórico.

    ``coverage_start`` é o início da cobertura (ISO 8601 UTC) ou ``None`` quando a
    fonte ainda não tem cobertura; ``vintage`` é o instante pedido, já normalizado.
    """

    @property
    def coverage_start(self) -> str | None:
        return self.extra.get("coverage_start")

    @property
    def vintage(self) -> str | None:
        return self.extra.get("vintage")


class VintageTooRecentError(QuantilicaError):
    """400 ``vintage-recente``: o instante pedido é mais novo que ``agora - margem``.

    ``latest_allowed`` é o último instante aceito (ISO 8601 UTC); ``vintage`` é o
    instante pedido, já normalizado. O estado atual obtém-se SEM o parâmetro
    ``vintage``.
    """

    @property
    def latest_allowed(self) -> str | None:
        return self.extra.get("latest_allowed")

    @property
    def vintage(self) -> str | None:
        return self.extra.get("vintage")


class PlanUpgradeRequiredError(QuantilicaError):
    """403 ``plan-upgrade-required``: o plano não inclui o recurso (ex. ``vintage``)."""

    @property
    def plan(self) -> str | None:
        return self.extra.get("plan")

    @property
    def entitlement(self) -> str | None:
        return self.extra.get("entitlement")


class PayloadTooLargeError(QuantilicaError):
    """413 ``payload-too-large``: a consulta passa dos tetos (leituras, linhas)."""


class ServiceUnavailableError(QuantilicaError):
    """503 ``service-unavailable``: a leitura passou do tempo (``retry_after``)."""


class RateLimitError(QuantilicaError):
    """429 ``rate-limit-exceeded`` após esgotar as tentativas."""


class QuotaExceededError(QuantilicaError):
    """429 ``quota-exceeded``: cota mensal esgotada (nunca reexecutada)."""


_BY_TYPE: dict[str, type[QuantilicaError]] = {
    "insufficient-scope": InsufficientScopeError,
    "not-found": NotFoundError,
    "invalid-parameter": InvalidParameterError,
    "invalid-qsid": InvalidParameterError,
    "batch-too-large": InvalidParameterError,
    "rate-limit-exceeded": RateLimitError,
    "quota-exceeded": QuotaExceededError,
    "payload-too-large": PayloadTooLargeError,
    "service-unavailable": ServiceUnavailableError,
    "vintage-nao-suportado": VintageNotSupportedError,
    "vintage-sem-cobertura": VintageCoverageError,
    "vintage-recente": VintageTooRecentError,
    "plan-upgrade-required": PlanUpgradeRequiredError,
}


def error_from_response(
    status: int, body: Any, retry_after: float | None
) -> QuantilicaError:
    """Constrói a exceção a partir do status e do corpo (dict Problem Details)."""
    body = body if isinstance(body, dict) else {}
    ptype = str(body.get("type", "")).removeprefix(PROBLEM_TYPE_BASE)
    known = {"type", "title", "status", "detail", "instance"}
    cls = _BY_TYPE.get(ptype, QuantilicaError)
    if cls is QuantilicaError and status == 429:
        cls = RateLimitError
    return cls(
        status,
        problem_type=ptype,
        title=str(body.get("title", "")),
        detail=str(body.get("detail", "")),
        instance=body.get("instance"),
        retry_after=retry_after,
        extra={k: v for k, v in body.items() if k not in known},
    )
