# Cliente da API v2 da Quantilica.
#
# Retry em 429 via httr2::req_retry(): o cabeçalho Retry-After é respeitado
# (`after`) e, na ausência dele, vale o backoff exponencial configurável.
# Cota mensal esgotada (quota-exceeded) nunca é reexecutada. O cache por ETag
# usa httr2::req_cache() (If-None-Match -> 304). A versão (User-Agent) vem do
# DESCRIPTION do pacote instalado, sem número repetido no código.

#' Cria um cliente Quantilica.
#'
#' @param api_key Chave `qd_live_...` (padrão: variável `QUANTILICA_API_KEY`).
#' @param base_url Base da API v2.
#' @param max_tries Tentativas totais por requisição (inclui a primeira).
#' @param backoff_base Base (segundos) do backoff exponencial sem Retry-After.
#' @param cache_dir Diretório do cache HTTP (NULL desliga o cache).
#' @return Objeto de classe `quantilica_client`.
#' @export
quantilica_client <- function(api_key = Sys.getenv("QUANTILICA_API_KEY"),
                              base_url = "https://quantilica.com/api/v2",
                              max_tries = 4,
                              backoff_base = 0.5,
                              cache_dir = file.path(tempdir(), "quantilica-cache")) {
  structure(
    list(
      api_key = api_key,
      base_url = sub("/+$", "", base_url),
      max_tries = max_tries,
      backoff_base = backoff_base,
      cache_dir = cache_dir
    ),
    class = "quantilica_client"
  )
}

.q_is_transient <- function(resp) {
  if (httr2::resp_status(resp) != 429) {
    return(FALSE)
  }
  body <- tryCatch(httr2::resp_body_json(resp), error = function(e) list())
  !grepl("quota-exceeded$", body$type %||% "")
}

.q_after <- function(resp) {
  value <- httr2::resp_header(resp, "Retry-After")
  if (is.null(value)) {
    return(NA_real_)
  }
  suppressWarnings(as.numeric(value))
}

`%||%` <- function(x, y) if (is.null(x)) y else x

# Versão do pacote (DESCRIPTION); "dev" quando o código foi lido por source().
.q_version <- function() {
  tryCatch(as.character(utils::packageVersion("quantilica")),
           error = function(e) "dev")
}

.q_user_agent <- function() paste0("quantilica-r/", .q_version())

.q_accept_json <- "application/json"
.q_accept_sdmx_data <- "application/vnd.sdmx.data+json; version=2.1.0"
.q_accept_sdmx_structure <- "application/vnd.sdmx.structure+json; version=2.1.0"
.q_accept_sdmx_csv <- "application/vnd.sdmx.data+csv; version=2.0.0"

# `auth = FALSE` (rotas abertas, como /sdmx/structure) nunca envia credencial; sem
# `api_key` o cabeçalho Authorization também não vai.
# `cache_sub`: subpasta do cache HTTP para respostas de formato diferente no MESMO endereço
# (o /sdmx/data em JSON e em CSV), que o cache por URL não distingue.
.q_request <- function(client, path, query = list(), body = NULL,
                       accept = .q_accept_json, auth = TRUE, cache_sub = NULL) {
  req <- httr2::request(paste0(client$base_url, path))
  req <- httr2::req_headers(req, Accept = accept)
  if (auth && nzchar(client$api_key %||% "")) {
    req <- httr2::req_headers(req, Authorization = paste("Bearer", client$api_key))
  }
  req <- httr2::req_user_agent(req, .q_user_agent())
  query <- Filter(Negate(is.null), query)
  if (length(query) > 0) {
    req <- httr2::req_url_query(req, !!!query)
  }
  if (!is.null(body)) {
    req <- httr2::req_body_json(req, body)
  } else if (!is.null(client$cache_dir)) {
    req <- httr2::req_cache(
      req,
      path = if (is.null(cache_sub)) client$cache_dir else file.path(client$cache_dir, cache_sub)
    )
  }
  req <- httr2::req_retry(
    req,
    max_tries = client$max_tries,
    is_transient = .q_is_transient,
    after = .q_after,
    backoff = function(i) client$backoff_base * 2^(i - 1)
  )
  httr2::req_error(req, is_error = function(resp) FALSE)
}

