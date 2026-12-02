"""SDMX: ``structure()`` (estrutura) e ``sdmx_data()`` (dado em JSON e CSV)."""

import csv
import io

import polars as pl
import pytest
from apoio import CHAVE, Roteiro, problema, resposta

from quantilica.api import (
    InvalidParameterError,
    NotFoundError,
    PayloadTooLargeError,
    QuantilicaError,
)
from quantilica.api.client import (
    SDMX_AGENCY,
    SDMX_DATA_ACCEPT,
    SDMX_DATA_CSV_ACCEPT,
    SDMX_STRUCTURE_ACCEPT,
)

DSD = "DSD_INFOSIGA__SINISTROS"
FLUXO = "DF_INFOSIGA__SINISTROS__SINISTROS"
ESTRUTURA_VAZIA = {"meta": {}, "data": {}}


def estrutura_ok(_request=None):
    return resposta(200, ESTRUTURA_VAZIA, tipo=SDMX_STRUCTURE_ACCEPT)


def dados_ok(_request=None):
    return resposta(200, {"data": {}}, tipo=SDMX_DATA_ACCEPT)


def caminho_apos(roteiro: Roteiro, marcador: str) -> list[str]:
    return [c.url.path.split(marcador)[1] for c in roteiro.chamadas]


# --- estrutura ---


def test_constantes_do_sdmx():
    assert SDMX_AGENCY == "QUANTILICA"
    assert SDMX_DATA_ACCEPT == "application/vnd.sdmx.data+json; version=2.1.0"
    assert SDMX_STRUCTURE_ACCEPT == "application/vnd.sdmx.structure+json; version=2.1.0"
    assert SDMX_DATA_CSV_ACCEPT == "application/vnd.sdmx.data+csv; version=2.0.0"


def test_estrutura_da_dsd_pelo_caminho_rest_e_sem_credencial(
    fabrica, r, replay, gravacoes
):
    q = fabrica(replay)  # o cliente TEM chave; a rota é aberta e ela não pode ir
    out = r(q.structure("datastructure", id=DSD, version="1.0"))
    assert replay.usadas == ["estrutura_dsd"]
    assert out == gravacoes.corpo("estrutura_dsd")
    assert out["data"]["dataStructures"][0]["id"] == DSD
    chamada = replay.chamadas[0]
    assert "authorization" not in chamada.headers
    assert chamada.headers["accept"] == SDMX_STRUCTURE_ACCEPT
    assert CHAVE not in str(chamada.headers)


def test_estrutura_com_references_e_detail(fabrica, r, replay):
    q = fabrica(replay)
    out = r(
        q.structure(
            "datastructure",
            id=DSD,
            version="1.0",
            references=["children", "parents"],
            detail="allstubs",
        )  # fmt: skip
    )
    assert replay.usadas == ["estrutura_dsd_resumo"]
    assert out["data"]["dataStructures"][0]["id"] == DSD
    assert out["data"]["codelists"]


def test_estrutura_references_em_texto(fabrica, r):
    roteiro = Roteiro(estrutura_ok)
    r(fabrica(roteiro).structure("dataflow", references="descendants"))
    assert roteiro.params == [{"references": "descendants"}]


def test_estrutura_de_todos_os_fluxos_em_resumo(fabrica, r, replay):
    out = r(fabrica(replay).structure("dataflow", detail="allstubs"))
    assert replay.usadas == ["estrutura_fluxos_resumo"]
    assert FLUXO in [f["id"] for f in out["data"]["dataflows"]]


def test_estrutura_de_um_item_de_codelist(fabrica, r, replay):
    out = r(
        fabrica(replay).structure("codelist", id="CL_FREQ", version="1.0", item="M")
    )
    assert replay.usadas == ["estrutura_item_de_codelist"]
    assert [c["id"] for cl in out["data"]["codelists"] for c in cl["codes"]] == ["M"]


def test_estrutura_curinga_sem_resultado_e_dict_vazio(fabrica, r, replay):
    assert r(fabrica(replay).structure("dataflow", agency="OUTRA")) == {}
    assert replay.usadas == ["estrutura_curinga_vazio"]


def test_estrutura_inexistente_e_not_found(fabrica, r, replay):
    with pytest.raises(NotFoundError):
        r(fabrica(replay).structure("dataflow", id="DF_NADA"))


