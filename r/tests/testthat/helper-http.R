# Auxiliares dos testes (testthat carrega helper-*.R antes dos test-*.R).
# Sem rede externa: as respostas vêm de httr2::with_mocked_responses() ou, para a
# repetição em 429 e o cache por ETag, de um servidor local (webfakes). A resposta
# simulada do httr2 não passa pela repetição nem pelo cache, então esses dois
# comportamentos só são exercitados com uma requisição de verdade.

json_resp <- function(body, status = 200L, headers = list()) {
  httr2::response_json(status_code = status, headers = headers, body = body)
}

# Resposta com corpo JSON e Content-Type escolhido (ex.: SDMX-JSON).
typed_resp <- function(body, content_type, status = 200L, headers = list()) {
  httr2::response(
    status_code = status,
    headers = c(list(`Content-Type` = content_type), headers),
    body = charToRaw(as.character(jsonlite::toJSON(body, auto_unbox = TRUE)))
  )
}

query_of <- function(req) httr2::url_parse(req$url)$query

path_of <- function(req) httr2::url_parse(req$url)$path

# Cabeçalho do pedido, sem diferenciar maiúsculas; NULL quando ausente.
header_of <- function(req, name) {
  # httr2 recente guarda o Authorization protegido: só req_get_headers() o revela.
  headers <- if ("req_get_headers" %in% getNamespaceExports("httr2")) {
    httr2::req_get_headers(req, "reveal")
  } else {
    req$headers
  }
  hit <- headers[tolower(names(headers)) == tolower(name)]
  if (length(hit) == 0L) NULL else as.character(hit[[1]])
}

test_client <- function(...) {
  quantilica_client("qd_test_x", "https://example.test/api/v2", cache_dir = NULL, ...)
}

# Servidor local com um cenário por prefixo de caminho (`/<cenario>/series/<qsid>`)
# e `/<cenario>/stats` com o número de pedidos e os If-None-Match recebidos. Os
# handlers rodam em outro processo: não usam nada do ambiente dos testes.
local_api_server <- function(env = parent.frame()) {
  app <- webfakes::new_app()
  app$locals$validators <- list()
  series <- function(req, res) {
    loc <- req$app$locals
    sc <- req$params$scenario
    n <- length(loc$validators[[sc]]) + 1L
    inm <- req$get_header("If-None-Match")
    loc$validators[[sc]] <- c(loc$validators[[sc]], if (is.null(inm)) "" else inm)
    limit <- "https://docs.quantilica.com/problems/rate-limit-exceeded"
    ok <- list(qsid = "bcb:1", label = "IPCA")
    if (sc == "retryafter" && n == 1L) {
      res$set_status(429L)$set_header("Retry-After", "0")
      return(res$send_json(list(type = limit), auto_unbox = TRUE))
    }
    if (sc == "backoff" && n < 3L) {
      res$set_status(429L)
      return(res$send_json(list(type = limit), auto_unbox = TRUE))
    }
    if (sc == "exhaust") {
      res$set_status(429L)$set_header("Retry-After", "0")
      return(res$send_json(
        list(type = limit, title = "Limite", status = 429L, detail = "x"),
        auto_unbox = TRUE
      ))
    }
    if (sc == "etag") {
      res$set_header("ETag", "\"v1\"")
      if (identical(inm, "\"v1\"")) {
        # o webfakes poria text/plain no 304; um servidor real repete o tipo ou o omite
        res$set_header("Content-Type", "application/json")
        return(res$set_status(304L)$send(""))
      }
    }
    res$send_json(ok, auto_unbox = TRUE)
  }
  stats <- function(req, res) {
    seen <- req$app$locals$validators[[req$params$scenario]]
    res$send_json(list(calls = length(seen), validators = as.list(seen)),
                  auto_unbox = TRUE)
  }
  environment(series) <- globalenv()
  environment(stats) <- globalenv()
  app$get(webfakes::new_regexp("^/(?<scenario>[a-z]+)/series/(?<qsid>.+)$"), series)
  app$get(webfakes::new_regexp("^/(?<scenario>[a-z]+)/stats$"), stats)
  webfakes::local_app_process(app, .local_envir = env)
}

