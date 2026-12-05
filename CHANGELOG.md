# Changelog

Todas as mudanças relevantes deste repositório. Formato:
[Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/). Os dois SDKs têm versões
independentes; cada entrada diz a qual pertence. Tags: `python-vX.Y.Z` e `r-vX.Y.Z`.

## [Não lançado]

### Adicionado

- CI (testes do Python e do R), verificação diária da API pública com o SDK Python e
  workflows de release: tag `python-v*` publica no PyPI; tag `r-v*` cria a release do
  GitHub.

### Alterado

- **Incompatível (Python):** a dependência HTTP passa de `httpx` para `httpx2`
  (`httpx2>=2.12.0`). O parâmetro `http_client` agora espera um cliente `httpx2`
  (`httpx2.Client` ou `httpx2.AsyncClient`); um `httpx.Client` construído fora do SDK
  deve ser trocado pelo equivalente de `httpx2`.

## Python 0.5.0

### Alterado

- **Incompatível:** o módulo passa de `quantilica` para `quantilica.api`, e a
  distribuição se chama `quantilica-sdk`. Troque `from quantilica import Quantilica`
  por `from quantilica.api import Quantilica`.
- Namespace PEP 420: não existe mais `quantilica/__init__.py`, então o SDK convive com
  `quantilica-core` e `quantilica-cli` no mesmo ambiente em vez de encobri-los.

### Adicionado

- `py.typed` (o pacote passa a publicar os tipos), ruff e pyright no desenvolvimento.

### Corrigido

- `Retry-After` que não é número nem data HTTP deixa de levantar `ValueError`: sem dica válida do servidor, o cliente espera pelo recuo exponencial e tenta de novo.
- `observations()` de um conjunto publicado (`cs:`, `panel:`): `to_polars()`, `to_pandas()` e `to_csv()` deixam de levantar `KeyError('date')` e devolvem as colunas do formato longo (`geo_id`, `period`, `value` e as dimensões), com `period` em texto e `value` numérico. Em `format="csv"` e `format="parquet"` as linhas mantêm as colunas que a API mandou.

## R 0.4.0

- Sem mudança de código: o pacote passa a viver neste repositório. Instalação:
  `pak::pak("Quantilica/quantilica-sdk/r")`.

## Python 0.4.0 e R 0.4.0

- Versões iniciais deste repositório; o histórico anterior dos SDKs não foi migrado.
  Resumo: `sdmx_data()` / `quantilica_sdmx_data()` (dados SDMX REST), exceções
  `PayloadTooLargeError` e `ServiceUnavailableError`; antes, `vintage`, `revisions()`,
  SDMX-JSON e `structure()` (0.2.0 e 0.3.0).
