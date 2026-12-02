"""Montagem do pedido: caminho, query, cabeçalhos, corpo e credencial.

Os testes com ``replay`` só passam se o cliente enviar EXATAMENTE o pedido gravado da
API real (método, caminho, query, ``Accept``, corpo e presença de credencial).
"""

import datetime as dt
import json

import pytest
from apoio import CHAVE, Roteiro, resposta

from quantilica.api import Quantilica, QuantilicaError, __version__
from quantilica.api.client import DEFAULT_BASE_URL


def obs_vazia(_request=None):
    return resposta(200, {"data": [], "meta": {"next_cursor": None}})


def lista_vazia(_request=None):
    return resposta(200, {"data": [], "meta": {}})


def test_metadados_da_serie_vao_no_caminho_com_credencial(
    fabrica, r, replay, gravacoes
):
    q = fabrica(replay)
    meta = r(q.series("bcb:433").metadata())
    assert meta == gravacoes.corpo("serie_metadados")
    (chamada,) = replay.chamadas
    assert chamada.method == "GET"
    assert chamada.url.path == "/api/v2/series/bcb:433"
    assert chamada.headers["authorization"] == f"Bearer {CHAVE}"
    assert chamada.headers["accept"] == "application/json"
    assert chamada.headers["user-agent"] == f"quantilica-python/{__version__}"


def test_sem_api_key_nao_envia_authorization(fabrica, r, replay):
    q = fabrica(replay, chave=None)
    with pytest.raises(QuantilicaError) as exc:
        r(q.series("bcb:433").metadata())
    assert exc.value.status == 401
    assert exc.value.problem_type == "unauthorized"
    assert "authorization" not in replay.chamadas[0].headers


def test_base_url_aceita_barra_final_e_outro_prefixo(fabrica, r):
    roteiro = Roteiro(resposta(200, {}), resposta(200, {}))
    q = fabrica(roteiro, base_url="https://api.exemplo.test/v9/")
    r(q.series("bcb:1").metadata())
    assert q.base_url == "https://api.exemplo.test/v9"
    assert str(roteiro.chamadas[0].url) == "https://api.exemplo.test/v9/series/bcb:1"


def test_base_url_padrao_e_a_api_v2_publica():
    assert DEFAULT_BASE_URL == "https://quantilica.com/api/v2"
    assert Quantilica(CHAVE).base_url == DEFAULT_BASE_URL


@pytest.mark.parametrize(
    ("kwargs", "gravacao"),
    [
        ({}, "observacoes"),
        ({"start": "2025-03-01", "end": "2025-05-01"}, "observacoes_janela"),
        (
            {"start": dt.date(2025, 3, 1), "end": dt.date(2025, 5, 1)},
            "observacoes_janela",
        ),
        ({"as_of": "2025-04-01"}, "observacoes_as_of"),
        ({"as_of": dt.date(2025, 4, 1)}, "observacoes_as_of"),
        (
            {"ops": ["scale(k=10)", "rolling_sum(window=3)"]},
            "observacoes_ops",
        ),
        (
            {"ops": "scale(k=10),rolling_sum(window=3)"},
            "observacoes_ops",
        ),
        (
            {"ops": ("scale(k=10)", "rolling_sum(window=3)")},
            "observacoes_ops",
        ),
    ],
)
def test_observacoes_enviam_a_query_gravada(
    fabrica, r, replay, gravacoes, kwargs, gravacao
):
    q = fabrica(replay)
    out = r(q.series("bcb:433").observations(**kwargs))
    assert replay.usadas == [gravacao]
    assert out.rows == gravacoes.corpo(gravacao)["data"]
    assert out.meta == gravacoes.corpo(gravacao)["meta"]


def test_observacoes_sempre_mandam_o_formato(fabrica, r):
    roteiro = Roteiro(obs_vazia)
    r(fabrica(roteiro).series("bcb:433").observations())
    assert roteiro.params == [{"format": "json"}]


def test_parametros_none_nao_vao_na_query(fabrica, r):
    roteiro = Roteiro(obs_vazia)
    q = fabrica(roteiro)
    r(q.series("bcb:433").observations(start=None, end=None, as_of=None, ops=None))
    assert roteiro.params == [{"format": "json"}]


def test_limite_explicito_vai_na_query(fabrica, r):
    roteiro = Roteiro(obs_vazia)
    r(fabrica(roteiro).series("bcb:433").observations(limit=500))
    assert roteiro.params == [{"format": "json", "limit": "500"}]


def test_formato_invalido_falha_antes_de_qualquer_pedido(fabrica, r):
    roteiro = Roteiro(obs_vazia)
    q = fabrica(roteiro)
    with pytest.raises(ValueError, match="format deve ser"):
        r(q.series("bcb:433").observations(format="xml"))
    assert roteiro.chamadas == []


@pytest.mark.parametrize(
    ("qsid", "caminho"),
    [
        ("bcb:433", "/series/bcb:433"),
        ("cs:infosiga/sinistros/sinistros", "/series/cs:infosiga/sinistros/sinistros"),
        ("ts:td/vendas/x y", "/series/ts:td/vendas/x%20y"),
        ("bcb:4#3?x", "/series/bcb:4%233%3Fx"),
    ],
)
def test_qsid_e_escapada_no_caminho_preservando_dois_pontos_e_barras(
    fabrica, r, qsid, caminho
):
    roteiro = Roteiro(resposta(200, {}))
    r(fabrica(roteiro).series(qsid).metadata())
    assert roteiro.chamadas[0].url.raw_path.decode() == "/api/v2" + caminho


