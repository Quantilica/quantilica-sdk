# quantilica_sdmx_data() contra um servidor local do webfakes (sem mocks do httr2): o
# caminho, a query e o Accept que o cliente envia são os que o servidor recebe de fato.

sdmx_json_type <- "application/vnd.sdmx.data+json; version=2.1.0"
sdmx_csv_type <- "application/vnd.sdmx.data+csv; version=2.0.0"

sdmx_data_client <- function(server, scenario, ...) {
  server_client(server, scenario, cache_dir = NULL, ...)
}

test_that("monta o caminho 1.x, a query e o Accept, com credencial", {
  server <- sdmx_data_server()
  client <- sdmx_data_client(server, "echo")
  out <- quantilica_sdmx_data(
    client, "DF_X__Y__Z", "M.SP+RJ.FATAL",
    start_period = "2020", end_period = as.Date("2021-06-30"), last_n = 2,
    dimension_at_observation = "AllDimensions"
  )
  expect_type(out, "list")
  expect_equal(out$meta$id, "IREF")
  echo <- out$echo
  expect_equal(echo$path, "/echo/sdmx/data/DF_X__Y__Z/M.SP+RJ.FATAL")
  expect_equal(echo$accept, sdmx_json_type)
  expect_equal(echo$authorization, "Bearer qd_test_x")
  expect_equal(echo$query$startPeriod, "2020")
  expect_equal(echo$query$endPeriod, "2021-06-30")
  expect_equal(echo$query$lastNObservations, "2")
  expect_equal(echo$query$dimensionAtObservation, "AllDimensions")
  expect_null(echo$query$firstNObservations)
})

test_that("a chave pode vir como lista, com curinga e valores múltiplos", {
  server <- sdmx_data_server()
  client <- sdmx_data_client(server, "echo")
  path_for <- function(...) quantilica_sdmx_data(client, "DF_X__Y__Z", ...)$echo$path
  expect_equal(path_for(list("M", c("SP", "RJ"), "FATAL")),
               "/echo/sdmx/data/DF_X__Y__Z/M.SP+RJ.FATAL")
  expect_equal(path_for(list("M", NULL, "FATAL")),
               "/echo/sdmx/data/DF_X__Y__Z/M..FATAL")
  # curinga no fim da chave chega intacto (com `*`: o servidor de teste, o civetweb do
  # webfakes, corta pontos finais do caminho, o que o servidor real não faz)
  expect_equal(path_for("M.*.*"), "/echo/sdmx/data/DF_X__Y__Z/M.*.*")
  # sem chave, ou só curingas, é o dataflow inteiro
  expect_equal(path_for(), "/echo/sdmx/data/DF_X__Y__Z")
  expect_equal(path_for("*.*"), "/echo/sdmx/data/DF_X__Y__Z")
  expect_equal(path_for(list(NULL, NULL)), "/echo/sdmx/data/DF_X__Y__Z")
})

test_that("version vira agência,id,versão", {
  server <- sdmx_data_server()
  client <- sdmx_data_client(server, "echo")
  out <- quantilica_sdmx_data(client, "DF_X__Y__Z", "M.SP.FATAL", version = "1.0")
  expect_equal(out$echo$path, "/echo/sdmx/data/QUANTILICA,DF_X__Y__Z,1.0/M.SP.FATAL")
  out <- quantilica_sdmx_data(client, "DF_X__Y__Z", version = "~", agency = "OUTRA")
  expect_equal(out$echo$path, "/echo/sdmx/data/OUTRA,DF_X__Y__Z,~")
})

test_that("format = 'csv' pede o SDMX-CSV e devolve um tibble", {
  server <- sdmx_data_server()
  client <- sdmx_data_client(server, "echo")
  out <- quantilica_sdmx_data(client, "DF_X__Y__Z", "M.SP+RJ.", format = "csv")
  expect_s3_class(out, "tbl_df")
  expect_equal(names(out), c("STRUCTURE", "STRUCTURE_ID", "FREQ", "REF_AREA",
                             "TIME_PERIOD", "OBS_VALUE"))
  expect_equal(out$REF_AREA, c("SP", "RJ"))
  expect_equal(out$TIME_PERIOD, c("2026-05", "2026-05"))
  expect_type(out$OBS_VALUE, "double")
  expect_equal(out$OBS_VALUE[1], 12.5)
  expect_true(is.nan(out$OBS_VALUE[2]))
})

test_that("curinga sem nenhuma observação (204) devolve vazio", {
  server <- sdmx_data_server()
  client <- sdmx_data_client(server, "vazio")
  expect_identical(quantilica_sdmx_data(client, "DF_X__Y__Z", "M.RJ."), list())
  csv <- quantilica_sdmx_data(client, "DF_X__Y__Z", "M.RJ.", format = "csv")
  expect_s3_class(csv, "tbl_df")
  expect_equal(nrow(csv), 0L)
})

test_that("404 e 413 viram condições tipadas", {
  server <- sdmx_data_server()
  expect_error(
    quantilica_sdmx_data(sdmx_data_client(server, "nada"), "DF_X__Y__Z", "M.RJ.X"),
    class = "quantilica_not_found"
  )
  err <- tryCatch(
    quantilica_sdmx_data(sdmx_data_client(server, "grande"), "DF_X__Y__Z", "M.."),
    error = function(e) e
  )
  expect_s3_class(err, "quantilica_payload_too_large")
  expect_s3_class(err, "quantilica_error")
  expect_equal(err$status, 413L)
  expect_match(err$problem$detail, "24 leituras")
})

test_that("o cache por ETag distingue o JSON do CSV do mesmo endereço", {
  server <- sdmx_data_server()
  client <- server_client(server, "etag", cache_dir = tempfile("quantilica-cache-"))
  args <- list(client, "DF_X__Y__Z", "M.SP+RJ.")
  csv1 <- do.call(quantilica_sdmx_data, c(args, format = "csv"))
  json1 <- do.call(quantilica_sdmx_data, args)
  # a segunda de cada uma revalida (If-None-Match) e o 304 devolve o corpo em cache
  csv2 <- do.call(quantilica_sdmx_data, c(args, format = "csv"))
  json2 <- do.call(quantilica_sdmx_data, args)
  expect_s3_class(csv2, "tbl_df")
  expect_equal(nrow(csv2), 2L)
  expect_identical(csv2, csv1)
  expect_equal(json2$meta$id, "IREF")
  expect_equal(json2$echo$path, json1$echo$path)
})

test_that("argumentos inválidos falham antes de qualquer requisição", {
  client <- test_client()
  expect_error(quantilica_sdmx_data(client, ""), "dataflow")
  expect_error(quantilica_sdmx_data(client, "DF/X"), "dataflow")
  expect_error(quantilica_sdmx_data(client, "DF_X", "M.SP/RJ"), "key")
  expect_error(quantilica_sdmx_data(client, "DF_X", first_n = 1, last_n = 1), "excludentes")
  expect_error(quantilica_sdmx_data(client, "DF_X", first_n = 0), "first_n")
  expect_error(quantilica_sdmx_data(client, "DF_X", last_n = "2"), "last_n")
  expect_error(quantilica_sdmx_data(client, "DF_X", dimension_at_observation = "x"),
               "dimension_at_observation")
  expect_error(quantilica_sdmx_data(client, "DF_X", format = "xml"), "should be one of")
  expect_error(quantilica_sdmx_data(client, "A,DF_X,1.0", version = "1.0"), "version")
  expect_error(quantilica_sdmx_data(client, "DF_X", version = "1,0"), "version")
})
