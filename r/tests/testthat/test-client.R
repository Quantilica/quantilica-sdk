# Usa httr2::with_mocked_responses(); roda onde httr2/testthat estão instalados.
# Os auxiliares (json_resp, query_of, ...) ficam em helper-http.R.
client <- quantilica_client("qd_test_x", "https://example.test/api/v2",
                            cache_dir = NULL)

test_that("observations devolve tibble date/value", {
  mock <- function(req) {
    json_resp(list(
      data = list(list(date = "2025-01-01", value = 0.42),
                  list(date = "2025-02-01", value = 1.31)),
      meta = list(qsid = "bcb:1", next_cursor = NULL)
    ))
  }
  out <- httr2::with_mocked_responses(mock, quantilica_observations(client, "bcb:1"))
  expect_s3_class(out, "tbl_df")
  expect_equal(out$value, c(0.42, 1.31))
  expect_s3_class(out$date, "Date")
})

test_that("403 vira condição quantilica_insufficient_scope", {
  mock <- function(req) {
    json_resp(list(type = "https://docs.quantilica.com/problems/insufficient-scope",
                   title = "Escopo insuficiente", status = 403L, detail = "x",
                   required_scope = "read:bcb"), status = 403L)
  }
  expect_error(
    httr2::with_mocked_responses(mock, quantilica_series(client, "bcb:1")),
    class = "quantilica_insufficient_scope"
  )
})

test_that("429 com Retry-After é reexecutado", {
  server <- local_api_server()
  out <- quantilica_series(server_client(server, "retryafter", cache_dir = NULL), "bcb:1")
  expect_equal(out$qsid, "bcb:1")
  expect_equal(server_stats(server, "retryafter")$calls, 2L)
})

obs_page <- function(meta = list(qsid = "bcb:1")) {
  json_resp(list(
    data = list(list(date = "2025-03-01", value = 0.5)),
    meta = meta
  ))
}

test_that("vintage aceita texto, Date e POSIXct com fuso, e convive com as_of", {
  seen <- NULL
  mock <- function(req) {
    seen <<- query_of(req)
    obs_page(list(qsid = "bcb:1",
                  vintage = "2025-04-02T03:00:00+00:00",
                  vintage_coverage_start = "2025-01-01T03:00:00+00:00"))
  }
  call <- function(v) {
    httr2::with_mocked_responses(
      mock, quantilica_observations(client, "bcb:1", as_of = "2025-03-31", vintage = v)
    )
  }
  out <- call("2025-04-01")
  expect_equal(seen$vintage, "2025-04-01")
  expect_equal(seen$as_of, "2025-03-31")
  expect_equal(attr(out, "meta")$vintage_coverage_start, "2025-01-01T03:00:00+00:00")
  call(as.Date("2025-04-01"))
  expect_equal(seen$vintage, "2025-04-01")
  call(as.POSIXct("2025-04-01 10:00:00", tz = "America/Sao_Paulo"))
  expect_equal(seen$vintage, "2025-04-01T13:00:00Z")
  call("2025-04-01T10:00:00-03:00")
  expect_equal(seen$vintage, "2025-04-01T10:00:00-03:00")
})

test_that("sem vintage a query não leva o parâmetro", {
  seen <- NULL
  mock <- function(req) {
    seen <<- query_of(req)
    obs_page()
  }
  httr2::with_mocked_responses(mock, quantilica_observations(client, "bcb:1"))
  expect_null(seen$vintage)
})

test_that("vintage de tipo inválido falha antes de qualquer requisição", {
  calls <- 0L
  mock <- function(req) {
    calls <<- calls + 1L
    obs_page()
  }
  expect_error(
    httr2::with_mocked_responses(
      mock, quantilica_observations(client, "bcb:1", vintage = 20250401)
    ),
    "vintage"
  )
  expect_error(
    httr2::with_mocked_responses(
      mock, quantilica_revisions(client, "bcb:1", since = c("2025-01-01", "2025-02-01"))
    ),
    "since"
  )
  expect_equal(calls, 0L)
})