def test_estrutura_funciona_sem_api_key(fabrica, r, replay):
    q = fabrica(replay, chave=None)
    assert r(q.structure("datastructure", id=DSD, version="1.0"))["data"]
    assert "authorization" not in replay.chamadas[0].headers


def test_estrutura_monta_de_1_a_5_segmentos(fabrica, r):
    roteiro = Roteiro(*[estrutura_ok] * 6)
    q = fabrica(roteiro, chave=None)
    r(q.structure("codelist"))
    r(q.structure("codelist", agency=None))
    r(q.structure("codelist", id="CL_FREQ"))
    r(q.structure("codelist", id="CL_FREQ", version="~"))
    r(q.structure("codelist", id="CL_FREQ", version="~", item="M"))
    r(q.structure("all", agency="*", id="*", version="*"))
    assert caminho_apos(roteiro, "/sdmx/structure/") == [
        "codelist/QUANTILICA",
        "codelist",
        "codelist/QUANTILICA/CL_FREQ",
        "codelist/QUANTILICA/CL_FREQ/~",
        "codelist/QUANTILICA/CL_FREQ/~/M",
        "all/*/*/*",
    ]
    assert all(p == {} for p in roteiro.params)


@pytest.mark.parametrize(
    ("tipo", "kwargs", "mensagem"),
    [
        ("codelist", {"version": "1.0"}, "version exige id"),
        ("codelist", {"id": "A", "item": "M"}, "item exige version"),
        ("codelist", {"id": "A/B"}, "id inválido"),
        ("codelist", {"id": " "}, "id inválido"),
        ("codelist", {"id": "A?x"}, "id inválido"),
        ("codelist", {"id": "A", "version": "1 0"}, "version inválido"),
        ("", {}, "type inválido"),
        ("a/b", {}, "type inválido"),
    ],
)
def test_estrutura_valida_antes_de_qualquer_pedido(fabrica, r, tipo, kwargs, mensagem):
    roteiro = Roteiro()
    with pytest.raises(ValueError, match=mensagem):
        r(fabrica(roteiro).structure(tipo, **kwargs))
    assert roteiro.chamadas == []


# --- dado ---


def serie_de(msg: dict) -> dict[str, dict[str, float]]:
    """Área (``REF_AREA``) -> ``{período: valor}`` da mensagem em séries."""
    dimensoes = msg["data"]["structures"][0]["dimensions"]
    areas = [v["id"] for v in dimensoes["series"][0]["values"]]
    tempos = [v["id"] for v in dimensoes["observation"][0]["values"]]
    return {
        areas[int(chave.split(":")[0])]: {
            tempos[int(t)]: obs[0] for t, obs in s["observations"].items()
        }
        for chave, s in msg["data"]["dataSets"][0]["series"].items()
    }


def test_dados_em_json_com_a_chave_sdmx(fabrica, r, replay, gravacoes):
    q = fabrica(replay)
    msg = r(q.sdmx_data(FLUXO, "M.SP+RJ.FATAL"))
    assert replay.usadas == ["sdmx_dados_json"]
    assert isinstance(msg, dict) and msg == gravacoes.corpo("sdmx_dados_json")
    assert msg["$schema"].startswith("https://json.sdmx.org/")
    series = serie_de(msg)
    assert set(series) == {"SP", "RJ"}
    assert series["SP"]["2026-05"] == 15.0  # valor atual (revisado)
    chamada = replay.chamadas[0]
    assert chamada.headers["accept"] == SDMX_DATA_ACCEPT
    assert chamada.headers["authorization"] == f"Bearer {CHAVE}"


def test_chave_como_sequencia_equivale_ao_texto(fabrica, r, replay):
    q = fabrica(replay, cache=False)  # cada pedido repete o endereço gravado
    a = r(q.sdmx_data(FLUXO, "M.SP+RJ.FATAL"))
    b = r(q.sdmx_data(FLUXO, ["M", ["SP", "RJ"], "FATAL"]))
    c = r(q.sdmx_data(FLUXO, ("M", ("SP", "RJ"), "FATAL")))
    assert a == b == c
    assert replay.usadas == ["sdmx_dados_json"] * 3


def test_version_monta_agencia_id_versao(fabrica, r, replay):
    q = fabrica(replay)
    r(q.sdmx_data(FLUXO, "M.SP+RJ.FATAL", version="1.0"))
    assert replay.usadas == ["sdmx_dados_json_com_versao"]
    assert replay.chamadas[0].url.path.endswith(
        f"/sdmx/data/QUANTILICA,{FLUXO},1.0/M.SP+RJ.FATAL"
    )


