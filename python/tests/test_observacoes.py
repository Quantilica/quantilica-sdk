"""Observações: paginação, formatos, vintage, SDMX-JSON e conversão em polars/pandas."""

import datetime as dt
import io

import pandas as pd
import polars as pl
import pytest
from apoio import Roteiro, resposta

from quantilica.api import (
    InvalidParameterError,
    ObservationsResult,
    PlanUpgradeRequiredError,
    VintageCoverageError,
    VintageNotSupportedError,
    VintageTooRecentError,
)
from quantilica.api.client import PAGE_MAX, SDMX_DATA_ACCEPT

UTC = dt.UTC
INSTANTE = "2026-06-01T13:30:00+00:00"


# --- paginação ---


def test_segue_o_cursor_ate_o_fim_e_junta_as_paginas(fabrica, r, replay, gravacoes):
    q = fabrica(replay)
    out = r(q.series("bcb:433").observations(limit=2))
    assert replay.usadas == [
        "observacoes_paginada_p1",
        "observacoes_paginada_p2",
        "observacoes_paginada_p3",
    ]
    assert out.rows == gravacoes.corpo("observacoes")["data"]
    assert len(out.rows) == 6
    # a meta é a da última página
    assert out.meta["next_cursor"] is None
    # o cursor viaja como veio, sem reescrita
    cursor = gravacoes.corpo("observacoes_paginada_p1")["meta"]["next_cursor"]
    assert replay.chamadas[1].url.params["cursor"] == cursor


def test_all_pages_false_para_na_primeira_pagina(fabrica, r, replay, gravacoes):
    q = fabrica(replay)
    out = r(q.series("bcb:433").observations(limit=2, all_pages=False))
    assert replay.usadas == ["observacoes_paginada_p1"]
    assert out.rows == gravacoes.corpo("observacoes")["data"][:2]
    assert out.meta["next_cursor"]


def test_pagina_sem_cursor_nao_gera_segundo_pedido(fabrica, r, replay):
    q = fabrica(replay)
    r(q.series("bcb:433").observations())
    assert replay.usadas == ["observacoes"]


# --- formatos ---


def test_csv_pede_o_teto_de_linhas_e_devolve_as_linhas(fabrica, r, replay, gravacoes):
    q = fabrica(replay)
    out = r(q.series("bcb:433").observations(format="csv"))
    assert replay.usadas == ["observacoes_csv"]
    assert replay.chamadas[0].url.params["limit"] == str(PAGE_MAX)
    assert out.format == "csv"
    assert out.raw == gravacoes.conteudo("observacoes_csv")
    assert out.rows == gravacoes.corpo("observacoes")["data"]
    assert out.meta == {}


def test_parquet_pede_o_teto_de_linhas_e_devolve_as_linhas(
    fabrica, r, replay, gravacoes
):
    q = fabrica(replay)
    out = r(q.series("bcb:433").observations(format="parquet"))
    assert replay.usadas == ["observacoes_parquet"]
    assert out.format == "parquet"
    assert out.rows == gravacoes.corpo("observacoes")["data"]
    frame = out.to_polars()
    assert frame.shape == (6, 2)
    assert frame["value"].to_list() == [row["value"] for row in out.rows]
    assert frame.schema["date"] == pl.Date


def test_csv_com_valor_vazio_vira_none(fabrica, r):
    roteiro = Roteiro(
        resposta(200, "date,value\n2025-01-01,\n2025-02-01,1.5\n", tipo="text/csv")
    )
    out = r(fabrica(roteiro).series("bcb:1").observations(format="csv"))
    assert out.rows == [
        {"date": "2025-01-01", "value": None},
        {"date": "2025-02-01", "value": 1.5},
    ]
    assert out.to_polars()["value"].to_list() == [None, 1.5]