.q_problem <- function(resp) {
  body <- tryCatch(httr2::resp_body_json(resp), error = function(e) list())
  type <- sub("^.*/problems/", "", body$type %||% "")
  structure(
    class = c(paste0("quantilica_", gsub("-", "_", type)), "quantilica_error",
              "error", "condition"),
    list(
      message = sprintf("%s %s: %s", httr2::resp_status(resp),
                        body$title %||% type, body$detail %||% ""),
      call = NULL,
      status = httr2::resp_status(resp),
      problem = body,
      # vintage-sem-cobertura: início (ISO UTC) do histórico; NULL = sem cobertura
      coverage_start = body$coverage_start,
      # vintage-recente: último instante (ISO UTC) aceito; mais novo é recusado
      latest_allowed = body$latest_allowed
    )
  )
}

.q_perform <- function(client, path, query = list(), body = NULL,
                       accept = .q_accept_json, auth = TRUE, cache_sub = NULL) {
  resp <- httr2::req_perform(
    .q_request(client, path, query, body, accept, auth, cache_sub)
  )
  if (httr2::resp_status(resp) >= 400) {
    stop(.q_problem(resp))
  }
  resp
}

.q_json <- function(resp) httr2::resp_body_json(resp, simplifyVector = FALSE)

.q_dates <- function(x) if (is.null(x)) NULL else format(as.Date(x), "%Y-%m-%d")

# `vintage`/`since`: texto (repassado), Date (AAAA-MM-DD) ou POSIXct. O POSIXct é
# um instante absoluto em R (o fuso só muda a exibição), então vira ISO 8601 UTC,
# em segundos; para a hora de parede de Brasília, construa-o com
# tz = "America/Sao_Paulo". Texto com hora precisa trazer o fuso (a API recusa).
.q_instant <- function(x, name) {
  if (is.null(x)) {
    return(NULL)
  }
  if (length(x) != 1L || is.na(x)) {
    stop(sprintf("`%s` deve ter um único valor não ausente.", name), call. = FALSE)
  }
  if (inherits(x, "POSIXct")) {
    return(format(x, "%Y-%m-%dT%H:%M:%SZ", tz = "UTC"))
  }
  if (inherits(x, "Date")) {
    return(format(x, "%Y-%m-%d"))
  }
  if (is.character(x)) {
    x <- trimws(x)
    return(if (nzchar(x)) x else NULL)
  }
  stop(sprintf("`%s` deve ser texto, Date ou POSIXct.", name), call. = FALSE)
}

.q_obs_tibble <- function(rows) {
  tibble::tibble(
    date = as.Date(vapply(rows, function(r) r$date, character(1))),
    value = vapply(rows, function(r) as.numeric(r$value %||% NA_real_), numeric(1))
  )
}

#' Metadados de uma série (`GET /series/{qsid}`).
#' @param client Cliente de [quantilica_client()].
#' @param qsid QSID, ex. `"bcb:433"`.
#' @return Lista com `qsid`, `label`, `unit`, `periodicity`, `license`, ...
#' @export
quantilica_series <- function(client, qsid) {
  .q_json(.q_perform(client, paste0("/series/", qsid)))
}

