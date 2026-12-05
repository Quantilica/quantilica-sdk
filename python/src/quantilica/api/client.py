"""Clientes síncrono (:class:`Quantilica`) e assíncrono (:class:`AsyncQuantilica`).

Política comum (:class:`_Policy`): autenticação Bearer, cache HTTP em memória
com ``ETag``/``If-None-Match`` e *retry* em 429 respeitando ``Retry-After``
(com *backoff* exponencial quando o cabeçalho está ausente). Cota mensal
esgotada (``quota-exceeded``) nunca é reexecutada.
"""

from __future__ import annotations

import asyncio
import csv
import datetime as dt
import email.utils
import io
import json
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from quantilica.api._version import __version__
from quantilica.api.errors import PROBLEM_TYPE_BASE, error_from_response

DEFAULT_BASE_URL = "https://quantilica.com/api/v2"
PAGE_MAX = 10_000
_RAW_FORMATS = ("csv", "parquet")
SDMX_FORMAT = "sdmx-json"
#: ``Accept`` das mensagens SDMX-JSON 2.1.0 (dado e estrutura).
SDMX_DATA_ACCEPT = "application/vnd.sdmx.data+json; version=2.1.0"
SDMX_STRUCTURE_ACCEPT = "application/vnd.sdmx.structure+json; version=2.1.0"
#: ``Accept`` do SDMX-CSV 2.0 de ``/sdmx/data`` (``format="csv"``).
SDMX_DATA_CSV_ACCEPT = "application/vnd.sdmx.data+csv; version=2.0.0"
SDMX_AGENCY = "QUANTILICA"


# ---------------------------------------------------------------------------
# resultados
# ---------------------------------------------------------------------------


@dataclass
class ObservationsResult:
    """Observações de uma série: linhas ``{"date", "value"}`` + ``meta``.

    Num conjunto publicado (``cs:``/``panel:``) as linhas não trazem ``date``: vêm no
    formato longo da API (``geo_id``, ``period``, ``value`` e as dimensões do conjunto).
    ``to_polars``, ``to_pandas`` e ``to_csv`` devolvem então essas colunas como vieram,
    com ``period`` em texto (``AAAA``, ``AAAA-MM``...) e ``value`` numérico.

    Com ``vintage``, ``meta`` traz ``vintage`` (o instante, em ISO UTC) e
    ``vintage_coverage_start`` (início da cobertura do histórico), expostos também
    como propriedades. Em ``csv``/``parquet`` o ``meta`` vem vazio.
    """

    rows: list[dict[str, Any]]
    meta: dict[str, Any] = field(default_factory=dict)
    raw: bytes | None = None
    format: str = "json"

    @property
    def vintage(self) -> str | None:
        """Instante (ISO UTC) lido; ``None`` quando não se pediu ``vintage``."""
        return self.meta.get("vintage")

    @property
    def vintage_coverage_start(self) -> str | None:
        """Início (ISO UTC) da cobertura do histórico de revisões da série."""
        return self.meta.get("vintage_coverage_start")

    def to_dict(self) -> dict[str, Any]:
        return {"data": self.rows, "meta": self.meta}

    def to_polars(self):
        import polars as pl

        if self.format == "parquet" and self.raw is not None:
            return pl.read_parquet(io.BytesIO(self.raw))
        if not self._is_date_value():
            frame = pl.DataFrame(
                {c: [r.get(c) for r in self.rows] for c in self._columns()},
                infer_schema_length=None,
            )
            if "value" in frame.columns:
                frame = frame.with_columns(pl.col("value").cast(pl.Float64))
            return frame
        return pl.DataFrame(
            {
                "date": [r["date"] for r in self.rows],
                "value": [r["value"] for r in self.rows],
            },
            schema={"date": pl.String, "value": pl.Float64},
        ).with_columns(pl.col("date").str.to_date())

    def to_pandas(self):
        return self.to_polars().to_pandas()

    def to_csv(self) -> str:
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        columns = ["date", "value"] if self._is_date_value() else self._columns()
        writer.writerow(columns)
        writer.writerows([r.get(c) for c in columns] for r in self.rows)
        return out.getvalue()

    def _is_date_value(self) -> bool:
        """Série simples (``date``/``value``); falso no formato longo dos conjuntos."""
        return all("date" in r for r in self.rows)

    def _columns(self) -> list[str]:
        """Colunas das linhas, na ordem em que aparecem."""
        return list(dict.fromkeys(k for r in self.rows for k in r))


#: Colunas opcionais: só entram no frame quando alguma linha as traz (vendas e resgates
#: do Tesouro Direto); sem elas, as colunas são exatamente ``_REVISION_COLUMNS``.
_REVISION_OPTIONAL = ("count", "unit_price", "quantity")

_REVISION_COLUMNS = (
    "entity",
    "period",
    "date",
    "date_end",
    "dimensions",
    "measure",
    "type",
    "previous_value",
    "value",
    "recorded_at",
    "origin",
)