def test_csv_e_parquet_de_conjunto_publicado_mantem_as_colunas(fabrica, r):
    texto = "geo_id,period,value\nSP,2026-05,2\nRJ,2026-05,\n"
    roteiro = Roteiro(resposta(200, texto, tipo="text/csv"))
    out = r(fabrica(roteiro).series("cs:x/y/z").observations(format="csv"))
    assert out.rows == [
        {"geo_id": "SP", "period": "2026-05", "value": 2.0},
        {"geo_id": "RJ", "period": "2026-05", "value": None},
    ]
    assert out.to_csv() == "geo_id,period,value\nSP,2026-05,2.0\nRJ,2026-05,\n"

    buffer = io.BytesIO()
    pl.DataFrame(
        {"geo_id": ["SP"], "period": ["2026-05"], "value": [2.0]}
    ).write_parquet(buffer)
    roteiro = Roteiro(
        resposta(200, buffer.getvalue(), tipo="application/vnd.apache.parquet")
    )
    out = r(fabrica(roteiro).series("cs:x/y/z").observations(format="parquet"))
    assert out.rows == [{"geo_id": "SP", "period": "2026-05", "value": 2.0}]
    assert out.to_polars().columns == ["geo_id", "period", "value"]


def test_csv_respeita_o_limite_dado(fabrica, r):
    roteiro = Roteiro(resposta(200, "date,value\n", tipo="text/csv"))
    r(fabrica(roteiro).series("bcb:1").observations(format="csv", limit=7))
    assert roteiro.params == [{"format": "csv", "limit": "7"}]


# --- vintage ---


def test_vintage_em_texto_e_exposto_na_meta(fabrica, r, replay, gravacoes):
    q = fabrica(replay)
    out = r(q.series("bcb:433").observations(vintage=INSTANTE))
    assert replay.usadas == ["observacoes_vintage_apos_alta"]
    assert out.vintage == INSTANTE
    assert out.vintage_coverage_start == "2026-05-31T12:00:00+00:00"
    assert out.rows == gravacoes.corpo("observacoes_vintage_apos_alta")["data"]
    # o valor revisado (jan) e a série que ainda tinha fevereiro
    assert out.rows[0] == {"date": "2025-01-01", "value": 0.5}
    assert "2025-02-01" in [row["date"] for row in out.rows]


def test_vintage_aceita_data_e_datetime_utc(fabrica, r, replay):
    q = fabrica(replay)
    r(q.series("bcb:433").observations(vintage=dt.date(2026, 5, 31)))
    r(
        q.series("bcb:433").observations(
            vintage=dt.datetime(2026, 6, 1, 13, 30, tzinfo=UTC)
        )
    )
    assert replay.usadas == [
        "observacoes_vintage_data",
        "observacoes_vintage_apos_alta",
    ]


def test_vintage_com_outro_fuso_vai_com_o_deslocamento_original(fabrica, r):
    roteiro = Roteiro(
        lambda _r: resposta(200, {"data": [], "meta": {"next_cursor": None}})
    )
    br = dt.timezone(dt.timedelta(hours=-3))
    q = fabrica(roteiro)
    r(
        q.series("bcb:433").observations(
            vintage=dt.datetime(2026, 6, 1, 10, 30, tzinfo=br)
        )
    )
    assert roteiro.params == [
        {"format": "json", "vintage": "2026-06-01T10:30:00-03:00"}
    ]


def test_vintage_e_as_of_sao_independentes(fabrica, r):
    roteiro = Roteiro(
        lambda _r: resposta(200, {"data": [], "meta": {"next_cursor": None}})
    )
    q = fabrica(roteiro)
    r(q.series("bcb:433").observations(vintage="2026-05-31", as_of="2025-03-31"))
    assert roteiro.params == [
        {"format": "json", "vintage": "2026-05-31", "as_of": "2025-03-31"}
    ]


def test_vintage_em_texto_vazio_vale_ausente(fabrica, r):
    roteiro = Roteiro(
        lambda _r: resposta(200, {"data": [], "meta": {"next_cursor": None}})
    )
    r(fabrica(roteiro).series("bcb:433").observations(vintage="   "))
    assert roteiro.params == [{"format": "json"}]


def test_vintage_sem_o_parametro_nao_traz_meta_de_vintage(fabrica, r, replay):
    out = r(fabrica(replay).series("bcb:433").observations())
    assert out.vintage is None and out.vintage_coverage_start is None


def test_vintage_com_formato_csv_tambem_vai(fabrica, r, replay, gravacoes):
    q = fabrica(replay)
    out = r(q.series("bcb:433").observations(format="csv", vintage="2026-05-31"))
    assert replay.usadas == ["observacoes_vintage_csv"]
    assert out.vintage is None  # csv não traz meta
    assert len(out.rows) == 6