server_client <- function(server, scenario, ...) {
  quantilica_client("qd_test_x", server$url(paste0("/", scenario)), ...)
}

server_stats <- function(server, scenario) {
  url <- server$url(paste0("/", scenario, "/stats"))
  httr2::resp_body_json(httr2::req_perform(httr2::request(url)),
                        simplifyVector = FALSE)
}

# Servidor local do /sdmx/data, um cenário por prefixo de caminho
# (`/<cenario>/sdmx/data/<flowRef>[/<chave>]`):
#   echo   200 com o que o servidor recebeu (caminho, query, Accept, Authorization) no
#          campo `echo` do JSON; com `Accept` de CSV devolve um SDMX-CSV de duas linhas
#   etag   como o echo, com ETag próprio de cada formato e 304 quando o If-None-Match bate
#   vazio  204 (curinga sem nenhuma observação)
#   nada   404 Problem Details
#   grande 413 Problem Details
# Os handlers rodam em outro processo: não usam nada do ambiente dos testes.
sdmx_data_server <- function(env = parent.frame()) {
  app <- webfakes::new_app()
  data <- function(req, res) {
    sc <- req$params$scenario
    base <- "https://docs.quantilica.com/problems/"
    if (sc == "vazio") {
      return(res$set_status(204L)$send(""))
    }
    if (sc == "nada") {
      res$set_status(404L)
      return(res$send_json(list(type = paste0(base, "not-found"),
                                title = "Sem dados para a chave", status = 404L,
                                detail = "x"), auto_unbox = TRUE))
    }
    if (sc == "grande") {
      res$set_status(413L)
      return(res$send_json(list(type = paste0(base, "payload-too-large"),
                                title = "Consulta grande demais", status = 413L,
                                detail = "mais de 24 leituras"), auto_unbox = TRUE))
    }
    accept <- req$get_header("Accept")
    accept <- if (is.null(accept)) "" else accept
    csv <- grepl("csv", accept, fixed = TRUE)
    if (sc == "etag") {
      tag <- if (csv) "\"c1\"" else "\"j1\""
      res$set_header("ETag", tag)
      inm <- req$get_header("If-None-Match")
      if (identical(inm, tag)) {
        res$set_header("Content-Type", if (csv) "text/csv" else "application/json")
        return(res$set_status(304L)$send(""))
      }
    }
    if (csv) {
      res$set_type("application/vnd.sdmx.data+csv; version=2.0.0; charset=utf-8")
      return(res$send(paste0(
        "STRUCTURE,STRUCTURE_ID,FREQ,REF_AREA,TIME_PERIOD,OBS_VALUE\n",
        "dataflow,QUANTILICA:DF_X__Y__Z(1.0),M,SP,2026-05,12.5\n",
        "dataflow,QUANTILICA:DF_X__Y__Z(1.0),M,RJ,2026-05,NaN\n"
      )))
    }
    auth <- req$get_header("Authorization")
    res$send_json(list(
      meta = list(id = "IREF"),
      data = list(dataSets = list(list(series = list()))),
      echo = list(
        # o civetweb do webfakes decodifica o `+` do caminho como espaço (o servidor
        # real mantém o `+`); como o cliente recusa espaço na chave, espaço aqui só
        # pode ser um `+` enviado
        path = gsub(" ", "+", req$path, fixed = TRUE), query = req$query, accept = accept,
        authorization = if (is.null(auth)) NA_character_ else auth
      )
    ), auto_unbox = TRUE)
  }
  environment(data) <- globalenv()
  app$get(webfakes::new_regexp("^/(?<scenario>[a-z]+)/sdmx/data/(?<rest>.+)$"), data)
  webfakes::local_app_process(app, .local_envir = env)
}
