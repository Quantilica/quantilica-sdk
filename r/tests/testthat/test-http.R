# Política HTTP do cliente: User-Agent, cache por ETag/304, backoff e cota.

client <- test_client()

test_that("o User-Agent leva a versão do DESCRIPTION, sem número repetido no código", {
  seen <- NULL
  mock <- function(req) {
    seen <<- req$options$useragent
    json_resp(list(qsid = "bcb:1"))
  }
  httr2::with_mocked_responses(mock, quantilica_series(client, "bcb:1"))
  expect_match(seen, "^quantilica-r/")
  skip_if_not(isNamespaceLoaded("quantilica"), "pacote não instalado (código lido por source())")
  expect_equal(seen, paste0("quantilica-r/", as.character(utils::packageVersion("quantilica"))))
  expect_false(grepl("dev", seen, fixed = TRUE))
})

test_that("Authorization só vai com chave; Accept padrão é application/json", {
  sent <- NULL
  mock <- function(req) {
    sent <<- req
    json_resp(list(qsid = "bcb:1"))
  }
  httr2::with_mocked_responses(mock, quantilica_series(client, "bcb:1"))
  expect_equal(header_of(sent, "Authorization"), "Bearer qd_test_x")
  expect_equal(header_of(sent, "Accept"), "application/json")
  anon <- quantilica_client("", "https://example.test/api/v2", cache_dir = NULL)
  httr2::with_mocked_responses(mock, quantilica_series(anon, "bcb:1"))
  expect_null(header_of(sent, "Authorization"))
})

test_that("cache por ETag revalida com If-None-Match e reaproveita o corpo no 304", {
  server <- local_api_server()
  cache <- tempfile("quantilica-cache-")
  on.exit(unlink(cache, recursive = TRUE), add = TRUE)
  cached <- server_client(server, "etag", cache_dir = cache)
  first <- quantilica_series(cached, "bcb:1")
  second <- quantilica_series(cached, "bcb:1")
  validators <- server_stats(server, "etag")$validators
  expect_length(validators, 2L)
  expect_equal(validators[[1]], "")
  expect_equal(validators[[2]], "\"v1\"")
  expect_equal(second, first)
  expect_equal(second$label, "IPCA")
})

test_that("cache_dir = NULL não envia If-None-Match", {
  validators <- list()
  mock <- function(req) {
    validators[length(validators) + 1L] <<- list(header_of(req, "If-None-Match"))
    json_resp(list(qsid = "bcb:1"), headers = list(ETag = "\"v1\""))
  }
  httr2::with_mocked_responses(mock, quantilica_series(client, "bcb:1"))
  httr2::with_mocked_responses(mock, quantilica_series(client, "bcb:1"))
  expect_length(validators, 2L)
  expect_true(all(vapply(validators, is.null, logical(1))))
})

test_that("429 sem Retry-After usa o backoff exponencial e termina", {
  server <- local_api_server()
  slow <- server_client(server, "backoff", cache_dir = NULL, backoff_base = 0.05)
  elapsed <- system.time(out <- quantilica_series(slow, "bcb:1"))[["elapsed"]]
  expect_equal(out$qsid, "bcb:1")
  expect_equal(server_stats(server, "backoff")$calls, 3L)
  # esperas de 0,05 s e 0,10 s entre as três tentativas
  expect_gte(elapsed, 0.12)
})

test_that("tentativas esgotadas em 429 viram a condição rate_limit_exceeded", {
  server <- local_api_server()
  few <- server_client(server, "exhaust", cache_dir = NULL, max_tries = 2)
  expect_error(quantilica_series(few, "bcb:1"), class = "quantilica_rate_limit_exceeded")
  expect_equal(server_stats(server, "exhaust")$calls, 2L)
})

test_that("cota excedida (quota-exceeded) não é reexecutada", {
  calls <- 0L
  mock <- function(req) {
    calls <<- calls + 1L
    json_resp(list(type = "https://docs.quantilica.com/problems/quota-exceeded",
                   title = "Cota", status = 429L, detail = "mensal"),
              status = 429L, headers = list(`Retry-After` = "0"))
  }
  err <- tryCatch(
    httr2::with_mocked_responses(mock, quantilica_series(client, "bcb:1")),
    error = function(e) e
  )
  expect_s3_class(err, "quantilica_quota_exceeded")
  expect_s3_class(err, "quantilica_error")
  expect_equal(err$status, 429L)
  expect_equal(calls, 1L)
})