def test_version_com_outra_agencia(fabrica, r):
    roteiro = Roteiro(dados_ok)
    r(fabrica(roteiro).sdmx_data(FLUXO, "M.SP.FATAL", "2.1", agency="OUTRA"))
    assert caminho_apos(roteiro, "/sdmx/data/") == [f"OUTRA,{FLUXO},2.1/M.SP.FATAL"]


def test_agency_none_com_version_usa_a_agencia_padrao(fabrica, r):
    roteiro = Roteiro(dados_ok)
    r(fabrica(roteiro).sdmx_data(FLUXO, version="1.0", agency=None))
    assert caminho_apos(roteiro, "/sdmx/data/") == [f"QUANTILICA,{FLUXO},1.0"]


def test_dados_sem_chave_vem_o_fluxo_inteiro(fabrica, r, replay):
    msg = r(fabrica(replay).sdmx_data(FLUXO))
    assert replay.usadas == ["sdmx_dados_sem_chave"]
    assert "MG" in serie_de(msg) or "ES" in serie_de(msg)


@pytest.mark.parametrize(
    "chave", ["", "*", ".", "..", ".*.", "  ", [None, None, None], ["*", "*"]]
)
def test_chave_so_de_curingas_vale_ausente(fabrica, r, chave):
    roteiro = Roteiro(dados_ok)
    r(fabrica(roteiro).sdmx_data(FLUXO, chave))
    assert caminho_apos(roteiro, "/sdmx/data/") == [FLUXO]


def test_chave_com_curinga_no_meio_preserva_os_pontos(fabrica, r):
    roteiro = Roteiro(dados_ok, dados_ok)
    q = fabrica(roteiro)
    r(q.sdmx_data(FLUXO, ["M", None, "FATAL"]))
    r(q.sdmx_data(FLUXO, "M..FATAL"))
    assert caminho_apos(roteiro, "/sdmx/data/") == [f"{FLUXO}/M..FATAL"] * 2


def test_periodos_e_recortes_vao_com_os_nomes_do_sdmx_rest(fabrica, r, replay):
    q = fabrica(replay)
    ultimo = r(q.sdmx_data(FLUXO, "M.SP.FATAL", last_n=1))
    janela = r(
        q.sdmx_data(FLUXO, "M.SP.FATAL", start_period="2026-05", end_period="2026-05")
    )
    plana = r(
        q.sdmx_data(FLUXO, "M.SP.FATAL", dimension_at_observation="AllDimensions")
    )
    assert replay.usadas == [
        "sdmx_dados_ultimo",
        "sdmx_dados_janela",
        "sdmx_dados_plano",
    ]
    assert list(serie_de(ultimo)["SP"]) == ["2026-06"]
    assert list(serie_de(janela)["SP"]) == ["2026-05"]
    assert "observations" in plana["data"]["dataSets"][0]


def test_first_n_e_time_period(fabrica, r):
    roteiro = Roteiro(dados_ok, dados_ok)
    q = fabrica(roteiro)
    r(
        q.sdmx_data(
            FLUXO, "M.SP.FATAL", first_n=2, dimension_at_observation="TIME_PERIOD"
        )
    )
    r(q.sdmx_data(FLUXO, "M.SP.FATAL", start_period="2025", end_period="2026-Q2"))
    assert roteiro.params == [
        {"firstNObservations": "2", "dimensionAtObservation": "TIME_PERIOD"},
        {"startPeriod": "2025", "endPeriod": "2026-Q2"},
    ]


def test_periodo_aceita_data(fabrica, r):
    import datetime as dt

    roteiro = Roteiro(dados_ok)
    r(fabrica(roteiro).sdmx_data(FLUXO, start_period=dt.date(2026, 1, 1)))
    assert roteiro.params == [{"startPeriod": "2026-01-01"}]