@dataclass
class RevisionsResult:
    """Eventos de revisão de uma série (``GET /series/{qsid}/revisions``).

    Cada linha é um evento, do mais recente ao mais antigo: ``type``
    (``insert``/``update``/``delete``), ``previous_value``, ``value``,
    ``recorded_at`` (UTC) e ``origin``, mais a chave da observação conforme a
    fonte (``date``/``date_end``; ``entity``/``period``/``dimensions``/``measure``
    em painéis e cortes). ``meta["coverage_start"]`` é o início da cobertura.
    """

    rows: list[dict[str, Any]]
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def coverage_start(self) -> str | None:
        """Início (ISO UTC) do histórico completo; ``None`` = a fonte ainda não tem."""
        return self.meta.get("coverage_start")

    def to_dict(self) -> dict[str, Any]:
        return {"data": self.rows, "meta": self.meta}

    def to_polars(self):
        """Colunas estáveis (``_REVISION_COLUMNS``); ``dimensions`` vai como JSON.

        ``count``, ``unit_price`` e ``quantity`` (vendas e resgates do Tesouro Direto)
        entram depois das fixas, só quando alguma linha os traz.
        """
        import polars as pl

        def cell(row: dict[str, Any], col: str) -> Any:
            value = row.get(col)
            if col == "dimensions" and value is not None:
                return json.dumps(value, sort_keys=True, ensure_ascii=False)
            return value

        extra = {
            "count": pl.Int64,
            "unit_price": pl.Float64,
            "quantity": pl.Float64,
        }
        extra = {
            c: t
            for c, t in extra.items()
            if any(r.get(c) is not None for r in self.rows)
        }
        frame = pl.DataFrame(
            {c: [cell(r, c) for r in self.rows] for c in (*_REVISION_COLUMNS, *extra)},
            schema={
                "entity": pl.String,
                "period": pl.String,
                "date": pl.String,
                "date_end": pl.String,
                "dimensions": pl.String,
                "measure": pl.String,
                "type": pl.String,
                "previous_value": pl.Float64,
                "value": pl.Float64,
                "recorded_at": pl.String,
                "origin": pl.String,
                **extra,
            },
        )
        return frame.with_columns(
            pl.col("date").str.to_date(),
            pl.col("date_end").str.to_date(),
            pl.col("recorded_at").str.to_datetime(time_zone="UTC"),
        )

    def to_pandas(self):
        return self.to_polars().to_pandas()


@dataclass
class BatchResult:
    """Resposta de ``POST /series:batch``: uma entrada por QSID pedido."""

    items: list[dict[str, Any]]

    @property
    def found(self) -> list[str]:
        return [i["qsid"] for i in self.items if i.get("found")]

    @property
    def missing(self) -> list[str]:
        return [i["qsid"] for i in self.items if not i.get("found")]

    def to_dict(self) -> dict[str, Any]:
        return {i["qsid"]: i for i in self.items}

    def to_polars(self):
        """Formato longo: ``qsid, date, value``."""
        import polars as pl

        rows = [
            (i["qsid"], p["date"], p["value"])
            for i in self.items
            if i.get("found")
            for p in i.get("data", [])
        ]
        return pl.DataFrame(
            rows,
            schema={"qsid": pl.String, "date": pl.String, "value": pl.Float64},
            orient="row",
        ).with_columns(pl.col("date").str.to_date())

    def to_pandas(self):
        return self.to_polars().to_pandas()


# ---------------------------------------------------------------------------
# política HTTP compartilhada
# ---------------------------------------------------------------------------


@dataclass
class _Reply:
    status: int
    headers: dict[str, str]
    content: bytes

    def json(self) -> Any:
        return json.loads(self.content) if self.content else None


def _lower_headers(headers: Mapping[str, str]) -> dict[str, str]:
    return {k.lower(): v for k, v in headers.items()}


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        parsed = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        # Nem número nem data HTTP: sem dica do servidor, vale o recuo exponencial.
        return None
    return max(0.0, parsed.timestamp() - time.time())


