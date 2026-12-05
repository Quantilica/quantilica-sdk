"""Construção, fechamento e superfície pública dos clientes."""

import asyncio
import inspect
import re
import time

import httpx2
import pytest
from apoio import CHAVE, Roteiro, resposta
from pytest_socket import SocketBlockedError

import quantilica.api as api
from quantilica.api import AsyncQuantilica, Quantilica, QuantilicaError
from quantilica.api.client import AsyncSeriesRef, SeriesRef


def test_with_fecha_o_httpx2_proprio():
    with Quantilica(CHAVE) as q:
        http = q._http
        assert isinstance(http, httpx2.Client) and not http.is_closed
    assert http.is_closed


def test_close_e_idempotente_e_fecha_o_httpx2_proprio():
    q = Quantilica(CHAVE)
    q.close()
    q.close()
    assert q._http.is_closed


def test_with_nao_fecha_o_cliente_injetado(fabrica_sync):
    q = fabrica_sync(Roteiro(lambda _r: resposta(200, {"ok": True})))
    with q as dentro:
        assert dentro is q
        assert dentro.series("bcb:1").metadata() == {"ok": True}
    assert not q._http.is_closed
    q.close()
    assert not q._http.is_closed


def test_async_with_fecha_o_httpx2_proprio():
    async def usar():
        async with AsyncQuantilica(CHAVE) as q:
            http = q._http
            assert isinstance(http, httpx2.AsyncClient) and not http.is_closed
        return http

    assert asyncio.run(usar()).is_closed


def test_aclose_nao_fecha_o_cliente_injetado(fabrica_async):
    q = fabrica_async(Roteiro(lambda _r: resposta(200, {"ok": True})))

    async def usar():
        async with q as dentro:
            assert dentro is q
            return await dentro.series("bcb:1").metadata()

    assert asyncio.run(usar()) == {"ok": True}
    assert not q._http.is_closed


def test_timeout_vai_para_o_httpx2_proprio():
    with Quantilica(CHAVE, timeout=7.5) as q:
        assert q._http.timeout.read == 7.5
    with Quantilica() as q:
        assert q._http.timeout.read == 30.0


def test_esperas_padrao_sao_as_reais():
    assert Quantilica(CHAVE)._sleep is time.sleep
    assert AsyncQuantilica(CHAVE)._sleep is asyncio.sleep


def test_series_devolve_a_referencia_com_o_qsid(fabrica):
    ref = fabrica(Roteiro()).series("bcb:433")
    assert ref.qsid == "bcb:433"
    assert isinstance(ref, AsyncSeriesRef if fabrica.assincrono else SeriesRef)


def test_all_exporta_nomes_que_existem():
    assert len(api.__all__) == len(set(api.__all__))
    for nome in api.__all__:
        assert hasattr(api, nome), nome


def test_versao_e_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", api.__version__)


def test_todas_as_excecoes_publicas_herdam_do_erro_base():
    erros = [
        getattr(api, n)
        for n in api.__all__
        if n.endswith("Error") and n != "QuantilicaError"
    ]
    assert len(erros) == 11
    assert all(issubclass(e, QuantilicaError) for e in erros)
    assert issubclass(QuantilicaError, Exception)


def test_clientes_sincrono_e_assincrono_tem_a_mesma_superficie():

    def publicos(cls):
        return {n for n, _ in inspect.getmembers(cls) if not n.startswith("_")}

    sync, assinc = publicos(Quantilica), publicos(AsyncQuantilica)
    assert sync - {"close"} == assinc - {"aclose"}
    for nome in sync - {"close", "clear_cache", "series"}:
        corpo = getattr(AsyncQuantilica, nome)
        assert inspect.iscoroutinefunction(corpo), nome


@pytest.mark.filterwarnings("ignore:A test tried to use socket")
def test_a_suite_bloqueia_a_rede_no_cliente_sincrono():
    """Sem transporte simulado o socket falha: nenhum teste sai para a rede."""
    with Quantilica(CHAVE, "http://127.0.0.1:9", max_retries=0) as q:
        with pytest.raises((SocketBlockedError, httpx2.ConnectError)):
            q.series("bcb:1").metadata()


@pytest.mark.filterwarnings("ignore:A test tried to use socket")
def test_a_suite_bloqueia_a_rede_no_cliente_assincrono():
    async def chamar():
        async with AsyncQuantilica(CHAVE, "http://127.0.0.1:9", max_retries=0) as q:
            await q.series("bcb:1").metadata()

    # o anyio do httpx2 pode embrulhar a falha num grupo de exceções
    with pytest.raises(
        (SocketBlockedError, httpx2.ConnectError, ExceptionGroup)
    ) as exc:
        asyncio.run(chamar())
    assert "SocketBlockedError" in repr(exc.value) or isinstance(
        exc.value, httpx2.ConnectError
    )