def test_dados_em_csv_vem_como_texto_e_com_o_accept_do_csv(
    fabrica, r, replay, gravacoes
):
    q = fabrica(replay)
    texto = r(q.sdmx_data(FLUXO, "M.SP+RJ.FATAL", format="csv"))
    assert replay.usadas == ["sdmx_dados_csv"]
    assert isinstance(texto, str)
    assert texto == gravacoes.texto("sdmx_dados_csv")
    assert replay.chamadas[0].headers["accept"] == SDMX_DATA_CSV_ACCEPT
    linhas = list(csv.DictReader(io.StringIO(texto)))
    assert {linha["REF_AREA"] for linha in linhas} == {"SP", "RJ"}
    assert linhas[0]["STRUCTURE"] == "dataflow"
    frame = pl.read_csv(io.StringIO(texto))
    assert {"REF_AREA", "TIME_PERIOD", "OBS_VALUE"} <= set(frame.columns)
    assert frame.height == len(linhas)


def test_curinga_sem_observacao_devolve_vazio_em_json_e_em_csv(fabrica, r, replay):
    q = fabrica(replay)
    janela = {"start_period": "2020", "end_period": "2020"}
    assert r(q.sdmx_data(FLUXO, "M.RJ.", **janela)) == {}
    assert r(q.sdmx_data(FLUXO, "M.RJ.", format="csv", **janela)) == ""
    assert replay.usadas == ["sdmx_dados_vazio_json", "sdmx_dados_vazio_csv"]


def test_erros_do_dado_sao_tipados(fabrica, r, replay):
    q = fabrica(replay)
    with pytest.raises(NotFoundError):
        r(q.sdmx_data(FLUXO, "M.RJ.NAOEXISTE"))
    with pytest.raises(NotFoundError):
        r(q.sdmx_data("DF_NADA__NADA__NADA"))
    with pytest.raises(InvalidParameterError):
        r(q.sdmx_data(FLUXO, "M.SP.FATAL", start_period="ontem"))
    with pytest.raises(PayloadTooLargeError) as exc:
        r(q.sdmx_data(FLUXO, "M.SP."))
    assert exc.value.status == 413 and exc.value.problem_type == "payload-too-large"


def test_erro_do_csv_tambem_e_tipado(fabrica, r):
    q = fabrica(Roteiro(problema("not-found", 404)))
    with pytest.raises(NotFoundError):
        r(q.sdmx_data(FLUXO, "M.XX.FATAL", format="csv"))


def test_chave_e_escapada_no_caminho_sem_perder_os_separadores(fabrica, r):
    roteiro = Roteiro(dados_ok)
    r(fabrica(roteiro).sdmx_data(FLUXO, "M.3550308+3509502.FATAL"))
    assert (
        roteiro.chamadas[0]
        .url.raw_path.decode()
        .endswith(f"/{FLUXO}/M.3550308+3509502.FATAL")
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"format": "xml"},
        {"format": "parquet"},
        {"first_n": 1, "last_n": 1},
        {"first_n": 0},
        {"last_n": -1},
        {"first_n": 1.5},
        {"first_n": True},
        {"dimension_at_observation": "Time"},
        {"version": "1.0", "dataflow": "QUANTILICA,DF_X,1.0"},
        {"version": ""},
        {"version": "1,0"},
        {"key": "M.SP/RJ"},
        {"key": "M.SP RJ"},
        {"key": "M.SP?x"},
        {"dataflow": ""},
        {"dataflow": "DF/X"},
        {"dataflow": "DF X"},
    ],
)
def test_dados_validam_os_argumentos_antes_de_qualquer_pedido(fabrica, r, kwargs):
    roteiro = Roteiro()
    q = fabrica(roteiro)
    args = {"dataflow": FLUXO} | kwargs
    with pytest.raises(ValueError):
        r(q.sdmx_data(args.pop("dataflow"), **args))
    assert roteiro.chamadas == []


def test_dataflow_com_agencia_id_versao_ja_pronto_passa_inteiro(fabrica, r):
    roteiro = Roteiro(dados_ok)
    r(fabrica(roteiro).sdmx_data(f"QUANTILICA,{FLUXO},1.0", "M.SP.FATAL"))
    assert caminho_apos(roteiro, "/sdmx/data/") == [
        f"QUANTILICA,{FLUXO},1.0/M.SP.FATAL"
    ]


def test_204_do_dado_em_json_e_dict_vazio(fabrica, r):
    q = fabrica(Roteiro(resposta(204, None)))
    assert r(q.sdmx_data(FLUXO, "M.RJ.")) == {}


def test_erro_base_quando_o_servidor_responde_algo_fora_do_contrato(fabrica, r):
    q = fabrica(Roteiro(resposta(500, "falhou", tipo="text/plain")))
    with pytest.raises(QuantilicaError):
        r(q.sdmx_data(FLUXO))