def _clean(params: Mapping[str, Any] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in (params or {}).items():
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            out[key] = ",".join(str(v) for v in value)
            continue
        out[key] = value.isoformat() if hasattr(value, "isoformat") else str(value)
    return out


class _Policy:
    def __init__(
        self,
        api_key: str | None,
        *,
        max_retries: int,
        backoff_factor: float,
        max_backoff: float,
        cache: bool,
        cache_size: int,
        user_agent: str,
    ) -> None:
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor
        self.max_backoff = max_backoff
        self.cache_enabled = cache
        self.cache_size = cache_size
        self._cache: OrderedDict[tuple, _Reply] = OrderedDict()
        self.headers = {"Accept": "application/json", "User-Agent": user_agent}
        if api_key:
            self.headers["Authorization"] = f"Bearer {api_key}"

    def clear_cache(self) -> None:
        self._cache.clear()

    def key(
        self,
        method: str,
        path: str,
        params: dict[str, str],
        accept: str | None = None,
    ) -> tuple:
        # o mesmo endereço em JSON e em CSV (``/sdmx/data``) são respostas diferentes
        return (method, path, tuple(sorted(params.items())), accept)

    def request_headers(
        self,
        key: tuple,
        method: str,
        accept: str | None = None,
        auth: bool = True,
    ) -> dict[str, str]:
        headers = dict(self.headers)
        if accept:
            headers["Accept"] = accept
        if not auth:
            headers.pop("Authorization", None)
        use_cache = self.cache_enabled and method == "GET"
        cached = self._cache.get(key) if use_cache else None
        if cached is not None and (etag := cached.headers.get("etag")):
            headers["If-None-Match"] = etag
        return headers

    def delay(self, reply: _Reply, attempt: int) -> float | None:
        """Espera antes da próxima tentativa; ``None`` = não reexecutar."""
        if reply.status != 429 or attempt >= self.max_retries:
            return None
        body = _safe_json(reply)
        if str(body.get("type", "")).endswith("/quota-exceeded"):
            return None
        retry_after = _parse_retry_after(reply.headers.get("retry-after"))
        if retry_after is not None:
            return retry_after
        return min(self.max_backoff, self.backoff_factor * 2**attempt)

    def finish(self, key: tuple, method: str, reply: _Reply) -> _Reply:
        """304 → corpo em cache; 200 com ETag → guarda; ≥400 → exceção."""
        if reply.status == 304:
            cached = self._cache.get(key)
            if cached is None:  # pragma: no cover — servidor ignorou o cabeçalho
                raise error_from_response(304, {}, None)
            self._cache.move_to_end(key)
            return cached
        if reply.status >= 400:
            raise error_from_response(
                reply.status,
                _safe_json(reply),
                _parse_retry_after(reply.headers.get("retry-after")),
            )
        if self.cache_enabled and method == "GET" and "etag" in reply.headers:
            self._cache[key] = reply
            self._cache.move_to_end(key)
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)
        return reply


def _safe_json(reply: _Reply) -> dict[str, Any]:
    try:
        body = reply.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _to_reply(resp: Any) -> _Reply:
    return _Reply(
        int(resp.status_code), _lower_headers(resp.headers), bytes(resp.content)
    )


def _instant_param(value: Any, name: str) -> str | None:
    """``vintage``/``since``: ``str`` (repassada), ``date`` ou ``datetime`` com fuso.

    Um ``datetime`` sem fuso é ambíguo e levanta ``ValueError`` aqui, antes de qualquer
    requisição. Texto vazio vale ausente (como na API).
    """
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(
                f"{name} como datetime precisa de fuso (ex.: tzinfo=timezone.utc): "
                f"{value!r}"
            )
        return value.isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, str):
        return value.strip() or None
    raise TypeError(f"{name} deve ser str, date ou datetime; recebido {type(value)!r}")


def _obs_params(
    start,
    end,
    as_of,
    ops,
    fmt: str,
    limit: int | None,
    cursor: str | None,
    vintage=None,
) -> dict[str, str]:
    if fmt not in ("json", SDMX_FORMAT, *_RAW_FORMATS):
        raise ValueError(
            f"format deve ser json, csv, parquet ou sdmx-json; recebido {fmt!r}"
        )
    if fmt in _RAW_FORMATS and limit is None:
        limit = PAGE_MAX
    return _clean(
        {
            "start": start,
            "end": end,
            "as_of": as_of,
            "vintage": _instant_param(vintage, "vintage"),
            "ops": ops,
            "format": fmt,
            "limit": limit,
            "cursor": cursor,
        }
    )


def _rev_params(
    start, end, since, limit: int | None, cursor: str | None
) -> dict[str, str]:
    return _clean(
        {
            "start": start,
            "end": end,
            "since": _instant_param(since, "since"),
            "limit": limit,
            "cursor": cursor,
        }
    )


def _raw_result(reply: _Reply, fmt: str) -> ObservationsResult:
    if fmt == "csv":
        reader = csv.DictReader(io.StringIO(reply.content.decode("utf-8")))
        rows: list[dict[str, Any]] = [
            {**r, "value": float(r["value"]) if r.get("value") else None}
            for r in reader
        ]
    else:
        import polars as pl

        frame = pl.read_parquet(io.BytesIO(reply.content))
        if "date" in frame.columns:
            rows = [
                {"date": d.isoformat(), "value": v}
                for d, v in zip(frame["date"], frame["value"], strict=True)
            ]
        else:
            rows = frame.to_dicts()
    return ObservationsResult(rows, {}, raw=reply.content, format=fmt)


def _series_path(qsid: str) -> str:
    return f"/series/{quote(qsid, safe=':/')}"


def _structure_request(
    type: str,
    agency: str | None,
    id: str | None,
    version: str | None,
    references: str | Iterable[str] | None,
    detail: str | None,
    item: str | None,
) -> tuple[str, dict[str, str]]:
    """Caminho e query da consulta de estrutura (``/sdmx/structure/...``).

    Os segmentos seguem o SDMX REST 2.x (tipo, agência, id, versão e, nas codelists e
    nos concept schemes, o item); um segmento só vale se o anterior vier.
    """
    segments = [("type", type), ("agency", agency), ("id", id), ("version", version)]
    segments.append(("item", item))
    parts: list[str] = []
    missing: str | None = None
    for name, value in segments:
        if value is None:
            missing = missing or name
            continue
        if missing is not None:
            raise ValueError(f"{name} exige {missing}")
        text = str(value).strip()
        if not text or any(c in text for c in "/?# \t\n"):
            raise ValueError(f"{name} inválido: {value!r}")
        parts.append(text)
    path = "/sdmx/structure/" + "/".join(parts)
    return path, _clean({"references": references, "detail": detail})


