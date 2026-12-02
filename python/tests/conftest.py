"""Fixtures da suíte; gravações e transportes de apoio estão em ``apoio.py``."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from apoio import Fabrica, Gravacoes, Replay


@pytest.fixture(scope="session")
def gravacoes() -> Gravacoes:
    return Gravacoes()


@pytest.fixture()
def replay(gravacoes: Gravacoes) -> Replay:
    return Replay(gravacoes)


@pytest.fixture(params=["sync", "async"])
def fabrica(request: pytest.FixtureRequest) -> Iterator[Fabrica]:
    f = Fabrica(request.param)
    yield f
    f.fechar()


@pytest.fixture()
def r(fabrica: Fabrica) -> Callable[[Any], Any]:
    return fabrica.r


@pytest.fixture()
def fabrica_sync() -> Iterator[Fabrica]:
    f = Fabrica("sync")
    yield f
    f.fechar()


@pytest.fixture()
def fabrica_async() -> Iterator[Fabrica]:
    f = Fabrica("async")
    yield f
    f.fechar()
