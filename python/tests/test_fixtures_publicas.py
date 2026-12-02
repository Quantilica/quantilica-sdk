"""Fixtures de repositório público: sem credencial, e-mail nem ambiente local."""

import re

from apoio import CHAVE, FIXTURES, Gravacoes

PROIBIDOS = {
    "credencial": re.compile(r"qd_(?:live|test)_|Bearer\s+\S", re.I),
    "e-mail": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    "caminho local": re.compile(r"/(?:home|Users|tmp)/|[A-Z]:\\\\"),
    "host de teste": re.compile(r"testserver|localhost|127\.0\.0\.1|postgres", re.I),
}


def test_nenhuma_fixture_traz_dado_sensivel():
    arquivos = [p for p in FIXTURES.iterdir() if p.suffix != ".parquet"]
    assert len(arquivos) > 50
    for arquivo in arquivos:
        texto = arquivo.read_text(encoding="utf-8")
        for rotulo, padrao in PROIBIDOS.items():
            assert not padrao.search(texto), f"{rotulo} em {arquivo.name}"


def test_a_credencial_dos_testes_e_ficticia():
    assert set(CHAVE.removeprefix("qd_test_")) == {"0"}


def test_cada_gravacao_tem_o_corpo_declarado_e_nenhum_arquivo_sobra():
    g = Gravacoes()
    declarados = {
        i["response"]["body"] for i in g.indice.values() if i["response"]["body"]
    }
    existentes = {p.name for p in FIXTURES.iterdir()} - {"respostas.json"}
    assert declarados == existentes


def test_pedidos_gravados_so_usam_o_prefixo_da_api_v2():
    g = Gravacoes()
    for nome, item in g.indice.items():
        assert item["request"]["path"].startswith("/"), nome
        assert not item["request"]["path"].startswith("/api/"), nome