def _structure_message(reply: _Reply) -> dict[str, Any]:
    """A mensagem de estrutura; consulta com curinga sem resultado (204) vira ``{}``."""
    return reply.json() or {}


_SDMX_DATA_FORMATS = ("json", "csv")
_SDMX_DIMENSION_AT_OBSERVATION = ("TIME_PERIOD", "AllDimensions")


def _sdmx_key(key: str | Iterable[Any] | None) -> str | None:
    """Chave SDMX (``M.SP+RJ.FATAL``): ``.`` entre as dimensões, ``+`` entre valores.

    Aceita o texto pronto ou uma sequência com um item por dimensão (``None`` ou ``"*"``
    é curinga; uma lista de valores vira ``A+B``). Chave vazia vale ausente (todas).
    """
    if key is None:
        return None
    if isinstance(key, str):
        text = key.strip()
    else:
        parts: list[str] = []
        for item in key:
            if item is None:
                parts.append("")
            elif isinstance(item, str):
                parts.append(item.strip())
            else:
                parts.append("+".join(str(v).strip() for v in item))
        text = ".".join(parts)
    if any(c in text for c in "/?# \t\n"):
        raise ValueError(f"key inválida: {key!r}")
    # só curingas (``""``, ``"."``, ``".."``): é o mesmo que não pedir chave
    return text if text.strip(".*") else None


def _sdmx_data_request(
    dataflow: str,
    key: str | Iterable[Any] | None,
    version: str | None,
    agency: str | None,
    start_period: Any,
    end_period: Any,
    first_n: int | None,
    last_n: int | None,
    dimension_at_observation: str | None,
    format: str,
) -> tuple[str, dict[str, str], str]:
    """Caminho, query e ``Accept`` da consulta de dados (``/sdmx/data/...``).

    O ``flowRef`` é o id do dataflow (``DF_<FONTE>__<SLUG>__<MEDIDA>``) ou
    ``agência,id,versão``; com ``version`` o SDK o monta com a ``agency``.
    """
    if format not in _SDMX_DATA_FORMATS:
        raise ValueError(f"format deve ser json ou csv; recebido {format!r}")
    flow = str(dataflow).strip()
    if not flow or any(c in flow for c in "/?# \t\n"):
        raise ValueError(f"dataflow inválido: {dataflow!r}")
    if version is not None:
        if "," in flow:
            raise ValueError(
                "version não se combina com um dataflow 'agência,id,versão'"
            )
        text = str(version).strip()
        if not text or any(c in text for c in "/?# ,\t\n"):
            raise ValueError(f"version inválida: {version!r}")
        flow = f"{(agency or SDMX_AGENCY).strip()},{flow},{text}"
    if first_n is not None and last_n is not None:
        raise ValueError("first_n e last_n são excludentes")
    for name, value in (("first_n", first_n), ("last_n", last_n)):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 1
        ):
            raise ValueError(f"{name} deve ser um inteiro >= 1; recebido {value!r}")
    if (
        dimension_at_observation is not None
        and dimension_at_observation not in _SDMX_DIMENSION_AT_OBSERVATION
    ):
        raise ValueError(
            "dimension_at_observation deve ser TIME_PERIOD ou AllDimensions; "
            f"recebido {dimension_at_observation!r}"
        )
    path = "/sdmx/data/" + quote(flow, safe=",_-.")
    if (text_key := _sdmx_key(key)) is not None:
        path += "/" + quote(text_key, safe=".+*,_-:")
    params = _clean(
        {
            "startPeriod": start_period,
            "endPeriod": end_period,
            "firstNObservations": first_n,
            "lastNObservations": last_n,
            "dimensionAtObservation": dimension_at_observation,
        }
    )
    accept = SDMX_DATA_CSV_ACCEPT if format == "csv" else SDMX_DATA_ACCEPT
    return path, params, accept


def _sdmx_data_message(reply: _Reply, format: str) -> dict[str, Any] | str:
    """A mensagem de dados (``dict``) ou o SDMX-CSV (``str``).

    Curinga sem observação (204) vira ``{}`` ou ``""``."""
    if format == "csv":
        return reply.content.decode("utf-8") if reply.content else ""
    return reply.json() or {}


_USER_AGENT = f"quantilica-python/{__version__}"


def _make_policy(api_key, **kw) -> _Policy:
    return _Policy(api_key, user_agent=_USER_AGENT, **kw)


# ---------------------------------------------------------------------------
# cliente síncrono
# ---------------------------------------------------------------------------


