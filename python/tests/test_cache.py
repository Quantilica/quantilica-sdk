"""Cache HTTP em memória: ``ETag``/``If-None-Match`` e resposta 304."""

import httpx2
import pytest
from apoio import Roteiro, resposta

from quantilica.api import NotFoundError


def test_segundo_pedido_revalida_com_if_none_match_e_usa_o_corpo_em_cache(
    fabrica, r, replay, gravacoes
):
    q = fabrica(replay)
    ref = q.series("bcb:433")
    primeira = r(ref.metadata())
    segunda = r(ref.metadata())
    assert replay.usadas == ["serie_metadados", "serie_metadados_304"]
    assert primeira == segunda == gravacoes.corpo("serie_metadados")
    etag = gravacoes.indice["serie_metadados"]["response"]["headers"]["etag"]
    assert "if-none-match" not in replay.chamadas[0].headers
    assert replay.chamadas[1].headers["if-none-match"] == etag


def test_clear_cache_volta_a_pedir_sem_if_none_match(fabrica, r, replay):
    q = fabrica(replay)
    ref = q.series("bcb:433")
    r(ref.metadata())
    q.clear_cache()
    r(ref.metadata())
    assert replay.usadas == ["serie_metadados", "serie_metadados"]
    assert all("if-none-match" not in c.headers for c in replay.chamadas)


def test_cache_desligado_nunca_envia_if_none_match(fabrica, r, replay):
    q = fabrica(replay, cache=False)
    ref = q.series("bcb:433")
    r(ref.metadata())
    r(ref.metadata())
    assert replay.usadas == ["serie_metadados", "serie_metadados"]
    assert all("if-none-match" not in c.headers for c in replay.chamadas)


def test_cache_e_por_pagina_e_por_parametros(fabrica, r, replay, gravacoes):
    q = fabrica(replay)
    ref = q.series("bcb:433")
    r(ref.observations(limit=2))
    assert replay.usadas == [
        "observacoes_paginada_p1",
        "observacoes_paginada_p2",
        "observacoes_paginada_p3",
    ]
    # outra consulta do mesmo caminho não herda o ETag da primeira
    r(ref.observations(start="2025-03-01", end="2025-05-01"))
    assert "if-none-match" not in replay.chamadas[-1].headers
    assert replay.usadas[-1] == "observacoes_janela"


def test_segunda_leitura_paginada_revalida_cada_pagina(fabrica, r, gravacoes):
    nomes = [f"observacoes_paginada_p{n}" for n in (1, 2, 3)]
    etags = [gravacoes.indice[n]["response"]["headers"]["etag"] for n in nomes]
    roteiro = Roteiro(
        *[gravacoes.resposta(n) for n in nomes],
        *[
            resposta(304, None, etag=e) for e in etags
        ],  # o servidor confirma cada página
    )
    ref = fabrica(roteiro).series("bcb:433")
    primeira = r(ref.observations(limit=2))
    segunda = r(ref.observations(limit=2))
    assert segunda.rows == primeira.rows and len(segunda.rows) == 6
    revalidacoes = roteiro.chamadas[3:]
    assert [c.headers["if-none-match"] for c in revalidacoes] == etags
    assert [c.url.params.get("cursor") for c in revalidacoes] == [
        c.url.params.get("cursor") for c in roteiro.chamadas[:3]
    ]


def test_resposta_sem_etag_nao_e_guardada(fabrica, r):
    roteiro = Roteiro(
        lambda _r: resposta(200, {"data": [], "meta": {}}),
        lambda _r: resposta(200, {"data": [], "meta": {}}),
    )
    q = fabrica(roteiro)
    r(q.search("x"))
    r(q.search("x"))
    assert all("if-none-match" not in c.headers for c in roteiro.chamadas)


