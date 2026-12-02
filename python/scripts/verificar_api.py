"""Verificação agendada: poucas leituras na API pública com o SDK.

Lê a credencial de ``QUANTILICA_API_KEY``. Sem ela, avisa e sai com sucesso
(execução de fork, ou segredo ainda não configurado). Com ela, falha (código 1)
se alguma leitura não responder o esperado; o workflow abre uma issue.

Uso: ``uv run python scripts/verificar_api.py [--base-url URL]``
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable

from quantilica.api import Quantilica
from quantilica.api.client import DEFAULT_BASE_URL

SERIE = "bcb:433"  # IPCA mensal


def _metadados(q: Quantilica) -> str:
    meta = q.series(SERIE).metadata()
    if not meta.get("label"):
        raise AssertionError("metadados sem `label`")
    return str(meta["label"])


def _observacoes(q: Quantilica) -> str:
    obs = q.series(SERIE).observations(start="2024-01-01", format="json")
    if isinstance(obs, dict):
        raise AssertionError("formato json devolveu um dict")
    linhas = obs.rows
    if not linhas:
        raise AssertionError("nenhuma observação desde 2024-01-01")
    return f"{len(linhas)} observações"


def _busca(q: Quantilica) -> str:
    achados = q.search(query="ipca", source="bcb")
    if not achados:
        raise AssertionError("busca por 'ipca' sem resultado")
    return "busca ok"


def _divulgacoes(q: Quantilica) -> str:
    q.releases(source="bcb", since="2025-01-01T00:00:00Z")
    return "divulgações ok"


VERIFICACOES: list[tuple[str, Callable[[Quantilica], str]]] = [
    ("metadados", _metadados),
    ("observações", _observacoes),
    ("busca", _busca),
    ("divulgações", _divulgacoes),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    args = parser.parse_args(argv)

    chave = os.environ.get("QUANTILICA_API_KEY", "").strip()
    if not chave:
        print("QUANTILICA_API_KEY ausente: verificação pulada.")
        return 0

    falhas = 0
    with Quantilica(api_key=chave, base_url=args.base_url, max_retries=2) as q:
        for nome, funcao in VERIFICACOES:
            try:
                print(f"ok    {nome}: {funcao(q)}")
            except Exception as err:
                falhas += 1
                print(f"FALHA {nome}: {type(err).__name__}: {err}", file=sys.stderr)
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