#' Observações de uma série como tibble `date`, `value`.
#' @param client Cliente de [quantilica_client()].
#' @param qsid QSID.
#' @param start,end Janela (`Date` ou texto ISO).
#' @param ops DSL de transformações, ex. `"yoy_pct"` ou `c("scale(k=10)", "yoy_pct")`.
#' @param as_of Corte por data de referência: só as observações até essa data,
#'   com os valores atuais.
#' @param vintage Os valores como o portal os conhecia naquele instante:
#'   `"AAAA-MM-DD"` (fim do dia em America/Sao_Paulo), texto ISO 8601 com fuso
#'   (`"2025-04-01T10:00:00-03:00"`), `Date` ou `POSIXct` (um instante, enviado em
#'   UTC e em segundos; use `tz = "America/Sao_Paulo"` ao construí-lo). Vale para séries `ts:` do BCB
#'   e do RTN, `panel:bcb` e cortes e painéis de conjuntos publicados. Sem
#'   cobertura, a condição é `quantilica_vintage_sem_cobertura`
#'   (`cnd$coverage_start`); fonte sem histórico, `quantilica_vintage_nao_suportado`;
#'   instante mais novo que "agora menos a margem" (inclui hoje),
#'   `quantilica_vintage_recente` (`cnd$latest_allowed`): o estado atual é a
#'   consulta sem `vintage`.
#' @param format `"json"` (padrão: tibble) ou `"sdmx-json"`: a mensagem de dados
#'   SDMX-JSON 2.1.0 como lista aninhada, sem simplificar (`cs:` e `panel:` de
#'   conjuntos publicados; as demais séries respondem 400). Numa só requisição, sem
#'   paginação, com `Accept: application/vnd.sdmx.data+json; version=2.1.0`.
#' @return Com `format = "json"`, tibble com atributo `meta` (metadados da
#'   resposta; com `vintage`, inclui `vintage` e `vintage_coverage_start`; nos
#'   conjuntos publicados, `meta$sdmx`, a correspondência com os conceitos SDMX).
#'   Com `format = "sdmx-json"`, a lista da mensagem (`meta`, `data`, `errors`).
#' @export
quantilica_observations <- function(client, qsid, start = NULL, end = NULL,
                                    ops = NULL, as_of = NULL, vintage = NULL,
                                    format = c("json", "sdmx-json")) {
  format <- match.arg(format)
  vintage <- .q_instant(vintage, "vintage")
  path <- paste0("/series/", qsid, "/observations")
  query <- list(
    start = .q_dates(start), end = .q_dates(end), as_of = .q_dates(as_of),
    vintage = vintage,
    ops = if (is.null(ops)) NULL else paste(ops, collapse = ",")
  )
  if (format == "sdmx-json") {
    resp <- .q_perform(client, path, query = c(query, list(format = "sdmx-json")),
                       accept = .q_accept_sdmx_data)
    return(.q_json(resp))
  }
  rows <- list()
  meta <- list()
  cursor <- NULL
  repeat {
    resp <- .q_perform(client, path, query = c(query, list(cursor = cursor)))
    body <- .q_json(resp)
    rows <- c(rows, body$data)
    meta <- body$meta
    cursor <- meta$next_cursor
    if (is.null(cursor) || length(cursor) == 0L) break
  }
  out <- .q_obs_tibble(rows)
  attr(out, "meta") <- meta
  out
}

.q_field <- function(rows, field, convert = as.character, na = NA_character_) {
  vapply(rows, function(r) {
    v <- r[[field]]
    if (is.null(v) || length(v) == 0L) na else convert(v)
  }, FUN.VALUE = na)
}

.q_json_text <- function(x) as.character(jsonlite::toJSON(x, auto_unbox = TRUE))

# recorded_at chega em UTC ("...+00:00"); lê como UTC sem o sufixo.
.q_utc <- function(x) {
  as.POSIXct(sub("(Z|[+-]00:?00)$", "", x), format = "%Y-%m-%dT%H:%M:%OS",
             tz = "UTC")
}

# Colunas opcionais de /revisions (vendas e resgates do Tesouro Direto): só entram,
# depois das fixas, quando alguma linha as traz.
.q_rev_extra <- list(
  count = list(convert = as.integer, na = NA_integer_),
  unit_price = list(convert = as.numeric, na = NA_real_),
  quantity = list(convert = as.numeric, na = NA_real_)
)

