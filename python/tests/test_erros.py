"""Erros tipados (Problem Details, RFC 9457) e repetição em 429 com ``Retry-After``."""

import email.utils
import types

import pytest
from apoio import Roteiro, problema, resposta

from quantilica.api import (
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
from quantilica.api import client as modulo_cliente
from quantilica.api.errors import PROBLEM_TYPE_BASE, error_from_response

FLUXO = "DF_INFOSIGA__SINISTROS__SINISTROS"
LOTE_GRANDE = [f"bcb:{i}" for i in range(1, 102)]


# --- respostas de erro gravadas da API real ---

CASOS_GRAVADOS = [
    ("erro_nao_encontrada", lambda q: q.series("bcb:9999991").metadata(),
     NotFoundError, 404, "not-found"),
    ("erro_qsid_invalido", lambda q: q.series("nao-e-uma-qsid").metadata(),
     InvalidParameterError, 400, "invalid-qsid"),
    ("erro_lote_grande", lambda q: q.batch(LOTE_GRANDE),
     InvalidParameterError, 400, "batch-too-large"),
    ("erro_painel_inexistente", lambda q: q.dashboards("nao-existe"),
     NotFoundError, 404, "not-found"),
    ("erro_estrutura_inexistente", lambda q: q.structure("dataflow", id="DF_NADA"),
     NotFoundError, 404, "not-found"),
    ("erro_sdmx_chave_inexistente", lambda q: q.sdmx_data(FLUXO, "M.RJ.NAOEXISTE"),
     NotFoundError, 404, "not-found"),
    ("erro_sdmx_fluxo_inexistente", lambda q: q.sdmx_data("DF_NADA__NADA__NADA"),
     NotFoundError, 404, "not-found"),
    ("erro_sdmx_periodo_invalido",
     lambda q: q.sdmx_data(FLUXO, "M.SP.FATAL", start_period="ontem"),
     InvalidParameterError, 400, "invalid-parameter"),
    ("erro_sdmx_consulta_grande", lambda q: q.sdmx_data(FLUXO, "M.SP."),
     PayloadTooLargeError, 413, "payload-too-large"),
    ("erro_sdmx_tempo_esgotado", lambda q: q.sdmx_data(FLUXO, "M.SP.FATAL"),
     ServiceUnavailableError, 503, "service-unavailable"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("gravacao", "chamar", "tipo", "status", "problem_type"),
    CASOS_GRAVADOS,
    ids=[c[0] for c in CASOS_GRAVADOS],
)
def test_problem_details_gravados_viram_a_excecao_do_tipo(
    fabrica, r, replay, gravacoes, gravacao, chamar, tipo, status, problem_type
):
    q = fabrica(replay)
    with pytest.raises(tipo) as exc:
        r(chamar(q))
    err = exc.value
    assert type(err) is tipo
    assert replay.usadas == [gravacao]
    corpo = gravacoes.corpo(gravacao)
    assert (err.status, err.problem_type) == (status, problem_type)
    assert err.title == corpo["title"] and err.detail == corpo["detail"]
    assert err.instance == corpo["instance"]
    assert err.problem["type"] == PROBLEM_TYPE_BASE + problem_type
    assert err.problem["status"] == status
    assert str(err).startswith(f"{status} {corpo['title']}")
    assert isinstance(err, QuantilicaError)


def test_sem_credencial_e_erro_base_401_e_nao_envia_authorization(fabrica, r, replay):
    q = fabrica(replay, chave=None)
    with pytest.raises(QuantilicaError) as exc:
        r(q.series("bcb:433").metadata())
    assert type(exc.value) is QuantilicaError
    assert exc.value.status == 401 and exc.value.problem_type == "unauthorized"


def test_escopo_insuficiente_expoe_o_escopo_exigido(fabrica, r, gravacoes):
    q = fabrica(Roteiro(gravacoes.resposta("erro_escopo_insuficiente")))
    with pytest.raises(InsufficientScopeError) as exc:
        r(q.series("bcb:433").observations())
    assert exc.value.status == 403
    assert exc.value.required_scope == "read:bcb"
    assert exc.value.problem["required_scope"] == "read:bcb"
    assert exc.value.problem["type"].endswith("/problems/insufficient-scope")


def test_limite_de_taxa_gravado_expoe_retry_after_e_campos_extras(
    fabrica, r, gravacoes
):
    retry = float(
        gravacoes.indice["erro_limite_de_taxa"]["response"]["headers"]["retry-after"]
    )
    q = fabrica(Roteiro(gravacoes.resposta("erro_limite_de_taxa")), max_retries=0)
    with pytest.raises(RateLimitError) as exc:
        r(q.series("bcb:433").metadata())
    assert exc.value.retry_after == retry
    assert exc.value.extra["limit"] == 1 and exc.value.extra["remaining"] == 0
    assert exc.value.problem["limit"] == 1


# --- mapeamento tipo -> exceção (todos os tipos da API) ---

TIPOS = [
    ("insufficient-scope", InsufficientScopeError),
    ("not-found", NotFoundError),
    ("invalid-parameter", InvalidParameterError),
    ("invalid-qsid", InvalidParameterError),
    ("batch-too-large", InvalidParameterError),
    ("rate-limit-exceeded", RateLimitError),
    ("quota-exceeded", QuotaExceededError),
    ("payload-too-large", PayloadTooLargeError),
    ("service-unavailable", ServiceUnavailableError),
    ("vintage-nao-suportado", VintageNotSupportedError),
    ("vintage-sem-cobertura", VintageCoverageError),
    ("vintage-recente", VintageTooRecentError),
    ("plan-upgrade-required", PlanUpgradeRequiredError),
]


@pytest.mark.parametrize(("problem_type", "classe"), TIPOS)
def test_cada_tipo_de_problema_tem_a_sua_excecao(fabrica, r, problem_type, classe):
    q = fabrica(Roteiro(problema(problem_type, 400)), max_retries=0)
    with pytest.raises(classe) as exc:
        r(q.series("bcb:1").metadata())
    assert type(exc.value) is classe
    assert exc.value.problem_type == problem_type


def test_campos_dos_erros_de_vintage_e_de_plano(fabrica, r):
    cobertura = problema(
        "vintage-sem-cobertura",
        400,
        coverage_start=None,
        vintage="2024-01-01T03:00:00+00:00",
    )
    q = fabrica(Roteiro(cobertura))
    with pytest.raises(VintageCoverageError) as exc:
        r(q.series("bcb:1").metadata())
    assert exc.value.coverage_start is None
    assert exc.value.vintage == "2024-01-01T03:00:00+00:00"

    recente = problema(
        "vintage-recente",
        400,
        latest_allowed="2026-11-29T14:00:00+00:00",
        vintage="2026-11-30T03:00:00+00:00",
    )
    q = fabrica(Roteiro(recente))
    with pytest.raises(VintageTooRecentError) as exc2:
        r(q.series("bcb:1").metadata())
    assert exc2.value.latest_allowed == "2026-11-29T14:00:00+00:00"
    assert exc2.value.vintage == "2026-11-30T03:00:00+00:00"


def test_propriedades_ausentes_valem_none():
    for classe, props in (
        (InsufficientScopeError, ["required_scope"]),
        (VintageCoverageError, ["coverage_start", "vintage"]),
        (VintageTooRecentError, ["latest_allowed", "vintage"]),
        (PlanUpgradeRequiredError, ["plan", "entitlement"]),
    ):
        err = classe(400)
        assert [getattr(err, p) for p in props] == [None] * len(props)


def test_tipo_desconhecido_vira_o_erro_base_com_os_campos():
    err = error_from_response(
        418,
        {"type": PROBLEM_TYPE_BASE + "novo-tipo", "title": "T", "status": 418,
         "detail": "D", "instance": "/x", "extra_campo": 1},
        None,
    )  # fmt: skip
    assert type(err) is QuantilicaError
    assert (err.status, err.problem_type, err.title, err.detail, err.instance) == (
        418,
        "novo-tipo",
        "T",
        "D",
        "/x",
    )
    assert err.extra == {"extra_campo": 1}
    assert err.problem == {
        "type": PROBLEM_TYPE_BASE + "novo-tipo", "title": "T", "status": 418,
        "detail": "D", "instance": "/x", "extra_campo": 1,
    }  # fmt: skip


def test_429_de_tipo_desconhecido_ainda_e_rate_limit():
    assert type(error_from_response(429, {"type": "outro"}, 3.0)) is RateLimitError


@pytest.mark.parametrize("corpo", [None, [], "texto", 7])
def test_corpo_que_nao_e_objeto_vira_erro_sem_detalhes(corpo):
    err = error_from_response(500, corpo, None)
    assert type(err) is QuantilicaError
    assert (err.status, err.problem_type, err.title, err.detail) == (500, "", "", "")
    assert err.instance is None and err.extra == {} and err.retry_after is None


def test_erro_com_corpo_nao_json_e_o_erro_base(fabrica, r):
    q = fabrica(Roteiro(resposta(502, "<html>Bad Gateway</html>", tipo="text/html")))
    with pytest.raises(QuantilicaError) as exc:
        r(q.series("bcb:1").metadata())
    assert type(exc.value) is QuantilicaError
    assert exc.value.status == 502 and exc.value.problem_type == ""
    assert str(exc.value).startswith("502")


def test_erro_5xx_nao_e_repetido(fabrica, r, gravacoes):
    roteiro = Roteiro(gravacoes.resposta("erro_sdmx_tempo_esgotado"))
    q = fabrica(roteiro)
    with pytest.raises(ServiceUnavailableError) as exc:
        r(q.sdmx_data(FLUXO, "M.SP.FATAL"))
    assert exc.value.retry_after == 30.0
    assert len(roteiro.chamadas) == 1 and fabrica.sleeps == []


def test_304_sem_copia_em_cache_e_erro(fabrica, r):
    q = fabrica(Roteiro(resposta(304, None, etag='"x"')))
    with pytest.raises(QuantilicaError) as exc:
        r(q.series("bcb:1").metadata())
    assert exc.value.status == 304


# --- repetição em 429 ---


def _limite(gravacoes, **cabecalhos):
    return gravacoes.resposta("erro_limite_de_taxa", **cabecalhos)


def test_retry_after_numerico_e_respeitado(fabrica, r, gravacoes):
    espera = float(
        gravacoes.indice["erro_limite_de_taxa"]["response"]["headers"]["retry-after"]
    )
    roteiro = Roteiro(
        _limite(gravacoes), _limite(gravacoes), gravacoes.resposta("serie_metadados")
    )
    q = fabrica(roteiro, backoff_factor=99)
    meta = r(q.series("bcb:433").metadata())
    assert meta == gravacoes.corpo("serie_metadados")
    assert fabrica.sleeps == [espera, espera]
    assert len(roteiro.chamadas) == 3


def test_retry_after_fracionario_e_zero(fabrica, r, gravacoes):
    roteiro = Roteiro(
        _limite(gravacoes, **{"retry-after": "1.5"}),
        _limite(gravacoes, **{"retry-after": "0"}),
        _limite(gravacoes, **{"retry-after": "-4"}),
        gravacoes.resposta("serie_metadados"),
    )
    r(fabrica(roteiro).series("bcb:433").metadata())
    assert fabrica.sleeps == [1.5, 0.0, 0.0]


def test_retry_after_em_data_http(fabrica, r, gravacoes, monkeypatch):
    agora = 1_700_000_000.0
    monkeypatch.setattr(
        modulo_cliente, "time", types.SimpleNamespace(time=lambda: agora, sleep=None)
    )
    data = email.utils.formatdate(agora + 42, usegmt=True)
    passado = email.utils.formatdate(agora - 100, usegmt=True)
    roteiro = Roteiro(
        _limite(gravacoes, **{"retry-after": data}),
        _limite(gravacoes, **{"retry-after": passado}),
        gravacoes.resposta("serie_metadados"),
    )
    r(fabrica(roteiro).series("bcb:433").metadata())
    assert fabrica.sleeps == [42.0, 0.0]


def test_sem_retry_after_o_recuo_e_exponencial(fabrica, r, gravacoes):
    sem = {"retry-after": ""}
    roteiro = Roteiro(
        *[_limite(gravacoes, **sem) for _ in range(3)],
        gravacoes.resposta("serie_metadados"),
    )
    q = fabrica(roteiro, backoff_factor=0.5, max_retries=3)
    r(q.series("bcb:433").metadata())
    assert fabrica.sleeps == [0.5, 1.0, 2.0]


def test_recuo_exponencial_tem_teto(fabrica, r, gravacoes):
    sem = {"retry-after": ""}
    roteiro = Roteiro(
        *[_limite(gravacoes, **sem) for _ in range(4)],
        gravacoes.resposta("serie_metadados"),
    )
    q = fabrica(roteiro, backoff_factor=10, max_backoff=15, max_retries=4)
    r(q.series("bcb:433").metadata())
    assert fabrica.sleeps == [10.0, 15.0, 15.0, 15.0]


def test_tentativas_esgotadas_levantam_rate_limit_com_o_ultimo_retry_after(
    fabrica, r, gravacoes
):
    espera = float(
        gravacoes.indice["erro_limite_de_taxa"]["response"]["headers"]["retry-after"]
    )
    roteiro = Roteiro(_limite(gravacoes), estrito=False)
    q = fabrica(roteiro, max_retries=2)
    with pytest.raises(RateLimitError) as exc:
        r(q.series("bcb:433").metadata())
    assert exc.value.retry_after == espera
    assert len(roteiro.chamadas) == 3  # a primeira + 2 repetições
    assert fabrica.sleeps == [espera, espera]


def test_max_retries_zero_nao_repete(fabrica, r, gravacoes):
    roteiro = Roteiro(_limite(gravacoes), estrito=False)
    with pytest.raises(RateLimitError):
        r(fabrica(roteiro, max_retries=0).series("bcb:433").metadata())
    assert len(roteiro.chamadas) == 1 and fabrica.sleeps == []


def test_cota_mensal_nunca_e_repetida(fabrica, r, gravacoes):
    roteiro = Roteiro(gravacoes.resposta("erro_cota_mensal"), estrito=False)
    q = fabrica(roteiro, max_retries=5)
    with pytest.raises(QuotaExceededError) as exc:
        r(q.series("bcb:433").metadata())
    assert exc.value.problem_type == "quota-exceeded"
    assert exc.value.retry_after and exc.value.retry_after > 60
    assert exc.value.extra["upgrade_url"].startswith("https://")
    assert len(roteiro.chamadas) == 1 and fabrica.sleeps == []


def test_429_sem_corpo_e_repetido_e_vira_rate_limit(fabrica, r):
    roteiro = Roteiro(resposta(429, None), resposta(429, None), estrito=False)
    q = fabrica(roteiro, max_retries=1, backoff_factor=0.25)
    with pytest.raises(RateLimitError) as exc:
        r(q.series("bcb:1").metadata())
    assert exc.value.status == 429 and exc.value.retry_after is None
    assert fabrica.sleeps == [0.25]


def test_post_do_lote_tambem_e_repetido_com_o_mesmo_corpo(fabrica, r, gravacoes):
    roteiro = Roteiro(_limite(gravacoes), gravacoes.resposta("lote"))
    q = fabrica(roteiro)
    out = r(q.batch(["bcb:433", "bcb:9999991"], start="2025-05-01"))
    assert out.found == ["bcb:433"]
    assert roteiro.chamadas[0].content == roteiro.chamadas[1].content
    assert len(fabrica.sleeps) == 1


@pytest.mark.xfail(
    strict=True,
    raises=ValueError,
    reason="Retry-After que não é número nem data HTTP derruba o cliente com "
    "ValueError "
    "em vez de cair no recuo exponencial (client._parse_retry_after).",
)
def test_retry_after_invalido_cai_no_recuo_exponencial(fabrica, r, gravacoes):
    roteiro = Roteiro(
        _limite(gravacoes, **{"retry-after": "logo"}),
        gravacoes.resposta("serie_metadados"),
    )
    q = fabrica(roteiro, backoff_factor=0.5)
    r(q.series("bcb:433").metadata())
    assert fabrica.sleeps == [0.5]