test_that("revisions segue o cursor e devolve colunas estáveis", {
  queries <- list()
  base_meta <- list(qsid = "bcb:1", source = "bcb", limit = 2L,
                    coverage_start = "2025-01-01T03:00:00+00:00")
  mock <- function(req) {
    queries[[length(queries) + 1L]] <<- query_of(req)
    if (length(queries) == 1L) {
      return(json_resp(list(
        data = list(
          list(date = "2025-03-01", type = "update",
               previous_value = 0.1, value = 0.2,
               recorded_at = "2025-04-03T12:00:00+00:00", origin = "bcb-sgs"),
          list(date = "2025-02-01", type = "delete", previous_value = 0.3,
               recorded_at = "2025-04-02T12:30:15+00:00")
        ),
        meta = c(base_meta, list(count = 2L, next_cursor = "c2"))
      )))
    }
    json_resp(list(
      data = list(list(date = "2025-01-01", type = "insert", value = 0.4, recorded_at = "2025-04-01T12:00:00+00:00",
                       origin = "bcb-sgs")),
      meta = c(base_meta, list(count = 1L))
    ))
  }
  out <- httr2::with_mocked_responses(
    mock, quantilica_revisions(client, "bcb:1", start = "2025-01-01",
                               since = "2025-04-01", limit = 2)
  )
  expect_equal(length(queries), 2L)
  expect_equal(queries[[1]]$since, "2025-04-01")
  expect_equal(queries[[1]]$limit, "2")
  expect_null(queries[[1]]$cursor)
  expect_equal(queries[[2]]$cursor, "c2")
  expect_equal(
    names(out),
    c("entity", "period", "date", "date_end", "dimensions", "measure", "type",
      "previous_value", "value", "recorded_at", "origin")
  )
  expect_equal(out$type, c("update", "delete", "insert"))
  expect_equal(out$previous_value, c(0.1, 0.3, NA))
  expect_equal(out$value, c(0.2, NA, 0.4))
  expect_s3_class(out$date, "Date")
  expect_s3_class(out$recorded_at, "POSIXct")
  expect_equal(format(out$recorded_at[2], "%H:%M:%S", tz = "UTC"), "12:30:15")
  expect_true(all(is.na(out$entity)))
  expect_equal(attr(out, "meta")$coverage_start, "2025-01-01T03:00:00+00:00")
})

test_that("revisions de painel preenche entity/period/dimensions/measure", {
  mock <- function(req) {
    json_resp(list(
      data = list(list(entity = "SP", period = "2025-03", date = "2025-03-01",
                       dimensions = list(sexo = "F"), measure = "saldo",
                       type = "update", previous_value = 1, value = 2,
                       recorded_at = "2025-04-01T12:00:00+00:00", origin = "x")),
      meta = list(qsid = "cs:x/y", source = "x", count = 1L)
    ))
  }
  out <- httr2::with_mocked_responses(mock, quantilica_revisions(client, "cs:x/y"))
  expect_equal(out$entity, "SP")
  expect_equal(out$period, "2025-03")
  expect_equal(out$dimensions, "{\"sexo\":\"F\"}")
  expect_true(is.na(out$date_end))
  expect_null(attr(out, "meta")$coverage_start)
})

test_that("revisions vazio devolve tibble com as colunas e tipos", {
  mock <- function(req) {
    json_resp(list(data = list(), meta = list(count = 0L)))
  }
  out <- httr2::with_mocked_responses(mock, quantilica_revisions(client, "bcb:1"))
  expect_equal(nrow(out), 0L)
  expect_equal(ncol(out), 11L)
  expect_s3_class(out$recorded_at, "POSIXct")
})