.q_rev_tibble <- function(rows) {
  out <- tibble::tibble(
    entity = .q_field(rows, "entity"),
    period = .q_field(rows, "period"),
    date = as.Date(.q_field(rows, "date")),
    date_end = as.Date(.q_field(rows, "date_end")),
    dimensions = .q_field(rows, "dimensions", .q_json_text),
    measure = .q_field(rows, "measure"),
    type = .q_field(rows, "type"),
    previous_value = .q_field(rows, "previous_value", as.numeric, NA_real_),
    value = .q_field(rows, "value", as.numeric, NA_real_),
    recorded_at = .q_utc(.q_field(rows, "recorded_at")),
    origin = .q_field(rows, "origin")
  )
  for (name in names(.q_rev_extra)) {
    present <- any(vapply(rows, function(r) !is.null(r[[name]]), logical(1)))
    if (present) {
      spec <- .q_rev_extra[[name]]
      out[[name]] <- .q_field(rows, name, spec$convert, spec$na)
    }
  }
  out
}

#' Eventos de revisão de uma série (`GET /series/{qsid}/revisions`).
#'
#' Do mais recente ao mais antigo; segue o cursor até o fim. As onze colunas
#' fixas são sempre as mesmas: `entity`, `period`, `date`, `date_end`, `dimensions` (JSON
#' em texto), `measure`, `type` (`"insert"`, `"update"` ou `"delete"`),
#' `previous_value`, `value`, `recorded_at` (`POSIXct` UTC) e `origin`. A chave
#' da observação depende da fonte: séries `ts:` preenchem `date` (e `date_end`);
#' painéis e cortes, `entity`, `period`, `dimensions` e `measure`; o resto fica `NA`.
#' Vendas e resgates do Tesouro Direto acrescentam, depois dessas, `count`
#' (inteiro: quantas linhas idênticas), `unit_price` e `quantity`; as colunas só
#' existem quando a resposta traz o campo, então as onze fixas não mudam.
#' @param client Cliente de [quantilica_client()].
#' @param qsid QSID, ex. `"bcb:433"`.
#' @param start,end Janela da data de referência da observação (`Date` ou texto ISO).
#' @param since Só os eventos registrados a partir deste instante: `"AAAA-MM-DD"`
#'   (início do dia em America/Sao_Paulo), texto ISO 8601 com fuso, `Date` ou `POSIXct`.
#' @param limit Tamanho da página (as páginas seguintes são lidas sozinhas).
#' @return Tibble com atributo `meta`; `attr(, "meta")$coverage_start` é o início
#'   do histórico completo (`NULL` = a fonte ainda não tem cobertura).
#' @export
quantilica_revisions <- function(client, qsid, start = NULL, end = NULL,
                                 since = NULL, limit = NULL) {
  since <- .q_instant(since, "since")
  rows <- list()
  meta <- list()
  cursor <- NULL
  repeat {
    resp <- .q_perform(
      client, paste0("/series/", qsid, "/revisions"),
      query = list(
        start = .q_dates(start), end = .q_dates(end), since = since,
        limit = limit, cursor = cursor
      )
    )
    body <- .q_json(resp)
    rows <- c(rows, body$data)
    meta <- body$meta
    cursor <- meta$next_cursor
    if (is.null(cursor) || length(cursor) == 0L) break
  }
  out <- .q_rev_tibble(rows)
  attr(out, "meta") <- meta
  out
}

