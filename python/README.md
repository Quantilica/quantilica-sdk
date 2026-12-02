# quantilica-sdk (Python)

SDK oficial da API v2 da Quantilica: séries, lote, busca, divulgações e painéis.
A distribuição se chama `quantilica-sdk` e o módulo, `quantilica.api` (namespace `quantilica`,
que convive com `quantilica-core` e `quantilica-cli` no mesmo ambiente).

## Quickstart (5 minutos)

```bash
uv add quantilica-sdk        # ou: uv add "quantilica-sdk[polars]" / "quantilica-sdk[pandas]"
export QUANTILICA_API_KEY=qd_live_...
```

```python
import os
from quantilica.api import Quantilica

q = Quantilica(api_key=os.environ["QUANTILICA_API_KEY"])

# 1. Metadados e observações (IPCA mensal, BCB-SGS 433)
serie = q.series("bcb:433")
print(serie.metadata()["label"])
obs = serie.observations(start="2024-01-01", ops="yoy_pct", format="json")
print(obs.to_dict()["meta"]["unit"])
df = obs.to_polars()  # ou obs.to_pandas()

# 2. Formatos binários: csv e parquet (uma requisição, até 10 000 linhas)
df = serie.observations(format="parquet").to_polars()

# 3. Lote (plano pro+, escopo export:bulk)
lote = q.batch(["bcb:433", "bcb:189"], start="2024-01-01")
print(lote.found, lote.missing)
long_df = lote.to_polars()  # qsid, date, value

# 4. Busca, divulgações e painéis
q.search(query="ipca", source="bcb")
q.releases(source="bcb", since="2025-01-01T00:00:00Z")
q.dashboards(slug="meu-painel")  # metadados
q.dashboards(slug="meu-painel", data=True)  # spec resolvida
```

### Valores como eram conhecidos (`vintage`) e revisões

`as_of` é só um corte por data de referência: devolve as observações até o dia,
com os valores atuais. `vintage` devolve os valores como o portal os conhecia
naquele instante (`AAAA-MM-DD` = fim do dia em America/Sao_Paulo, um `date` ou um
`datetime` com fuso; `datetime` sem fuso levanta `ValueError` antes da
requisição). Vale para séries do BCB e do RTN, `panel:bcb` e conjuntos publicados.

```python
from datetime import datetime, timezone

obs = serie.observations(vintage="2025-04-01")  # o IPCA como estava em 01/04/2025
obs2 = serie.observations(vintage=datetime(2025, 4, 1, 12, tzinfo=timezone.utc))
print(obs.vintage, obs.vintage_coverage_start)  # de meta["vintage"] e meta[...]

# Eventos de revisão (insert/update/delete), do mais recente ao mais antigo;
# segue o cursor até o fim (all_pages=False para só a primeira página)
revs = serie.revisions(since="2025-01-01", limit=500)  # ou q.revisions("bcb:433", ...)
print(revs.coverage_start, len(revs.rows))
df = revs.to_polars()  # entity, period, date, date_end, dimensions, measure, type,
#                        previous_value, value, recorded_at, origin
#                        (+ count, unit_price, quantity quando as linhas os trazem)
```

### SDMX (conjuntos publicados)

`format="sdmx-json"` devolve a mensagem de dados SDMX-JSON 2.1.0 como `dict` (não um
`ObservationsResult`), numa única requisição e sem paginação; vale para `cs:` e
`panel:` de conjuntos publicados (as demais séries respondem 400,
`InvalidParameterError`). `structure()` consulta o registro SDMX: rota aberta, funciona
sem `api_key` e nunca envia a credencial; devolve a mensagem de estrutura SDMX-JSON
como `dict`.

```python
q = Quantilica(api_key="qd_live_...")

msg = q.series("cs:infosiga/sinistros/sinistros").observations(
    format="sdmx-json", start="2025-01-01"
)
msg["data"]["dataSets"][0]["observations"]

# O JSON de sempre traz a correspondência com os conceitos SDMX e as URLs da estrutura
meta = q.series("cs:infosiga/sinistros/sinistros").observations().meta
meta["sdmx"]["structure"]["datastructure"]["url"]

# Estrutura (SDMX REST 2.x): type = datastructure | dataflow | codelist |
# conceptscheme | all
q.structure("datastructure")  # lista a agência QUANTILICA
q.structure(
    "datastructure",
    id="DSD_INFOSIGA__SINISTROS",
    version="1.0",
    references="descendants",
)
q.structure("codelist", id="CL_FREQ", version="1.0", item="M", detail="full")
```

Dados pelo SDMX REST (`GET /sdmx/data/...`) com `sdmx_data()`: mesma credencial, escopo
e cota das observações, só conjuntos publicados e de redistribuição livre.

```python
fluxo = "DF_INFOSIGA__SINISTROS__SINISTROS"  # DF_<FONTE>__<SLUG>__<MEDIDA>
# chave: "." entre as dimensões (frequência, área de referência e as declaradas, nesta
# ordem), "+" entre valores, vazio ou "*" como curinga
msg = q.sdmx_data(fluxo, "M.SP+RJ.FATAL", start_period="2025-01", last_n=12)
msg["data"]["dataSets"][0]["series"]

# a chave também vem como sequência (um item por dimensão; None é curinga)
q.sdmx_data(fluxo, ["M", ["SP", "RJ"], "FATAL"])

# SDMX-CSV 2.0 como texto e visão plana
csv_text = q.sdmx_data(fluxo, "M.SP.FATAL", format="csv")
q.sdmx_data(fluxo, "M.SP.FATAL", dimension_at_observation="AllDimensions")
```