def test_datetime_sem_fuso_falha_antes_de_qualquer_pedido(fabrica, r):
    roteiro = Roteiro()
    q = fabrica(roteiro)
    with pytest.raises(ValueError, match="fuso"):
        r(q.series("bcb:433").observations(vintage=dt.datetime(2026, 6, 1, 10, 0)))
    assert roteiro.chamadas == []


def test_vintage_de_tipo_errado_e_type_error(fabrica, r):
    roteiro = Roteiro()
    q = fabrica(roteiro)
    with pytest.raises(TypeError, match="vintage"):
        r(q.series("bcb:433").observations(vintage=20260601))
    assert roteiro.chamadas == []


def test_vintage_sem_cobertura(fabrica, r, replay):
    q = fabrica(replay)
    with pytest.raises(VintageCoverageError) as exc:
        r(q.series("bcb:433").observations(vintage="2026-05-29T12:00:00+00:00"))
    assert exc.value.status == 400
    assert exc.value.coverage_start == "2026-05-31T12:00:00+00:00"
    assert exc.value.vintage == "2026-05-29T12:00:00+00:00"
    assert exc.value.problem["coverage_start"] == exc.value.coverage_start


def test_vintage_recente_demais(fabrica, r, gravacoes, replay):
    pedido = gravacoes.pedido("erro_vintage_recente")["query"]["vintage"]
    q = fabrica(replay)
    with pytest.raises(VintageTooRecentError) as exc:
        r(q.series("bcb:433").observations(vintage=pedido))
    assert exc.value.vintage == pedido
    assert (
        exc.value.latest_allowed
        == gravacoes.corpo("erro_vintage_recente")["latest_allowed"]
    )


def test_vintage_em_fonte_sem_historico(fabrica, r, replay):
    q = fabrica(replay)
    with pytest.raises(VintageNotSupportedError) as exc:
        r(
            q.series("td:investidores/novos").observations(
                vintage="2026-06-01T12:30:00+00:00"
            )
        )
    assert exc.value.extra["source"] == "td"
    assert exc.value.extra["qsid"] == "td:investidores/novos"


def test_vintage_em_plano_sem_o_recurso(fabrica, r, gravacoes):
    roteiro = Roteiro(gravacoes.resposta("erro_plano_sem_vintage"))
    q = fabrica(roteiro)
    with pytest.raises(PlanUpgradeRequiredError) as exc:
        r(q.series("bcb:433").observations(vintage="2026-06-01T12:30:00+00:00"))
    assert (exc.value.plan, exc.value.entitlement) == ("pro", "vintage")


# --- SDMX-JSON em /observations ---


def test_sdmx_json_devolve_a_mensagem_e_pede_o_media_type(
    fabrica, r, replay, gravacoes
):
    q = fabrica(replay)
    msg = r(
        q.series("cs:infosiga/sinistros/sinistros").observations(format="sdmx-json")
    )
    assert replay.usadas == ["cs_observacoes_sdmx"]
    assert isinstance(msg, dict)
    assert msg == gravacoes.corpo("cs_observacoes_sdmx")
    assert msg["$schema"].startswith("https://json.sdmx.org/")
    assert replay.chamadas[0].headers["accept"] == SDMX_DATA_ACCEPT


def test_sdmx_json_e_um_pedido_so_mesmo_com_next_cursor(fabrica, r):
    corpo = {"meta": {"next_cursor": "c2"}, "data": {}}
    roteiro = Roteiro(resposta(200, corpo, tipo=SDMX_DATA_ACCEPT))
    out = r(fabrica(roteiro).series("cs:x/y/z").observations(format="sdmx-json"))
    assert out == corpo
    assert len(roteiro.chamadas) == 1


def test_sdmx_json_leva_filtros_e_vintage(fabrica, r):
    roteiro = Roteiro(resposta(200, {"data": {}}, tipo=SDMX_DATA_ACCEPT))
    q = fabrica(roteiro)
    r(
        q.series("cs:x/y/z").observations(
            format="sdmx-json", start="2025-01-01", vintage="2025-04-01"
        )
    )
    assert roteiro.params == [
        {"format": "sdmx-json", "start": "2025-01-01", "vintage": "2025-04-01"}
    ]


def test_sdmx_json_fora_dos_conjuntos_publicados_e_400_tipado(fabrica, r, replay):
    q = fabrica(replay)
    with pytest.raises(InvalidParameterError) as exc:
        r(q.series("bcb:433").observations(format="sdmx-json"))
    assert exc.value.extra["parameter"] == "format"