class SeriesRef:
    """Série identificada por QSID (``bcb:433``); métodos fazem as requisições."""

    def __init__(self, client: Quantilica, qsid: str) -> None:
        self._client = client
        self.qsid = qsid

    def metadata(self) -> dict[str, Any]:
        return self._client._get(_series_path(self.qsid)).json()

    def observations(
        self,
        *,
        start=None,
        end=None,
        as_of=None,
        ops: str | Iterable[str] | None = None,
        format: str = "json",
        limit: int | None = None,
        all_pages: bool = True,
        vintage=None,
    ) -> ObservationsResult | dict[str, Any]:
        """Observações da série (todas as páginas por padrão).

        ``as_of``: corte por data de referência; só as observações até o dia, com os
        valores atuais. ``vintage``: os valores como o portal os conhecia naquele
        instante (``AAAA-MM-DD`` = fim do dia em America/Sao_Paulo, ``date`` ou
        ``datetime`` com fuso); sem cobertura levanta :class:`VintageCoverageError`;
        mais novo que "agora menos a margem" (inclui ``vintage=<hoje>``),
        :class:`VintageTooRecentError`.

        ``format="sdmx-json"`` (``cs:``/``panel:`` de conjuntos publicados) devolve a
        mensagem de dados SDMX-JSON 2.1.0 como ``dict``, numa única requisição e sem
        paginação; as outras séries respondem 400 (:class:`InvalidParameterError`).
        """
        path = _series_path(self.qsid) + "/observations"
        cursor = None
        rows: list[dict[str, Any]] = []
        meta: dict[str, Any] = {}
        while True:
            params = _obs_params(start, end, as_of, ops, format, limit, cursor, vintage)
            if format == SDMX_FORMAT:
                return self._client._get(path, params, accept=SDMX_DATA_ACCEPT).json()
            reply = self._client._get(path, params)
            if format != "json":
                return _raw_result(reply, format)
            body = reply.json()
            rows.extend(body["data"])
            meta = body["meta"]
            cursor = meta.get("next_cursor")
            if not (all_pages and cursor):
                break
        return ObservationsResult(rows, meta)

    def revisions(
        self,
        *,
        start=None,
        end=None,
        since=None,
        limit: int | None = None,
        all_pages: bool = True,
    ) -> RevisionsResult:
        """Eventos de revisão da série, do mais recente ao mais antigo.

        ``start``/``end`` cortam a data de referência da observação; ``since``
        (``AAAA-MM-DD``, ``date`` ou ``datetime`` com fuso) o instante do registro.
        Segue o cursor até o fim, a menos que ``all_pages=False``.
        """
        path = _series_path(self.qsid) + "/revisions"
        cursor = None
        rows: list[dict[str, Any]] = []
        meta: dict[str, Any] = {}
        while True:
            reply = self._client._get(
                path, _rev_params(start, end, since, limit, cursor)
            )
            body = reply.json()
            rows.extend(body["data"])
            meta = body["meta"]
            cursor = meta.get("next_cursor")
            if not (all_pages and cursor):
                break
        return RevisionsResult(rows, meta)


