"""Revisões (``/series/{qsid}/revisions``): paginação, filtros e conversão em frame."""

import datetime as dt
import json

import pandas as pd
import polars as pl
import pytest
from apoio import Roteiro, resposta

from quantilica.api import (
    PlanUpgradeRequiredError,
    RevisionsResult,
    VintageCoverageError,
)

COLUNAS = [
    "entity", "period", "date", "date_end", "dimensions", "measure", "type",
    "previous_value", "value", "recorded_at", "origin",
]  # fmt: skip


def test_atalho_segue_o_cursor_e_junta_os_eventos(fabrica, r, replay, gravacoes):
    q = fabrica(replay)
    out = r(q.revisions("bcb:433", limit=2))
    assert replay.usadas == ["revisoes_p1", "revisoes_p2"]
    esperado = (
        gravacoes.corpo("revisoes_p1")["data"] + gravacoes.corpo("revisoes_p2")["data"]
    )
    assert out.rows == esperado
    assert [row["type"] for row in out.rows] == ["delete", "insert", "update"]
    assert out.coverage_start == "2026-05-31T12:00:00+00:00"
    assert out.meta == gravacoes.corpo("revisoes_p2")["meta"]
    assert replay.chamadas[0].url.path == "/api/v2/series/bcb:433/revisions"


def test_serie_revisions_e_o_mesmo_que_o_atalho(fabrica, r, replay):
    q = fabrica(replay)
    a = r(q.series("bcb:433").revisions(limit=2))
    b = r(q.revisions("bcb:433", limit=2))
    assert a == b


def test_all_pages_false_so_le_a_primeira_pagina(fabrica, r, replay, gravacoes):
    out = r(fabrica(replay).series("bcb:433").revisions(limit=2, all_pages=False))
    assert replay.usadas == ["revisoes_p1"]
    assert out.rows == gravacoes.corpo("revisoes_p1")["data"]
    assert out.meta["next_cursor"]


def test_filtros_de_data_e_instante_vao_na_query_gravada(fabrica, r, replay):
    q = fabrica(replay)
    out = r(
        q.revisions(
            "bcb:433",
            start=dt.date(2025, 1, 1),
            end="2025-07-01",
            since=dt.datetime(2026, 6, 1, 12, 30, tzinfo=dt.UTC),
        )
    )
    assert replay.usadas == ["revisoes_filtros"]
    assert len(out.rows) == 3


def test_since_em_data_e_em_texto(fabrica, r):
    roteiro = Roteiro(
        lambda _r: resposta(200, {"data": [], "meta": {"coverage_start": None}}),
        lambda _r: resposta(200, {"data": [], "meta": {"coverage_start": None}}),
    )
    q = fabrica(roteiro)
    r(q.revisions("bcb:433", since=dt.date(2026, 6, 1)))
    r(q.revisions("bcb:433", since="2026-06-01T10:00:00-03:00"))
    assert roteiro.params == [
        {"since": "2026-06-01"},
        {"since": "2026-06-01T10:00:00-03:00"},
    ]


def test_since_sem_fuso_falha_antes_do_pedido(fabrica, r):
    roteiro = Roteiro()
    q = fabrica(roteiro)
    with pytest.raises(ValueError, match="fuso"):
        r(q.revisions("bcb:433", since=dt.datetime(2026, 6, 1)))
    with pytest.raises(TypeError, match="since"):
        r(q.revisions("bcb:433", since=1))
    assert roteiro.chamadas == []


def test_sem_filtros_a_query_vai_vazia(fabrica, r):
    roteiro = Roteiro(
        lambda _r: resposta(200, {"data": [], "meta": {"coverage_start": None}})
    )
    r(fabrica(roteiro).revisions("bcb:433"))
    assert roteiro.params == [{}]


def test_revisoes_de_conjunto_publicado_trazem_a_chave_do_painel(fabrica, r, replay):
    out = r(fabrica(replay).revisions("cs:infosiga/sinistros/sinistros"))
    assert replay.usadas == ["cs_revisoes"]
    assert [row["entity"] for row in out.rows] == ["MG", "ES", "SP"]
    assert out.rows[0]["dimensions"] == {"tipo_registro": "fatal"}
    assert out.rows[0]["measure"] == "sinistros"