def test_qsid_com_barras_chega_a_serie_de_conjunto_publicado(
    fabrica, r, replay, gravacoes
):
    q = fabrica(replay)
    out = r(q.series("cs:infosiga/sinistros/sinistros").observations())
    assert replay.usadas == ["cs_observacoes_json"]
    assert out.rows == gravacoes.corpo("cs_observacoes_json")["data"]


def test_lote_envia_post_com_corpo_json(fabrica, r, replay):
    q = fabrica(replay)
    r(q.batch(["bcb:433", "bcb:9999991"], start="2025-05-01"))
    assert replay.usadas == ["lote"]
    assert replay.chamadas[0].method == "POST"
    assert replay.chamadas[0].headers["content-type"] == "application/json"


def test_lote_sem_datas_so_manda_os_qsids_e_aceita_qualquer_iteravel(
    fabrica, r, replay
):
    q = fabrica(replay)
    r(q.batch(q_ for q_ in ["bcb:433"]))
    assert replay.usadas == ["lote_sem_datas"]


def test_lote_datas_viram_texto_iso(fabrica, r):
    roteiro = Roteiro(resposta(200, {"data": [], "meta": {}}))
    q = fabrica(roteiro)
    r(q.batch(("bcb:1",), start=dt.date(2025, 1, 1), end=dt.date(2025, 2, 1)))
    assert json.loads(roteiro.chamadas[0].content) == {
        "qsids": ["bcb:1"],
        "start": "2025-01-01",
        "end": "2025-02-01",
    }


@pytest.mark.parametrize(
    ("kwargs", "gravacao"),
    [
        ({"query": "IPCA", "source": "bcb"}, "busca"),
        ({"query": "zzzinexistente", "limit": 25, "offset": 0}, "busca_vazia"),
    ],
)
def test_busca_envia_a_query_gravada(fabrica, r, replay, gravacoes, kwargs, gravacao):
    q = fabrica(replay)
    out = r(q.search(**kwargs))
    assert replay.usadas == [gravacao]
    assert out == gravacoes.corpo(gravacao)["data"]


def test_busca_envia_todos_os_filtros_e_q_mesmo_vazio(fabrica, r):
    roteiro = Roteiro(lista_vazia, lista_vazia)
    q = fabrica(roteiro)
    r(q.search())
    r(q.search("selic", source="bcb", theme="juros", limit=5, offset=10))
    assert roteiro.params == [
        {"q": "", "limit": "25", "offset": "0"},
        {"q": "selic", "source": "bcb", "theme": "juros", "limit": "5", "offset": "10"},
    ]
    assert all(c.url.path == "/api/v2/search" for c in roteiro.chamadas)


def test_lancamentos_enviam_a_query_gravada(fabrica, r, replay, gravacoes):
    q = fabrica(replay)
    out = r(q.releases(source="bcb"))
    assert replay.usadas == ["lancamentos"]
    assert out == gravacoes.corpo("lancamentos")["data"]


def test_lancamentos_since_aceita_data_e_o_padrao_e_50_por_pagina(fabrica, r):
    roteiro = Roteiro(lista_vazia, lista_vazia)
    q = fabrica(roteiro)
    r(q.releases(since=dt.date(2025, 6, 1)))
    r(q.releases("bcb", "2025-06-01", 10, 20))
    assert roteiro.params == [
        {"since": "2025-06-01", "limit": "50", "offset": "0"},
        {"source": "bcb", "since": "2025-06-01", "limit": "10", "offset": "20"},
    ]
    assert roteiro.chamadas[0].url.path == "/api/v2/releases"


def test_paineis_metadados_e_dados(fabrica, r, replay, gravacoes):
    q = fabrica(replay)
    assert r(q.dashboards("painel-exemplo")) == gravacoes.corpo("painel")
    assert r(q.dashboards("painel-exemplo", data=True)) == gravacoes.corpo(
        "painel_dados"
    )
    assert replay.usadas == ["painel", "painel_dados"]


def test_slug_do_painel_e_escapado_por_inteiro(fabrica, r):
    roteiro = Roteiro(resposta(200, {}))
    r(fabrica(roteiro).dashboards("a/b c", data=True))
    assert (
        roteiro.chamadas[0].url.raw_path.decode() == "/api/v2/dashboards/a%2Fb%20c/data"
    )


def test_datetime_em_filtros_vai_em_iso_8601_com_t(fabrica, r):
    instante = dt.datetime(2025, 6, 1, 12, 0, tzinfo=dt.UTC)
    roteiro = Roteiro(lista_vazia, lista_vazia)
    q = fabrica(roteiro)
    r(q.releases(since=instante))
    r(q.batch(["bcb:1"], start=instante))
    assert roteiro.params[0]["since"] == "2025-06-01T12:00:00+00:00"
    assert (
        json.loads(roteiro.chamadas[1].content)["start"] == "2025-06-01T12:00:00+00:00"
    )
