# quantilica (R)

Cliente oficial da API v2 da Quantilica para R (tidyverse: retorna `tibble`).

## Quickstart (5 minutos)

```r
# install.packages("pak"); pak::pak("Quantilica/quantilica-sdk/r")  # ou, no clone: devtools::install("r")
Sys.setenv(QUANTILICA_API_KEY = "qd_live_...")

library(quantilica)
library(dplyr)
library(ggplot2)

client <- quantilica_client()   # lê QUANTILICA_API_KEY; base_url padrão = produção

# Metadados
quantilica_series(client, "bcb:433")$label

# Observações -> tibble(date, value)
ipca <- quantilica_observations(client, "bcb:433",
                                start = "2020-01-01", ops = "yoy_pct")
ipca |>
  ggplot(aes(date, value)) +
  geom_line()

# Corte por data de referência (observações até a data, com os valores atuais)
quantilica_observations(client, "bcb:433", as_of = "2024-06-30")

# Valores como o portal os conhecia: "AAAA-MM-DD" (fim do dia em America/Sao_Paulo),
# Date ou POSIXct (diferente do as_of, que só corta e mantém os valores atuais)
quantilica_observations(client, "bcb:433", vintage = "2025-04-01")
quantilica_observations(client, "bcb:433",
                        vintage = as.POSIXct("2025-04-01 10:00", tz = "America/Sao_Paulo"))

# Eventos de revisão (insert/update/delete), do mais recente ao mais antigo:
# date, type, previous_value, value, recorded_at, origin (+ entity/period/... em painéis)
revs <- quantilica_revisions(client, "bcb:433", since = "2025-01-01")
attr(revs, "meta")$coverage_start   # início do histórico completo

# Lote em formato longo (plano pro+, escopo export:bulk)
quantilica_batch(client, c("bcb:433", "bcb:189"), start = "2024-01-01") |>
  group_by(qsid) |>
  summarise(ultimo = last(value))

# Busca e divulgações
quantilica_search(client, "ipca", source = "bcb")
quantilica_releases(client, source = "bcb", since = "2025-01-01T00:00:00Z")
```

## SDMX (conjuntos publicados)

Os conjuntos publicados (`cs:` e `panel:`) também saem em SDMX-JSON 2.1.0, e o
registro SDMX descreve a estrutura deles. Nos dois casos o retorno é a mensagem
como **lista aninhada**, sem simplificar (`jsonlite` com `simplifyVector = FALSE`).

```r
# Mensagem de dados SDMX-JSON (uma requisição, sem paginação; as demais séries
# respondem 400 -> condição quantilica_invalid_parameter)
msg <- quantilica_observations(client, "cs:infosiga/sinistros/sinistros",
                               start = "2025-01-01", format = "sdmx-json")
msg$data$dataSets[[1]]$observations

# O tibble de sempre traz a correspondência com os conceitos SDMX e as URLs da
# estrutura da série
obs <- quantilica_observations(client, "cs:infosiga/sinistros/sinistros")
attr(obs, "meta")$sdmx$structure$datastructure$url

# Estrutura (SDMX REST 2.x): rota aberta, não precisa de api_key e nunca envia a
# credencial. type = datastructure | dataflow | codelist | conceptscheme | all
quantilica_structure(client, "datastructure")                    # lista a agência QUANTILICA
quantilica_structure(client, "datastructure", id = "DSD_INFOSIGA__SINISTROS",
                     version = "1.0", references = "descendants")
quantilica_structure(client, "codelist", id = "CL_FREQ", version = "1.0",
                     item = "M", detail = "full")
```

```r
# Dados (SDMX REST, GET /sdmx/data/...): mesma credencial, escopo e cota das observações.
# O dataflow é o `DF_<FONTE>__<SLUG>__<MEDIDA>` do registro; a chave tem "." entre as
# dimensões (frequência, área de referência e as declaradas, nesta ordem), "+" entre
# valores e vazio ou "*" como curinga
msg <- quantilica_sdmx_data(client, "DF_INFOSIGA__SINISTROS__SINISTROS",
                            "M.SP+RJ.FATAL", start_period = "2025-01", last_n = 12)
msg$data$dataSets[[1]]$series   # séries por entidade, com as observações pelo período

# a chave também vem como lista (um item por dimensão; NULL é curinga)
quantilica_sdmx_data(client, "DF_INFOSIGA__SINISTROS__SINISTROS",
                     list("M", c("SP", "RJ"), "FATAL"))

# SDMX-CSV como tibble (OBS_VALUE numérico, NaN na observação ausente) e visão plana
quantilica_sdmx_data(client, "DF_INFOSIGA__SINISTROS__SINISTROS", "M.SP.FATAL",
                     format = "csv")
quantilica_sdmx_data(client, "DF_INFOSIGA__SINISTROS__SINISTROS", "M.SP.FATAL",
                     dimension_at_observation = "AllDimensions")
```