class Quantilica:
    """Cliente síncrono da API v2.

    ``http_client`` aceita qualquer objeto com ``request(method, url, headers=,
    params=, json=)`` no estilo httpx (ex.: ``httpx2.Client`` ou o ``TestClient``
    do Starlette); por padrão cria um ``httpx2.Client``.
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        *,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        max_backoff: float = 60.0,
        cache: bool = True,
        cache_size: int = 256,
        timeout: float = 30.0,
        http_client: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._policy = _make_policy(
            api_key,
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            max_backoff=max_backoff,
            cache=cache,
            cache_size=cache_size,
        )
        self._sleep = sleep
        self._owns_http = http_client is None
        if http_client is None:
            import httpx2

            http_client = httpx2.Client(timeout=timeout)
        self._http = http_client

    def __enter__(self) -> Quantilica:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def clear_cache(self) -> None:
        self._policy.clear_cache()

    def _send(
        self, method, path, params=None, body=None, accept=None, auth=True
    ) -> _Reply:
        params = _clean(params)
        key = self._policy.key(method, path, params, accept)
        attempt = 0
        while True:
            resp = self._http.request(
                method,
                self.base_url + path,
                headers=self._policy.request_headers(key, method, accept, auth),
                params=params or None,
                json=body,
            )
            reply = _to_reply(resp)
            wait = self._policy.delay(reply, attempt)
            if wait is None:
                return self._policy.finish(key, method, reply)
            self._sleep(wait)
            attempt += 1

    def _get(
        self,
        path: str,
        params: dict[str, str] | None = None,
        accept: str | None = None,
        auth: bool = True,
    ) -> _Reply:
        return self._send("GET", path, params, accept=accept, auth=auth)

    def series(self, qsid: str) -> SeriesRef:
        return SeriesRef(self, qsid)

    def revisions(self, qsid: str, **kwargs: Any) -> RevisionsResult:
        """Atalho de ``series(qsid).revisions(...)``."""
        return self.series(qsid).revisions(**kwargs)

    def batch(self, qsids: Iterable[str], start=None, end=None) -> BatchResult:
        body = _batch_body(qsids, start, end)
        reply = self._send("POST", "/series:batch", body=body)
        return BatchResult(reply.json()["data"])

    def search(
        self,
        query: str = "",
        source: str | None = None,
        theme: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        params = {
            "q": query,
            "source": source,
            "theme": theme,
            "limit": limit,
            "offset": offset,
        }
        return self._get("/search", params).json()["data"]

    def releases(
        self, source: str | None = None, since=None, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        params = {"source": source, "since": since, "limit": limit, "offset": offset}
        return self._get("/releases", params).json()["data"]

    def structure(
        self,
        type: str,
        agency: str | None = SDMX_AGENCY,
        id: str | None = None,
        version: str | None = None,
        *,
        references: str | Iterable[str] | None = None,
        detail: str | None = None,
        item: str | None = None,
    ) -> dict[str, Any]:
        """Estrutura SDMX dos conjuntos publicados (``GET /sdmx/structure/...``).

        Rota aberta: funciona sem ``api_key`` e nunca envia credencial. ``type`` é
        ``datastructure``, ``dataflow``, ``codelist``, ``conceptscheme`` ou ``all``;
        ``agency`` é ``QUANTILICA``; ``id`` e ``version`` (``1.0``, ``~``, ``*``...)
        restringem o artefato; ``item`` (só codelist e concept scheme) traz só alguns
        itens; ``references`` (``children``, ``descendants``, ``all``...) e ``detail``
        (``full``, ``allstubs``...) seguem o SDMX REST 2.x. Devolve a mensagem
        SDMX-JSON de estrutura 2.1.0 como ``dict``; uma consulta com curinga que não
        casa nada (204) devolve ``{}``.
        """
        path, params = _structure_request(
            type, agency, id, version, references, detail, item
        )
        reply = self._get(path, params, accept=SDMX_STRUCTURE_ACCEPT, auth=False)
        return _structure_message(reply)

    def sdmx_data(
        self,
        dataflow: str,
        key: str | Iterable[Any] | None = None,
        version: str | None = None,
        *,
        agency: str | None = SDMX_AGENCY,
        start_period=None,
        end_period=None,
        first_n: int | None = None,
        last_n: int | None = None,
        dimension_at_observation: str | None = None,
        format: str = "json",
    ) -> dict[str, Any] | str:
        """Dados SDMX dos conjuntos publicados (``GET /sdmx/data/...``, SDMX REST).

        Mesma credencial, escopo e cota de ``series(...).observations()``; só os
        conjuntos publicados e de redistribuição livre. ``dataflow`` é o id do dataflow
        (``DF_<FONTE>__<SLUG>__<MEDIDA>``, ver ``structure("dataflow")``); com
        ``version`` o SDK monta ``agência,id,versão``. ``key`` é a chave SDMX
        (``"M.SP+RJ.FATAL"``: ``.`` entre as dimensões na ordem da DSD, ``+`` entre
        valores, vazio ou ``*`` como curinga) ou uma sequência com um item por
        dimensão (``["M", ["SP", "RJ"], "FATAL"]``; ``None`` é curinga); sem ``key``
        vale o dataflow inteiro, com a área de referência nas UFs. ``start_period`` e
        ``end_period`` (``AAAA``, ``AAAA-MM``, ``AAAA-MM-DD``, ``AAAA-Qn``,
        ``AAAA-Sn``) limitam o tempo; ``first_n``/``last_n`` recortam as observações
        de cada série; ``dimension_at_observation`` é ``"TIME_PERIOD"`` (séries) ou
        ``"AllDimensions"`` (visão plana).

        ``format="json"`` devolve a mensagem SDMX-JSON 2.1.0 como ``dict`` e
        ``format="csv"`` o SDMX-CSV 2.0 como ``str`` (``csv.DictReader`` ou
        ``polars.read_csv`` leem). Chave com curinga sem nenhuma observação (204)
        devolve ``{}`` (ou ``""``); chave concreta sem observações, dataflow que não
        existe e conjunto não público levantam ``NotFoundError``. Uma consulta que
        passa de 24 leituras (combinações de área e dimensões), de 200 mil
        observações ou dos tetos do conjunto levanta ``PayloadTooLargeError`` (413);
        passar do tempo da leitura, ``ServiceUnavailableError`` (503).
        """
        path, params, accept = _sdmx_data_request(
            dataflow,
            key,
            version,
            agency,
            start_period,
            end_period,
            first_n,
            last_n,
            dimension_at_observation,
            format,
        )
        reply = self._get(path, params, accept=accept)
        return _sdmx_data_message(reply, format)

    def dashboards(self, slug: str, data: bool = False) -> dict[str, Any]:
        suffix = "/data" if data else ""
        return self._get(f"/dashboards/{quote(slug, safe='')}{suffix}").json()


def _batch_body(qsids: Iterable[str], start, end) -> dict[str, Any]:
    body: dict[str, Any] = {"qsids": list(qsids)}
    body.update(_clean({"start": start, "end": end}))
    return body


# ---------------------------------------------------------------------------
# cliente assíncrono
# ---------------------------------------------------------------------------


class AsyncSeriesRef:
    def __init__(self, client: AsyncQuantilica, qsid: str) -> None:
        self._client = client
        self.qsid = qsid

    async def metadata(self) -> dict[str, Any]:
        return (await self._client._get(_series_path(self.qsid))).json()

    async def observations(
        self,
        *,
        start=None,
        end=None,
        as_of=None,
        ops: str | Iterable[str] | None = None,
        format: str = "json",
        limit: int | None = None,
        all_pages: bool = True,
        vintage=None,
    ) -> ObservationsResult | dict[str, Any]:
        """Observações da série (todas as páginas por padrão).

        ``as_of``: corte por data de referência; só as observações até o dia, com os
        valores atuais. ``vintage``: os valores como o portal os conhecia naquele
        instante (``AAAA-MM-DD`` = fim do dia em America/Sao_Paulo, ``date`` ou
        ``datetime`` com fuso); sem cobertura levanta :class:`VintageCoverageError`;
        mais novo que "agora menos a margem" (inclui ``vintage=<hoje>``),
        :class:`VintageTooRecentError`.

        ``format="sdmx-json"`` (``cs:``/``panel:`` de conjuntos publicados) devolve a
        mensagem de dados SDMX-JSON 2.1.0 como ``dict``, numa única requisição e sem
        paginação; as outras séries respondem 400 (:class:`InvalidParameterError`).
        """
        path = _series_path(self.qsid) + "/observations"
        cursor = None
        rows: list[dict[str, Any]] = []
        meta: dict[str, Any] = {}
        while True:
            params = _obs_params(start, end, as_of, ops, format, limit, cursor, vintage)
            if format == SDMX_FORMAT:
                reply = await self._client._get(path, params, accept=SDMX_DATA_ACCEPT)
                return reply.json()
            reply = await self._client._get(path, params)
            if format != "json":
                return _raw_result(reply, format)
            body = reply.json()
            rows.extend(body["data"])
            meta = body["meta"]
            cursor = meta.get("next_cursor")
            if not (all_pages and cursor):
                break
        return ObservationsResult(rows, meta)

    async def revisions(
        self,
        *,
        start=None,
        end=None,
        since=None,
        limit: int | None = None,
        all_pages: bool = True,
    ) -> RevisionsResult:
        """Eventos de revisão da série, do mais recente ao mais antigo.

        ``start``/``end`` cortam a data de referência da observação; ``since``
        (``AAAA-MM-DD``, ``date`` ou ``datetime`` com fuso) o instante do registro.
        Segue o cursor até o fim, a menos que ``all_pages=False``.
        """
        path = _series_path(self.qsid) + "/revisions"
        cursor = None
        rows: list[dict[str, Any]] = []
        meta: dict[str, Any] = {}
        while True:
            reply = await self._client._get(
                path, _rev_params(start, end, since, limit, cursor)
            )
            body = reply.json()
            rows.extend(body["data"])
            meta = body["meta"]
            cursor = meta.get("next_cursor")
            if not (all_pages and cursor):
                break
        return RevisionsResult(rows, meta)


class AsyncQuantilica:
    """Versão assíncrona de :class:`Quantilica` (``httpx2.AsyncClient``)."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        *,
        max_retries: int = 3,
        backoff_factor: float = 0.5,
        max_backoff: float = 60.0,
        cache: bool = True,
        cache_size: int = 256,
        timeout: float = 30.0,
        http_client: Any = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._policy = _make_policy(
            api_key,
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            max_backoff=max_backoff,
            cache=cache,
            cache_size=cache_size,
        )
        self._sleep = sleep
        self._owns_http = http_client is None
        if http_client is None:
            import httpx2

            http_client = httpx2.AsyncClient(timeout=timeout)
        self._http = http_client

    async def __aenter__(self) -> AsyncQuantilica:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    def clear_cache(self) -> None:
        self._policy.clear_cache()

    async def _send(
        self, method, path, params=None, body=None, accept=None, auth=True
    ) -> _Reply:
        params = _clean(params)
        key = self._policy.key(method, path, params, accept)
        attempt = 0
        while True:
            resp = await self._http.request(
                method,
                self.base_url + path,
                headers=self._policy.request_headers(key, method, accept, auth),
                params=params or None,
                json=body,
            )
            reply = _to_reply(resp)
            wait = self._policy.delay(reply, attempt)
            if wait is None:
                return self._policy.finish(key, method, reply)
            await self._sleep(wait)
            attempt += 1

    async def _get(
        self,
        path: str,
        params: dict[str, str] | None = None,
        accept: str | None = None,
        auth: bool = True,
    ) -> _Reply:
        return await self._send("GET", path, params, accept=accept, auth=auth)

    def series(self, qsid: str) -> AsyncSeriesRef:
        return AsyncSeriesRef(self, qsid)

    async def revisions(self, qsid: str, **kwargs: Any) -> RevisionsResult:
        """Atalho de ``series(qsid).revisions(...)``."""
        return await self.series(qsid).revisions(**kwargs)

    async def batch(self, qsids: Iterable[str], start=None, end=None) -> BatchResult:
        reply = await self._send(
            "POST", "/series:batch", body=_batch_body(qsids, start, end)
        )
        return BatchResult(reply.json()["data"])

    async def search(
        self,
        query: str = "",
        source: str | None = None,
        theme: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        params = {
            "q": query,
            "source": source,
            "theme": theme,
            "limit": limit,
            "offset": offset,
        }
        return (await self._get("/search", params)).json()["data"]

    async def releases(
        self, source: str | None = None, since=None, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        params = {"source": source, "since": since, "limit": limit, "offset": offset}
        return (await self._get("/releases", params)).json()["data"]

    async def structure(
        self,
        type: str,
        agency: str | None = SDMX_AGENCY,
        id: str | None = None,
        version: str | None = None,
        *,
        references: str | Iterable[str] | None = None,
        detail: str | None = None,
        item: str | None = None,
    ) -> dict[str, Any]:
        """Estrutura SDMX dos conjuntos publicados (``GET /sdmx/structure/...``).

        Rota aberta: funciona sem ``api_key`` e nunca envia credencial. ``type`` é
        ``datastructure``, ``dataflow``, ``codelist``, ``conceptscheme`` ou ``all``;
        ``agency`` é ``QUANTILICA``; ``id`` e ``version`` (``1.0``, ``~``, ``*``...)
        restringem o artefato; ``item`` (só codelist e concept scheme) traz só alguns
        itens; ``references`` (``children``, ``descendants``, ``all``...) e ``detail``
        (``full``, ``allstubs``...) seguem o SDMX REST 2.x. Devolve a mensagem
        SDMX-JSON de estrutura 2.1.0 como ``dict``; uma consulta com curinga que não
        casa nada (204) devolve ``{}``.
        """
        path, params = _structure_request(
            type, agency, id, version, references, detail, item
        )
        reply = await self._get(path, params, accept=SDMX_STRUCTURE_ACCEPT, auth=False)
        return _structure_message(reply)

    async def sdmx_data(
        self,
        dataflow: str,
        key: str | Iterable[Any] | None = None,
        version: str | None = None,
        *,
        agency: str | None = SDMX_AGENCY,
        start_period=None,
        end_period=None,
        first_n: int | None = None,
        last_n: int | None = None,
        dimension_at_observation: str | None = None,
        format: str = "json",
    ) -> dict[str, Any] | str:
        """Dados SDMX dos conjuntos publicados (``GET /sdmx/data/...``, SDMX REST).

        Mesma credencial, escopo e cota de ``series(...).observations()``; só os
        conjuntos publicados e de redistribuição livre. ``dataflow`` é o id do dataflow
        (``DF_<FONTE>__<SLUG>__<MEDIDA>``, ver ``structure("dataflow")``); com
        ``version`` o SDK monta ``agência,id,versão``. ``key`` é a chave SDMX
        (``"M.SP+RJ.FATAL"``: ``.`` entre as dimensões na ordem da DSD, ``+`` entre
        valores, vazio ou ``*`` como curinga) ou uma sequência com um item por
        dimensão (``["M", ["SP", "RJ"], "FATAL"]``; ``None`` é curinga); sem ``key``
        vale o dataflow inteiro, com a área de referência nas UFs. ``start_period`` e
        ``end_period`` (``AAAA``, ``AAAA-MM``, ``AAAA-MM-DD``, ``AAAA-Qn``,
        ``AAAA-Sn``) limitam o tempo; ``first_n``/``last_n`` recortam as observações
        de cada série; ``dimension_at_observation`` é ``"TIME_PERIOD"`` (séries) ou
        ``"AllDimensions"`` (visão plana).

        ``format="json"`` devolve a mensagem SDMX-JSON 2.1.0 como ``dict`` e
        ``format="csv"`` o SDMX-CSV 2.0 como ``str`` (``csv.DictReader`` ou
        ``polars.read_csv`` leem). Chave com curinga sem nenhuma observação (204)
        devolve ``{}`` (ou ``""``); chave concreta sem observações, dataflow que não
        existe e conjunto não público levantam ``NotFoundError``. Uma consulta que
        passa de 24 leituras (combinações de área e dimensões), de 200 mil
        observações ou dos tetos do conjunto levanta ``PayloadTooLargeError`` (413);
        passar do tempo da leitura, ``ServiceUnavailableError`` (503).
        """
        path, params, accept = _sdmx_data_request(
            dataflow,
            key,
            version,
            agency,
            start_period,
            end_period,
            first_n,
            last_n,
            dimension_at_observation,
            format,
        )
        reply = await self._get(path, params, accept=accept)
        return _sdmx_data_message(reply, format)

    async def dashboards(self, slug: str, data: bool = False) -> dict[str, Any]:
        suffix = "/data" if data else ""
        return (await self._get(f"/dashboards/{quote(slug, safe='')}{suffix}")).json()


__all__ = [
    "AsyncQuantilica",
    "BatchResult",
    "ObservationsResult",
    "PROBLEM_TYPE_BASE",
    "Quantilica",
    "RevisionsResult",
    "SDMX_AGENCY",
    "SDMX_DATA_ACCEPT",
    "SDMX_DATA_CSV_ACCEPT",
    "SDMX_FORMAT",
    "SDMX_STRUCTURE_ACCEPT",
]
