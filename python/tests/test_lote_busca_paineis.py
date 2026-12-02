"""Lote, busca, lançamentos e painéis: o que o cliente devolve da resposta gravada."""

import datetime as dt

import pandas as pd
import polars as pl
import pytest
from apoio import Roteiro, resposta

from quantilica.api import BatchResult, NotFoundError

LOTE = ["bcb:433", "bcb:9999991"]


@pytest.fixture()
def lote(fabrica, r, replay) -> BatchResult:
    return r(fabrica(replay).batch(LOTE, start="2025-05-01"))


def test_lote_separa_encontradas_e_ausentes(lote):
    assert lote.found == ["bcb:433"]
    assert lote.missing == ["bcb:9999991"]
    assert [i["qsid"] for i in lote.items] == LOTE


def test_lote_to_dict_indexa_por_qsid(lote, gravacoes):
    por_qsid = lote.to_dict()
    assert list(por_qsid) == LOTE
    assert por_qsid["bcb:433"]["found"] is True
    assert por_qsid["bcb:9999991"] == {"qsid": "bcb:9999991", "found": False}
    assert por_qsid["bcb:433"]["meta"]["unit"] == "%"
    assert lote.items == gravacoes.corpo("lote")["data"]


def test_lote_to_polars_e_longo_e_ignora_as_ausentes(lote):
    frame = lote.to_polars()
    assert frame.columns == ["qsid", "date", "value"]
    assert frame.schema == {"qsid": pl.String, "date": pl.Date, "value": pl.Float64}
    assert frame["qsid"].to_list() == ["bcb:433"] * 3
    assert frame["date"].to_list() == [
        dt.date(2025, 5, 1),
        dt.date(2025, 6, 1),
        dt.date(2025, 7, 1),
    ]
    assert frame["value"].to_list() == [0.26, 0.24, 0.3]


def test_lote_to_pandas(lote):
    frame = lote.to_pandas()
    assert isinstance(frame, pd.DataFrame)
    assert list(frame.columns) == ["qsid", "date", "value"]
    assert len(frame) == 3


def test_lote_sem_datas_traz_a_serie_inteira(fabrica, r, replay):
    out = r(fabrica(replay).batch(["bcb:433"]))
    assert replay.usadas == ["lote_sem_datas"]
    assert out.found == ["bcb:433"] and out.missing == []
    assert out.to_polars().height == 6


def test_lote_so_com_ausentes_gera_frame_vazio_com_esquema():
    out = BatchResult([{"qsid": "bcb:1", "found": False}])
    frame = out.to_polars()
    assert frame.height == 0
    assert frame.schema == {"qsid": pl.String, "date": pl.Date, "value": pl.Float64}
    assert out.found == []


def test_lote_misto_empilha_as_series_na_ordem():
    out = BatchResult(
        [
            {
                "qsid": "a:1",
                "found": True,
                "data": [{"date": "2025-01-01", "value": 1.0}],
            },
            {"qsid": "a:2", "found": False},
            {
                "qsid": "a:3",
                "found": True,
                "data": [{"date": "2025-02-01", "value": None}],
            },
            {"qsid": "a:4", "found": True},  # sem "data": nenhuma linha
        ]
    )
    frame = out.to_polars()
    assert frame["qsid"].to_list() == ["a:1", "a:3"]
    assert frame["value"].to_list() == [1.0, None]
    assert out.found == ["a:1", "a:3", "a:4"] and out.missing == ["a:2"]


def test_busca_devolve_a_lista_de_resultados(fabrica, r, replay):
    hits = r(fabrica(replay).search("IPCA", source="bcb"))
    assert isinstance(hits, list)
    assert [h["qsid"] for h in hits] == ["bcb:433"]
    assert hits[0]["source"] == "bcb"
    assert hits[0]["unit"] == "%"


def test_busca_sem_resultados_e_lista_vazia(fabrica, r, replay):
    assert r(fabrica(replay).search("zzzinexistente")) == []


def test_lancamentos_devolvem_a_lista(fabrica, r, replay):
    itens = r(fabrica(replay).releases(source="bcb"))
    assert [(i["source"], i["dataset"], i["period"]) for i in itens] == [
        ("bcb", "sgs", "2025-06")
    ]


def test_painel_devolve_os_metadados(fabrica, r, replay):
    painel = r(fabrica(replay).dashboards("painel-exemplo"))
    assert painel["slug"] == "painel-exemplo"
    assert painel["qsids"] == ["bcb:433"]
    assert painel["visibility"] == "public"


def test_painel_com_data_devolve_os_dados_resolvidos(fabrica, r, replay, gravacoes):
    dados = r(fabrica(replay).dashboards("painel-exemplo", data=True))
    assert dados == gravacoes.corpo("painel_dados")
    assert dados["n_series"] == 1
    assert [w["type"] for w in dados["sections"][0]["widgets"]] == ["kpi", "line"]


def test_painel_inexistente_e_not_found(fabrica, r, gravacoes):
    roteiro = Roteiro(gravacoes.resposta("erro_painel_inexistente"))
    with pytest.raises(NotFoundError) as exc:
        r(fabrica(roteiro).dashboards("nao-existe"))
    assert exc.value.status == 404


def test_listas_vazias_do_servidor_nao_quebram(fabrica, r):
    roteiro = Roteiro(
        lambda _r: resposta(200, {"data": [], "meta": {}}),
        lambda _r: resposta(200, {"data": [], "meta": {}}),
        lambda _r: resposta(200, {"data": [], "meta": {}}),
    )
    q = fabrica(roteiro)
    assert r(q.search("x")) == []
    assert r(q.releases()) == []
    assert r(q.batch([])).found == []