`quantilica_sdmx_data(client, dataflow, key = NULL, version = NULL, agency = "QUANTILICA",
start_period = NULL, end_period = NULL, first_n = NULL, last_n = NULL,
dimension_at_observation = NULL, format = c("json", "csv"))`: `start_period` e
`end_period` aceitam `AAAA`, `AAAA-MM`, `AAAA-MM-DD`, `AAAA-Qn` e `AAAA-Sn` (ou `Date`);
`first_n` e `last_n` recortam as observações de cada série. O retorno em JSON é a
mensagem SDMX-JSON 2.1.0 como lista aninhada. Chave com curinga sem nenhuma
observação (204) devolve `list()` (ou um tibble sem linhas); chave concreta sem
observações, dataflow inexistente e conjunto não público são a condição
`quantilica_not_found`; mais de 24 leituras (combinações de área e dimensões), de 200 mil
observações ou dos tetos do conjunto, `quantilica_payload_too_large` (413); leitura que
passa do tempo, `quantilica_service_unavailable` (503). Nos conjuntos que declaram
níveis superiores ao município (`agregar_em`), a área de referência também aceita os
ids desses níveis (microrregião e região imediata pelo código; mesorregião e região
intermediária com o prefixo, `MESO_3501`, `RGINT_3501`).

`quantilica_structure(client, type, agency = "QUANTILICA", id = NULL, version = NULL,
references = NULL, detail = NULL, item = NULL)`: cada segmento exige o anterior;
`references` aceita um vetor (vira lista separada por vírgula). Uma consulta com
curinga que não casa nada (204) devolve `list()`; artefato inexistente é a condição
`quantilica_not_found`.

## Erros, retry e cache

- Erros Problem Details viram condições com classe `quantilica_<tipo>`
  (ex. `quantilica_insufficient_scope`, `quantilica_not_found`), todas
  também `quantilica_error`; o corpo fica em `cnd$problem`. No histórico:
  `quantilica_vintage_sem_cobertura` (`cnd$coverage_start`),
  `quantilica_vintage_nao_suportado` e `quantilica_plan_upgrade_required`.
- `429` é reexecutado por `httr2::req_retry()`, respeitando `Retry-After`
  (`max_tries`, `backoff_base` em `quantilica_client()`); `quota-exceeded` não.
- Cache HTTP por ETag via `httr2::req_cache()` em `cache_dir`
  (`cache_dir = NULL` desliga).

## Testes

A suíte (`tests/testthat`) não usa rede externa (`httr2::with_mocked_responses()` e,
para a repetição em 429 e o cache por ETag, um servidor local do `webfakes`) e deve
rodar contra o pacote **instalado**, para exercitar o `NAMESPACE`:

```sh
R CMD INSTALL --library=/caminho/da/lib r
R_LIBS=/caminho/da/lib Rscript r/tests/run-installed.R
```

Precisa de `httr2`, `jsonlite`, `tibble`, `purrr`, `testthat` e `webfakes` (o script sai com
erro, sem fingir que passou, se faltar algum).

## Novidades

- **0.4.0** — `quantilica_sdmx_data()`: dados dos conjuntos publicados pelo SDMX REST
  (`GET /sdmx/data/...`), em SDMX-JSON (lista aninhada) ou SDMX-CSV (tibble), com chave,
  `start_period`/`end_period`, `first_n`/`last_n` e `dimension_at_observation`. Sem mudança
  de comportamento para quem não usa nada disso.
- **0.3.0** — `quantilica_observations(format = "sdmx-json")` (mensagem de dados
  SDMX-JSON como lista aninhada) e `quantilica_structure()` (registro SDMX, rota
  aberta). `quantilica_revisions()` ganha as colunas `count`, `unit_price` e
  `quantity` quando a resposta as traz (vendas e resgates do Tesouro Direto); as
  onze colunas fixas não mudam. O User-Agent passa a ler a versão do `DESCRIPTION`.
  Sem `api_key`, o cabeçalho `Authorization` deixa de ser enviado (antes ia vazio).
  Sem mudança de comportamento para quem não usa nada disso.
- **0.2.0** — `vintage` em `quantilica_observations()` e nova
  `quantilica_revisions()` (tibble com colunas fixas e atributo `meta`). Sem
  mudança de comportamento para quem não usa `vintage`.