`sdmx_data(dataflow, key=None, version=None, *, agency="QUANTILICA", start_period=None,
end_period=None, first_n=None, last_n=None, dimension_at_observation=None,
format="json")`: `start_period`/`end_period` aceitam `AAAA`, `AAAA-MM`, `AAAA-MM-DD`,
`AAAA-Qn` e `AAAA-Sn`; `first_n`/`last_n` recortam as observações de cada série
(excludentes). `format="json"` devolve o `dict` da mensagem SDMX-JSON 2.1.0 e
`format="csv"`, o SDMX-CSV como `str`. Argumento inválido levanta `ValueError` antes de
qualquer requisição; chave com curinga sem nenhuma observação (204) devolve `{}` (ou
`""`); chave concreta sem observações, dataflow inexistente e conjunto não público,
`NotFoundError`; mais de 24 leituras (combinações de área e dimensões), de 200 mil
observações ou dos tetos do conjunto, `PayloadTooLargeError` (413); leitura que passa do
tempo, `ServiceUnavailableError` (503, com `retry_after`). Nos conjuntos que declaram
níveis superiores ao município (`agregar_em`), a área de referência também aceita os ids
desses níveis (microrregião e região imediata pelo código; mesorregião e região
intermediária com o prefixo, `MESO_3501`, `RGINT_3501`). Existe também em
`AsyncQuantilica` (`await q.sdmx_data(...)`).

`structure(type, agency="QUANTILICA", id=None, version=None, *, references=None,
detail=None, item=None)`: cada segmento exige o anterior (`ValueError` antes de
qualquer requisição); `references` aceita lista. Uma consulta com curinga que não casa
nada (204) devolve `{}`; artefato inexistente levanta `NotFoundError`. Existe também em
`AsyncQuantilica` (`await q.structure(...)`).

### Assíncrono

```python
from quantilica.api import AsyncQuantilica

async with AsyncQuantilica(api_key="qd_live_...") as q:
    obs = await q.series("bcb:433").observations(start="2024-01-01")
```

### Erros

Respostas de erro (Problem Details, RFC 9457) viram exceções tipadas, todas
herdando de `QuantilicaError` (`status`, `problem_type`, `title`, `detail`,
`extra`). Os do histórico: `VintageCoverageError` (`vintage-sem-cobertura`;
`coverage_start` = início do histórico, `None` se a fonte ainda não tem),
`VintageNotSupportedError` (`vintage-nao-suportado`), `VintageTooRecentError`
(`vintage-recente`; `latest_allowed` = último instante aceito, mais novo que
"agora menos a margem" é recusado, `vintage=<hoje>` inclusive: o estado atual é a
consulta sem o parâmetro) e `PlanUpgradeRequiredError` (`plan`, `entitlement`); `vintage` malformado é `InvalidParameterError` e o
recurso desligado no portal, `NotFoundError`:

```python
from quantilica.api import InsufficientScopeError

try:
    q.series("rtn:1").observations()
except InsufficientScopeError as err:
    print(err.required_scope)
```

### Retry e cache

- **429** — o SDK espera o `Retry-After` e reexecuta (até `max_retries=3`);
  sem o cabeçalho usa backoff exponencial `backoff_factor * 2**tentativa`
  (limitado por `max_backoff`). `quota-exceeded` nunca é reexecutado.
- **ETag** — respostas `GET` ficam em cache em memória (LRU, `cache_size=256`)
  e são revalidadas com `If-None-Match`; um `304` devolve o corpo em cache.
  `q.clear_cache()` limpa; `cache=False` desliga.

Parâmetros: `Quantilica(api_key, base_url, max_retries, backoff_factor,
max_backoff, cache, cache_size, timeout, http_client)`.

## Desenvolvimento

```bash
uv sync
uv run ruff check && uv run ruff format --check
uv run pyright
uv run pytest
```

## Novidades

- **0.5.0** — o módulo passa de `quantilica` para `quantilica.api` e o pacote é publicado
  no PyPI como `quantilica-sdk`: troque `from quantilica import Quantilica` por
  `from quantilica.api import Quantilica`. O pacote deixa de encobrir `quantilica.core` e
  `quantilica.cli`. Sem outra mudança de comportamento.
- **0.4.0** — `sdmx_data()` (dados SDMX REST de `/sdmx/data`, em SDMX-JSON como `dict` ou
  SDMX-CSV como `str`), síncrono e assíncrono, e as exceções `PayloadTooLargeError` (413) e
  `ServiceUnavailableError` (503). O cache em memória passa a distinguir o `Accept` do mesmo
  endereço. Sem mudança de comportamento para quem não usa nada disso.
- **0.3.0** — `observations(format="sdmx-json")` (a mensagem de dados SDMX-JSON como
  `dict`) e `structure()` (registro SDMX, rota aberta), síncronos e assíncronos.
  `RevisionsResult.to_polars()` ganha `count`, `unit_price` e `quantity` quando
  alguma linha os traz (vendas e resgates do Tesouro Direto); sem eles, as onze
  colunas são as mesmas. A versão passa a viver só em `_version.py`
  (`quantilica.__version__`, User-Agent e `pyproject.toml` a leem de lá).
- **0.2.0** — `vintage` em `observations()`, `revisions()` (síncrono e assíncrono),
  `RevisionsResult`, e as exceções `VintageCoverageError`,
  `VintageNotSupportedError`, `VintageTooRecentError` e `PlanUpgradeRequiredError`. Sem mudança de
  comportamento para quem não usa `vintage`.