test_that("problemas do histórico viram condições tipadas", {
  problem <- function(kind, status, ...) {
    function(req) {
      json_resp(c(list(type = paste0("https://docs.quantilica.com/problems/", kind),
                       title = kind, status = status, detail = "d"), list(...)),
                status = status)
    }
  }
  run <- function(mock) {
    httr2::with_mocked_responses(
      mock, quantilica_observations(client, "bcb:1", vintage = "2024-01-01")
    )
  }
  err <- tryCatch(
    run(problem("vintage-sem-cobertura", 400L,
                coverage_start = "2025-01-01T03:00:00+00:00",
                vintage = "2024-01-01T03:00:00+00:00")),
    error = function(e) e
  )
  expect_s3_class(err, "quantilica_vintage_sem_cobertura")
  expect_s3_class(err, "quantilica_error")
  expect_equal(err$coverage_start, "2025-01-01T03:00:00+00:00")
  expect_equal(err$problem$vintage, "2024-01-01T03:00:00+00:00")
  expect_error(run(problem("vintage-nao-suportado", 400L)),
               class = "quantilica_vintage_nao_suportado")
  recente <- tryCatch(
    run(problem("vintage-recente", 400L,
                latest_allowed = "2026-11-29T14:00:00+00:00",
                vintage = "2026-11-30T03:00:00+00:00")),
    error = function(e) e
  )
  expect_s3_class(recente, "quantilica_vintage_recente")
  expect_s3_class(recente, "quantilica_error")
  expect_equal(recente$latest_allowed, "2026-11-29T14:00:00+00:00")
  expect_error(run(problem("plan-upgrade-required", 403L, plan = "free")),
               class = "quantilica_plan_upgrade_required")
  expect_error(run(problem("invalid-parameter", 400L, parameter = "vintage")),
               class = "quantilica_invalid_parameter")
  expect_error(run(problem("not-found", 404L)), class = "quantilica_not_found")
})

test_that("revisions com count/unit_price/quantity acrescenta as colunas ao fim", {
  mock <- function(req) {
    json_resp(list(
      data = list(
        list(entity = "NTN-B", date = "2025-03-01", type = "delete", count = 2L,
             unit_price = 3500.5, quantity = 1.5, previous_value = 100,
             recorded_at = "2025-04-02T12:00:00+00:00", origin = "td"),
        list(entity = "NTN-B", date = "2025-03-01", type = "insert", count = 1L,
             value = 50, recorded_at = "2025-04-02T12:00:00+00:00", origin = "td")
      ),
      meta = list(qsid = "ts:td/vendas/x", source = "td", count = 2L)
    ))
  }
  out <- httr2::with_mocked_responses(mock, quantilica_revisions(client, "ts:td/vendas/x"))
  fixed <- c("entity", "period", "date", "date_end", "dimensions", "measure", "type",
             "previous_value", "value", "recorded_at", "origin")
  expect_equal(names(out), c(fixed, "count", "unit_price", "quantity"))
  expect_type(out$count, "integer")
  expect_equal(out$count, c(2L, 1L))
  expect_equal(out$unit_price, c(3500.5, NA))
  expect_equal(out$quantity, c(1.5, NA))
  expect_equal(out$entity, c("NTN-B", "NTN-B"))
})

test_that("revisions sem os campos opcionais mantém só as onze colunas fixas", {
  mock <- function(req) {
    json_resp(list(
      data = list(list(date = "2025-03-01", type = "update", previous_value = 0.1,
                       value = 0.2, recorded_at = "2025-04-03T12:00:00+00:00",
                       origin = "bcb-sgs")),
      meta = list(qsid = "bcb:1", source = "bcb", count = 1L)
    ))
  }
  out <- httr2::with_mocked_responses(mock, quantilica_revisions(client, "bcb:1"))
  expect_equal(ncol(out), 11L)
  expect_false(any(c("count", "unit_price", "quantity") %in% names(out)))
})