#' Lote de séries (`POST /series:batch`) em formato longo.
#' @param client Cliente de [quantilica_client()].
#' @param qsids Vetor de QSIDs.
#' @param start,end Janela opcional.
#' @return Tibble `qsid`, `date`, `value`; QSIDs ausentes em `attr(, "missing")`.
#' @export
quantilica_batch <- function(client, qsids, start = NULL, end = NULL) {
  body <- Filter(Negate(is.null), list(
    qsids = as.list(qsids), start = .q_dates(start), end = .q_dates(end)
  ))
  items <- .q_json(.q_perform(client, "/series:batch", body = body))$data
  found <- Filter(function(i) isTRUE(i$found), items)
  out <- purrr::list_rbind(purrr::map(found, function(i) {
    obs <- .q_obs_tibble(i$data)
    obs$qsid <- rep(i$qsid, nrow(obs))
    obs[, c("qsid", "date", "value")]
  }))
  if (nrow(out) == 0) {
    out <- tibble::tibble(qsid = character(), date = as.Date(character()),
                          value = numeric())
  }
  attr(out, "missing") <- vapply(
    Filter(function(i) !isTRUE(i$found), items), function(i) i$qsid, character(1)
  )
  out
}

#' Busca no catálogo de séries.
#' @param client Cliente de [quantilica_client()].
#' @param q Texto de busca.
#' @param source Fonte (`"bcb"`, `"rtn"`, ...), opcional.
#' @return Tibble `qsid`, `source`, `label`, `unit`.
#' @export
quantilica_search <- function(client, q, source = NULL) {
  items <- .q_json(.q_perform(client, "/search",
                              query = list(q = q, source = source)))$data
  chr <- function(field) vapply(items, function(i) i[[field]] %||% NA_character_,
                                character(1))
  tibble::tibble(qsid = chr("qsid"), source = chr("source"),
                 label = chr("label"), unit = chr("unit"))
}

#' Divulgações recentes de dados.
#' @param client Cliente de [quantilica_client()].
#' @param source Fonte opcional.
#' @param since Data/hora ISO mínima.
#' @return Tibble `source`, `dataset`, `period`, `release_date`.
#' @export
quantilica_releases <- function(client, source = NULL, since = NULL) {
  items <- .q_json(.q_perform(client, "/releases",
                              query = list(source = source, since = since)))$data
  chr <- function(field) vapply(items, function(i) i[[field]] %||% NA_character_,
                                character(1))
  tibble::tibble(source = chr("source"), dataset = chr("dataset"),
                 period = chr("period"), release_date = chr("release_date"))
}

.q_segment <- function(x, name) {
  if (!is.character(x) || length(x) != 1L || is.na(x) || !nzchar(trimws(x)) ||
        grepl("[/?#[:space:]]", x)) {
    stop(sprintf("`%s` deve ser um texto sem espaços nem `/`, `?` ou `#`.", name),
         call. = FALSE)
  }
  trimws(x)
}

#' Estrutura SDMX dos conjuntos publicados (`GET /sdmx/structure/...`).
#'
#' Rota aberta: funciona sem `api_key` e nunca envia credencial. A consulta segue o
#' SDMX REST 2.x; o retorno é a mensagem de estrutura SDMX-JSON 2.1.0 como lista
#' aninhada, sem simplificar (`data$dataStructures`, `data$dataflows`,
#' `data$codelists`, `data$conceptSchemes`).
#' @param client Cliente de [quantilica_client()].
#' @param type `"datastructure"`, `"dataflow"`, `"codelist"`, `"conceptscheme"` ou
#'   `"all"`.
#' @param agency Agência (`"QUANTILICA"`; `NULL` omite o segmento, e então `id` e
#'   `version` também).
#' @param id Identificador do artefato (`"*"` ou vários separados por vírgula);
#'   `NULL` lista o tipo inteiro.
#' @param version Versão (`"1.0"`, `"~"`, `"latest"`, `"*"`); exige `id`.
#' @param references O que juntar ao artefato: `"none"` (padrão do servidor),
#'   `"children"`, `"descendants"`, `"parents"`, `"all"` ou um tipo; vários viram
#'   uma lista separada por vírgula.
#' @param detail `"full"` (padrão do servidor), `"allstubs"`, `"referencestubs"`...
#' @param item Itens de uma codelist ou de um concept scheme (exige `version`).
#' @return Lista da mensagem; `list()` quando uma consulta com curinga não casa
#'   nenhum artefato (204). Artefato inexistente é a condição `quantilica_not_found`.
#' @export
quantilica_structure <- function(client, type, agency = "QUANTILICA", id = NULL,
                                 version = NULL, references = NULL, detail = NULL,
                                 item = NULL) {
  segments <- list(type = type, agency = agency, id = id, version = version,
                   item = item)
  parts <- character()
  missing_name <- NULL
  for (name in names(segments)) {
    value <- segments[[name]]
    if (is.null(value)) {
      missing_name <- missing_name %||% name
      next
    }
    if (!is.null(missing_name)) {
      stop(sprintf("`%s` exige `%s`.", name, missing_name), call. = FALSE)
    }
    parts <- c(parts, .q_segment(value, name))
  }
  resp <- .q_perform(
    client, paste0("/sdmx/structure/", paste(parts, collapse = "/")),
    query = list(
      references = if (is.null(references)) NULL else paste(references, collapse = ","),
      detail = detail
    ),
    accept = .q_accept_sdmx_structure, auth = FALSE
  )
  if (httr2::resp_status(resp) == 204L || !httr2::resp_has_body(resp)) {
    return(list())
  }
  .q_json(resp)
}

