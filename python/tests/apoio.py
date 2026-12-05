"""Apoio da suíte: respostas gravadas da API v2 e clientes sobre ``MockTransport``.

Nenhum teste abre conexão: todo cliente recebe um ``httpx2.Client`` (ou ``AsyncClient``)
com transporte simulado. As respostas vêm de ``tests/fixtures/``, gravadas da API real;
``respostas.json`` guarda, para cada uma, o pedido que a produziu (método, caminho,
query, ``Accept``, corpo JSON, se levava credencial). O ``Replay`` só responde quando o
pedido do cliente é idêntico ao gravado, então um teste que passa prova também que o
cliente monta o pedido exatamente como a API espera.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx2

from quantilica.api import AsyncQuantilica, Quantilica
from quantilica.api.client import DEFAULT_BASE_URL

FIXTURES = Path(__file__).parent / "fixtures"
#: Credencial fictícia: o transporte simulado nunca a valida.
CHAVE = "qd_test_0000000000000000000000000000"
#: Prefixo de caminho da API (``/api/v2``), parte da ``DEFAULT_BASE_URL``.
PREFIXO = urlsplit(DEFAULT_BASE_URL).path


def _json_canonico(valor: Any) -> str | None:
    return None if valor is None else json.dumps(valor, sort_keys=True)


class Gravacoes:
    """Índice das respostas gravadas (``fixtures/respostas.json``)."""

    def __init__(self) -> None:
        self.indice: dict[str, dict[str, Any]] = json.loads(
            (FIXTURES / "respostas.json").read_text(encoding="utf-8")
        )
        self._por_pedido: dict[tuple, str] = {}
        for nome, item in self.indice.items():
            if not item["replay"]:  # pedido igual ao de outra gravação: só por nome
                continue
            pedido = item["request"]
            chave = (
                pedido["method"],
                PREFIXO + pedido["path"],
                tuple(sorted(pedido.get("query", {}).items())),
                pedido["accept"],
                pedido["authenticated"],
                _json_canonico(pedido.get("json")),
                pedido.get("headers", {}).get("If-None-Match"),
            )
            assert chave not in self._por_pedido, f"pedido repetido: {nome}"
            self._por_pedido[chave] = nome

    def pedido(self, nome: str) -> dict[str, Any]:
        return self.indice[nome]["request"]

    def conteudo(self, nome: str) -> bytes:
        arquivo = self.indice[nome]["response"]["body"]
        return b"" if arquivo is None else (FIXTURES / arquivo).read_bytes()

    def texto(self, nome: str) -> str:
        return self.conteudo(nome).decode("utf-8")

    def corpo(self, nome: str) -> Any:
        return json.loads(self.conteudo(nome))

    def resposta(self, nome: str, **cabecalhos: str) -> httpx2.Response:
        item = self.indice[nome]["response"]
        headers = {**item["headers"], **cabecalhos}
        return httpx2.Response(
            item["status"], headers=headers, content=self.conteudo(nome)
        )

    def achar(self, request: httpx2.Request) -> str | None:
        autorizado = request.headers.get("authorization")
        if autorizado is not None:
            assert autorizado == f"Bearer {CHAVE}"
        corpo = json.loads(request.content) if request.content else None
        chave = (
            request.method,
            request.url.path,
            tuple(sorted(request.url.params.multi_items())),
            request.headers["accept"],
            autorizado is not None,
            _json_canonico(corpo),
            request.headers.get("if-none-match"),
        )
        return self._por_pedido.get(chave)


class Replay:
    """Transporte que devolve a resposta gravada do pedido idêntico, ou falha."""

    def __init__(self, gravacoes: Gravacoes) -> None:
        self.gravacoes = gravacoes
        self.chamadas: list[httpx2.Request] = []
        #: nomes das gravações usadas, na ordem
        self.usadas: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.chamadas.append(request)
        nome = self.gravacoes.achar(request)
        if nome is None:
            raise AssertionError(
                "o cliente fez um pedido sem gravação correspondente: "
                f"{request.method} {request.url} accept={request.headers['accept']!r} "
                f"if-none-match={request.headers.get('if-none-match')!r}"
            )
        self.usadas.append(nome)
        return self.gravacoes.resposta(nome)


class Roteiro:
    """Transporte que devolve as respostas na ordem dada e guarda os pedidos.

    Cada item é um ``httpx2.Response`` ou um chamável ``(request) -> Response``. A
    última resposta se repete quando os pedidos passam do roteiro, a menos que
    ``estrito`` (o padrão) peça falha.
    """

    def __init__(self, *respostas: Any, estrito: bool = True) -> None:
        self.respostas: list[Any] = list(respostas)
        self.estrito = estrito
        self.chamadas: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.chamadas.append(request)
        indice = len(self.chamadas) - 1
        if indice >= len(self.respostas):
            if self.estrito:
                raise AssertionError(f"pedido além do roteiro: {request.url}")
            indice = len(self.respostas) - 1
        item: Any = self.respostas[indice]
        if isinstance(item, httpx2.Response):
            return item
        return item(request)

    @property
    def params(self) -> list[dict[str, str]]:
        return [dict(c.url.params) for c in self.chamadas]


def resposta(
    status: int = 200,
    corpo: Any = None,
    *,
    tipo: str = "application/json",
    **cabecalhos: str,
) -> httpx2.Response:
    """Resposta artesanal: ``dict``/``list`` vira JSON; ``str``/``bytes`` vai cru."""
    headers = {"content-type": tipo, **cabecalhos}
    if corpo is None:
        return httpx2.Response(status, headers=cabecalhos, content=b"")
    if isinstance(corpo, str):
        corpo = corpo.encode("utf-8")
    elif not isinstance(corpo, bytes):
        corpo = json.dumps(corpo).encode("utf-8")
    return httpx2.Response(status, headers=headers, content=corpo)


def problema(tipo: str, status: int, **extra: Any) -> httpx2.Response:
    """Resposta Problem Details artesanal (``application/problem+json``)."""
    corpo = {
        "type": f"https://docs.quantilica.com/problems/{tipo}",
        "title": tipo,
        "status": status,
        "detail": "detalhe",
        "instance": "/api/v2/x",
        **extra,
    }
    return resposta(status, corpo, tipo="application/problem+json")


class Fabrica:
    """Cria o cliente do modo da vez (síncrono ou assíncrono) sobre um transporte.

    ``r(valor)`` espera o resultado quando o cliente é assíncrono, de modo que o mesmo
    corpo de teste serve aos dois clientes: ``r(q.series("bcb:433").metadata())``.
    """

    def __init__(self, modo: str) -> None:
        self.modo = modo
        self.assincrono = modo == "async"
        #: esperas pedidas pelo cliente (em vez de dormir de verdade)
        self.sleeps: list[float] = []
        self._http: list[Any] = []

    def __call__(
        self, handler: Callable[[httpx2.Request], httpx2.Response], chave=CHAVE, **kw
    ):
        transporte = httpx2.MockTransport(handler)
        if self.assincrono:

            async def dormir(segundos: float) -> None:
                self.sleeps.append(segundos)

            http = httpx2.AsyncClient(transport=transporte)
            kw.setdefault("sleep", dormir)
            cliente = AsyncQuantilica(chave, http_client=http, **kw)
        else:
            http = httpx2.Client(transport=transporte)
            kw.setdefault("sleep", self.sleeps.append)
            cliente = Quantilica(chave, http_client=http, **kw)
        self._http.append(http)
        return cliente

    @staticmethod
    def r(valor: Any) -> Any:
        return asyncio.run(_esperar(valor)) if inspect.isawaitable(valor) else valor

    def fechar(self) -> None:
        for http in self._http:
            if isinstance(http, httpx2.AsyncClient):
                asyncio.run(http.aclose())
            else:
                http.close()


async def _esperar(aguardavel: Any) -> Any:
    return await aguardavel