def test_erros_de_revisoes_sao_tipados(fabrica, r, gravacoes):
    roteiro = Roteiro(
        gravacoes.resposta("erro_plano_sem_vintage"),
        gravacoes.resposta("erro_vintage_sem_cobertura"),
    )
    q = fabrica(roteiro)
    with pytest.raises(PlanUpgradeRequiredError):
        r(q.revisions("bcb:433"))
    with pytest.raises(VintageCoverageError) as exc:
        r(q.revisions("bcb:433"))
    assert exc.value.coverage_start == "2026-05-31T12:00:00+00:00"


def test_to_dict(fabrica, r, replay, gravacoes):
    out = r(fabrica(replay).revisions("bcb:433", limit=2))
    assert out.to_dict() == {"data": out.rows, "meta": out.meta}


# --- conversão ---


def test_to_polars_tem_colunas_fixas_e_tipos(fabrica, r, replay):
    out = r(fabrica(replay).revisions("bcb:433", limit=2))
    frame = out.to_polars()
    assert frame.columns == COLUNAS
    assert frame.height == 3
    assert frame.schema["date"] == pl.Date
    assert frame.schema["date_end"] == pl.Date
    assert frame.schema["recorded_at"] == pl.Datetime("us", "UTC")
    assert frame.schema["previous_value"] == pl.Float64
    assert frame["type"].to_list() == ["delete", "insert", "update"]
    assert frame["previous_value"].to_list() == [1.31, None, 0.42]
    assert frame["value"].to_list() == [None, 0.3, 0.5]
    assert frame["origin"].to_list() == ["bcb-sgs"] * 3
    assert frame["date_end"].null_count() == 3
    assert frame["entity"].null_count() == 3  # série simples não tem entidade


def test_to_polars_de_painel_leva_dimensoes_como_json(fabrica, r, replay):
    frame = r(fabrica(replay).revisions("cs:infosiga/sinistros/sinistros")).to_polars()
    assert frame["entity"].to_list() == ["MG", "ES", "SP"]
    assert frame["period"].to_list() == ["2026-05"] * 3
    assert json.loads(frame["dimensions"][0]) == {"tipo_registro": "fatal"}
    assert frame["measure"].to_list() == ["sinistros"] * 3


def test_to_polars_sem_eventos_mantem_as_colunas():
    frame = RevisionsResult([], {"coverage_start": None}).to_polars()
    assert frame.columns == COLUNAS and frame.height == 0


def test_colunas_opcionais_so_entram_quando_alguma_linha_as_traz():
    base = {"type": "delete", "recorded_at": "2025-04-02T12:00:00+00:00"}
    rows = [
        base
        | {
            "entity": "NTN-B",
            "date": "2025-03-01",
            "count": 2,
            "unit_price": 3500.5,
            "quantity": 1.5,
            "previous_value": 100.0,
        },
        base
        | {
            "entity": "NTN-B",
            "date": "2025-03-01",
            "type": "insert",
            "count": 1,
            "value": 50.0,
        },
    ]
    frame = RevisionsResult(rows).to_polars()
    assert frame.columns == [*COLUNAS, "count", "unit_price", "quantity"]
    assert frame.schema["count"] == pl.Int64
    assert frame["count"].to_list() == [2, 1]
    assert frame["unit_price"].to_list() == [3500.5, None]
    assert frame["quantity"].to_list() == [1.5, None]
    assert (
        RevisionsResult(rows).rows[0]["count"] == 2
    )  # as linhas brutas não perdem nada


def test_to_pandas(fabrica, r, replay):
    frame = r(fabrica(replay).revisions("bcb:433", limit=2)).to_pandas()
    assert isinstance(frame, pd.DataFrame)
    assert list(frame.columns) == COLUNAS
    assert len(frame) == 3
    assert str(frame["recorded_at"].dtype).startswith("datetime64[us, UTC]")


def test_cobertura_ausente_e_none():
    assert RevisionsResult([], {}).coverage_start is None
    assert RevisionsResult(
        [], {"coverage_start": "2026-01-01T00:00:00+00:00"}
    ).coverage_start