# Chave SDMX ("M.SP+RJ.FATAL"): "." entre as dimensões, "+" entre valores. Texto pronto
# ou uma lista/vetor com um item por dimensão (NULL, NA ou "*" = curinga; um vetor de
# valores vira "A+B"). Chave vazia ou só de curingas vale ausente (todas).
.q_sdmx_key <- function(key) {
  if (is.null(key)) {
    return(NULL)
  }
  if (is.character(key) && length(key) == 1L && !is.list(key)) {
    text <- trimws(key)
  } else {
    parts <- vapply(as.list(key), function(item) {
      if (is.null(item) || all(is.na(item))) {
        return("")
      }
      paste(trimws(as.character(item)), collapse = "+")
    }, character(1))
    text <- paste(parts, collapse = ".")
  }
  if (is.na(text) || grepl("[/?#[:space:]]", text)) {
    stop("`key` inválida: sem espaços nem `/`, `?` ou `#`.", call. = FALSE)
  }
  if (!nzchar(gsub("[.*]", "", text))) {
    return(NULL)
  }
  text
}

.q_count <- function(x, name) {
  if (is.null(x)) {
    return(NULL)
  }
  if (!is.numeric(x) || length(x) != 1L || is.na(x) || x < 1 || x != round(x)) {
    stop(sprintf("`%s` deve ser um inteiro >= 1.", name), call. = FALSE)
  }
  as.integer(x)
}