def test_post_nunca_usa_o_cache_mesmo_com_etag(fabrica, r):
    corpo = {"data": [], "meta": {"count": 0}}
    roteiro = Roteiro(
        lambda _r: resposta(200, corpo, etag='"x"'),
        lambda _r: resposta(200, corpo, etag='"x"'),
    )
    q = fabrica(roteiro)
    r(q.batch(["bcb:1"]))
    r(q.batch(["bcb:1"]))
    assert all("if-none-match" not in c.headers for c in roteiro.chamadas)
    assert [c.method for c in roteiro.chamadas] == ["POST", "POST"]


def test_erros_nao_entram_no_cache(fabrica, r):
    erro = httpx2.Response(
        404,
        headers={"etag": '"e"', "content-type": "application/problem+json"},
        content=b'{"type": "https://docs.quantilica.com/problems/not-found"}',
    )
    roteiro = Roteiro(erro, lambda _r: resposta(200, {"qsid": "bcb:1"}, etag='"ok"'))
    q = fabrica(roteiro)
    with pytest.raises(NotFoundError):
        r(q.series("bcb:1").metadata())
    assert r(q.series("bcb:1").metadata()) == {"qsid": "bcb:1"}
    assert "if-none-match" not in roteiro.chamadas[1].headers


def test_cache_tem_tamanho_maximo_e_descarta_o_mais_antigo(fabrica, r):
    def serie(request: httpx2.Request) -> httpx2.Response:
        return resposta(200, {"p": request.url.path}, etag=f'"{request.url.path}"')

    roteiro = Roteiro(*[serie] * 5)
    q = fabrica(roteiro, cache_size=2)
    for qsid in ("a:1", "a:2", "a:3"):
        r(q.series(qsid).metadata())
    # a:1 foi descartada ao entrar a:3; a:3 ainda está guardada
    r(q.series("a:1").metadata())
    r(q.series("a:3").metadata())
    sem_inm = ["if-none-match" not in c.headers for c in roteiro.chamadas]
    assert sem_inm == [True, True, True, True, False]


def test_entrada_revalidada_conta_como_recente_no_descarte(fabrica, r):
    def servidor(request: httpx2.Request) -> httpx2.Response:
        etag = f'"{request.url.path}"'
        if request.headers.get("if-none-match") == etag:
            return resposta(304, None, etag=etag)
        return resposta(200, {"p": request.url.path}, etag=etag)

    roteiro = Roteiro(*[servidor] * 6)
    q = fabrica(roteiro, cache_size=2)
    for qsid in ("a:1", "a:2", "a:1", "a:3", "a:1", "a:2"):
        r(q.series(qsid).metadata())
    # a:1 foi revalidada (304) antes de entrar a:3, então a descartada foi a:2
    enviados = [c.headers.get("if-none-match") for c in roteiro.chamadas]
    assert enviados == [
        None,
        None,
        '"/api/v2/series/a:1"',
        None,
        '"/api/v2/series/a:1"',
        None,
    ]


def test_json_e_csv_do_mesmo_endereco_sdmx_tem_caches_separados(
    fabrica, r, replay, gravacoes
):
    q = fabrica(replay)
    fluxo = "DF_INFOSIGA__SINISTROS__SINISTROS"
    json_ = r(q.sdmx_data(fluxo, "M.SP+RJ.FATAL"))
    csv_ = r(q.sdmx_data(fluxo, "M.SP+RJ.FATAL", format="csv"))
    assert replay.usadas == ["sdmx_dados_json", "sdmx_dados_csv"]
    assert isinstance(json_, dict) and isinstance(csv_, str)
    assert "if-none-match" not in replay.chamadas[1].headers


def test_estrutura_sdmx_revalida_com_304(fabrica, r, replay, gravacoes):
    q = fabrica(replay)
    primeira = r(
        q.structure("datastructure", id="DSD_INFOSIGA__SINISTROS", version="1.0")
    )
    segunda = r(
        q.structure("datastructure", id="DSD_INFOSIGA__SINISTROS", version="1.0")
    )
    assert replay.usadas == ["estrutura_dsd", "estrutura_dsd_304"]
    assert primeira == segunda == gravacoes.corpo("estrutura_dsd")