# --- resultados ---


@pytest.fixture()
def resultado(fabrica, r, replay) -> ObservationsResult:
    return r(fabrica(replay).series("bcb:433").observations())


def test_to_dict_traz_data_e_meta(resultado, gravacoes):
    assert resultado.to_dict() == gravacoes.corpo("observacoes")
    assert resultado.meta["unit"] == "%"
    assert resultado.meta["periodicity"] == "monthly"


def test_to_polars_tem_colunas_e_tipos_estaveis(resultado):
    frame = resultado.to_polars()
    assert frame.columns == ["date", "value"]
    assert frame.schema == {"date": pl.Date, "value": pl.Float64}
    assert frame["date"][0] == dt.date(2025, 1, 1)
    assert frame["value"].to_list() == [0.5, 0.56, 0.38, 0.26, 0.24, 0.3]


def test_to_pandas_tem_o_mesmo_conteudo(resultado):
    frame = resultado.to_pandas()
    assert isinstance(frame, pd.DataFrame)
    assert list(frame.columns) == ["date", "value"]
    assert len(frame) == 6
    assert frame["value"].tolist() == [0.5, 0.56, 0.38, 0.26, 0.24, 0.3]
    assert str(frame["value"].dtype) == "float64"
    assert pd.api.types.is_datetime64_any_dtype(frame["date"])


def test_to_csv_reproduz_as_linhas(resultado, gravacoes):
    texto = resultado.to_csv()
    assert texto == gravacoes.texto("observacoes_csv")
    assert pl.read_csv(io.StringIO(texto)).shape == (6, 2)


def test_resultado_vazio_ainda_tem_o_esquema():
    vazio = ObservationsResult([])
    frame = vazio.to_polars()
    assert frame.height == 0
    assert frame.schema == {"date": pl.Date, "value": pl.Float64}
    assert vazio.to_csv() == "date,value\n"
    assert vazio.to_dict() == {"data": [], "meta": {}}
    assert vazio.vintage is None


def test_valor_nulo_vira_null_no_polars_e_vazio_no_csv():
    res = ObservationsResult([{"date": "2025-01-01", "value": None}])
    assert res.to_polars()["value"].to_list() == [None]
    assert res.to_csv() == "date,value\n2025-01-01,\n"


# --- conjuntos publicados (cs:) em JSON ---


def test_conjunto_publicado_em_json_guarda_linhas_e_meta_como_vieram(
    fabrica, r, replay, gravacoes
):
    out = r(fabrica(replay).series("cs:infosiga/sinistros/sinistros").observations())
    assert out.rows == gravacoes.corpo("cs_observacoes_json")["data"]
    assert out.meta["dataset_type"] == "cross_section"
    assert out.meta["entity_column"] == "geo_id"
    assert out.rows[0]["geo_id"] == "ES"
    assert out.to_dict()["meta"] == out.meta


def test_conjunto_publicado_em_json_converte_no_formato_longo(fabrica, r, replay):
    out = r(fabrica(replay).series("cs:infosiga/sinistros/sinistros").observations())
    frame = out.to_polars()
    assert frame.height == len(out.rows) == 3
    assert frame.columns == list(out.rows[0])
    assert frame["geo_id"].to_list() == [row["geo_id"] for row in out.rows]
    assert frame["period"].to_list() == [row["period"] for row in out.rows]
    assert frame["value"].dtype.is_float()
    assert out.to_pandas().shape == (3, len(out.rows[0]))
    linhas = out.to_csv().splitlines()
    assert linhas[0] == ",".join(out.rows[0])
    assert len(linhas) == 4
    assert linhas[1].startswith(f"{out.rows[0]['geo_id']},")


def test_formato_longo_aceita_chave_ausente_e_valor_inteiro():
    out = ObservationsResult(
        [
            {"geo_id": "SP", "period": "2026-05", "value": 2},
            {"geo_id": "RJ", "period": "2026-05", "value": None, "tipo": "fatal"},
        ]
    )
    frame = out.to_polars()
    assert frame.columns == ["geo_id", "period", "value", "tipo"]
    assert frame["value"].to_list() == [2.0, None]
    assert frame["tipo"].to_list() == [None, "fatal"]
    assert out.to_csv() == (
        "geo_id,period,value,tipo\nSP,2026-05,2,\nRJ,2026-05,,fatal\n"
    )