#' Dados SDMX dos conjuntos publicados (`GET /sdmx/data/...`).
#'
#' Mesma credencial, escopo e cota de [quantilica_observations()]; só os conjuntos
#' publicados e de redistribuição livre. Um dataflow por chamada, com a chave SDMX
#' no desenho do SDMX REST.
#' @param client Cliente de [quantilica_client()].
#' @param dataflow Id do dataflow (`"DF_<FONTE>__<SLUG>__<MEDIDA>"`; veja
#'   `quantilica_structure(client, "dataflow")`).
#' @param key Chave: `"."` entre as dimensões na ordem da DSD (frequência, área de
#'   referência e as declaradas), `"+"` entre valores, vazio ou `"*"` como curinga
#'   (`"M.SP+RJ.FATAL"`). Também aceita uma lista com um item por dimensão
#'   (`list("M", c("SP", "RJ"), "FATAL")`; `NULL` é curinga). Sem `key`, vale o
#'   dataflow inteiro, com a área de referência nas UFs.
#' @param version Versão do dataflow (`"1.0"`, `"~"`): o pedido vira
#'   `agência,id,versão`.
#' @param agency Agência (`"QUANTILICA"`), usada com `version`.
#' @param start_period,end_period Limites do tempo: `AAAA`, `AAAA-MM`, `AAAA-MM-DD`,
#'   `AAAA-Qn` ou `AAAA-Sn` (texto), ou `Date`.
#' @param first_n,last_n As primeiras ou as últimas N observações de cada série
#'   (excludentes).
#' @param dimension_at_observation `"TIME_PERIOD"` (padrão: séries com as
#'   observações pelo período) ou `"AllDimensions"` (visão plana).
#' @param format `"json"` (padrão: a mensagem SDMX-JSON 2.1.0 como lista aninhada,
#'   sem simplificar) ou `"csv"` (SDMX-CSV 2.0 como tibble de colunas de texto, com
#'   `OBS_VALUE` numérico e `NaN` na observação ausente).
#' @return Lista da mensagem (`format = "json"`) ou tibble (`format = "csv"`). Chave
#'   com curinga sem nenhuma observação (204) devolve `list()` (ou um tibble sem
#'   linhas); chave concreta sem observações, dataflow inexistente e conjunto não
#'   público são a condição `quantilica_not_found`; consulta além de 24 leituras,
#'   200 mil observações ou dos tetos do conjunto é `quantilica_payload_too_large`
#'   (413); leitura que passa do tempo, `quantilica_service_unavailable` (503).
#' @export
quantilica_sdmx_data <- function(client, dataflow, key = NULL, version = NULL,
                                 agency = "QUANTILICA", start_period = NULL,
                                 end_period = NULL, first_n = NULL, last_n = NULL,
                                 dimension_at_observation = NULL,
                                 format = c("json", "csv")) {
  format <- match.arg(format)
  flow <- .q_segment(dataflow, "dataflow")
  if (!is.null(version)) {
    if (grepl(",", flow, fixed = TRUE)) {
      stop("`version` não se combina com um dataflow 'agência,id,versão'.",
           call. = FALSE)
    }
    ver <- .q_segment(version, "version")
    if (grepl(",", ver, fixed = TRUE)) {
      stop("`version` inválida.", call. = FALSE)
    }
    flow <- paste(.q_segment(agency, "agency"), flow, ver, sep = ",")
  }
  first_n <- .q_count(first_n, "first_n")
  last_n <- .q_count(last_n, "last_n")
  if (!is.null(first_n) && !is.null(last_n)) {
    stop("`first_n` e `last_n` são excludentes.", call. = FALSE)
  }
  if (!is.null(dimension_at_observation) &&
        !dimension_at_observation %in% c("TIME_PERIOD", "AllDimensions")) {
    stop("`dimension_at_observation` deve ser \"TIME_PERIOD\" ou \"AllDimensions\".",
         call. = FALSE)
  }
  path <- paste0("/sdmx/data/", flow)
  text_key <- .q_sdmx_key(key)
  if (!is.null(text_key)) {
    path <- paste0(path, "/", text_key)
  }
  period <- function(x) {
    if (is.null(x)) {
      NULL
    } else if (inherits(x, "Date")) {
      base::format(x, "%Y-%m-%d")
    } else {
      as.character(x)
    }
  }
  query <- list(
    startPeriod = period(start_period), endPeriod = period(end_period),
    firstNObservations = first_n, lastNObservations = last_n,
    dimensionAtObservation = dimension_at_observation
  )
  csv <- format == "csv"
  resp <- .q_perform(
    client, path, query = query,
    accept = if (csv) .q_accept_sdmx_csv else .q_accept_sdmx_data,
    cache_sub = if (csv) "sdmx-csv" else NULL
  )
  empty <- httr2::resp_status(resp) == 204L || !httr2::resp_has_body(resp)
  if (!csv) {
    return(if (empty) list() else .q_json(resp))
  }
  if (empty) {
    return(tibble::tibble())
  }
  out <- utils::read.csv(
    text = httr2::resp_body_string(resp), colClasses = "character",
    na.strings = character(), check.names = FALSE, stringsAsFactors = FALSE
  )
  if ("OBS_VALUE" %in% names(out)) {
    out$OBS_VALUE <- suppressWarnings(as.numeric(out$OBS_VALUE))
  }
  tibble::as_tibble(out)
}
