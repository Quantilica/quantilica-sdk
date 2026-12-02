# Lote, busca, divulgações, metadados SDMX e SDMX-JSON (sem rede).

client <- test_client()

test_that("batch envia o corpo, devolve formato longo e lista os ausentes", {
  seen <- NULL
  mock <- function(req) {
    seen <<- req
    json_resp(list(data = list(
      list(qsid = "bcb:1", found = TRUE,
           data = list(list(date = "2025-01-01", value = 1.5),
                       list(date = "2025-02-01", value = 2.5))),
      list(qsid = "bcb:2", found = TRUE,
           data = list(list(date = "2025-01-01", value = 10))),
      list(qsid = "bcb:9", found = FALSE)
    )))
  }
  out <- httr2::with_mocked_responses(
    mock, quantilica_batch(client, c("bcb:1", "bcb:2", "bcb:9"), start = "2025-01-01")
  )
  expect_equal(path_of(seen), "/api/v2/series:batch")
  expect_equal(seen$body$type, "json")
  expect_equal(unlist(seen$body$data$qsids), c("bcb:1", "bcb:2", "bcb:9"))
  expect_equal(seen$body$data$start, "2025-01-01")
  expect_null(seen$body$data$end)
  expect_equal(names(out), c("qsid", "date", "value"))
  expect_equal(out$qsid, c("bcb:1", "bcb:1", "bcb:2"))
  expect_equal(out$value, c(1.5, 2.5, 10))
  expect_s3_class(out$date, "Date")
  expect_equal(attr(out, "missing"), "bcb:9")
})

test_that("batch sem nenhuma série encontrada devolve tibble vazio tipado", {
  mock <- function(req) {
    json_resp(list(data = list(list(qsid = "bcb:9", found = FALSE))))
  }
  out <- httr2::with_mocked_responses(mock, quantilica_batch(client, "bcb:9"))
  expect_equal(nrow(out), 0L)
  expect_equal(names(out), c("qsid", "date", "value"))
  expect_s3_class(out$date, "Date")
  expect_type(out$value, "double")
  expect_equal(attr(out, "missing"), "bcb:9")
})

test_that("search manda q e source e devolve tibble com NA nos campos ausentes", {
  seen <- NULL
  mock <- function(req) {
    seen <<- req
    json_resp(list(data = list(
      list(qsid = "bcb:433", source = "bcb", label = "IPCA", unit = "% a.m."),
      list(qsid = "bcb:189", source = "bcb", label = "IGP-M")
    )))
  }
  out <- httr2::with_mocked_responses(
    mock, quantilica_search(client, "inflacao", source = "bcb")
  )
  expect_equal(path_of(seen), "/api/v2/search")
  expect_equal(query_of(seen)$q, "inflacao")
  expect_equal(query_of(seen)$source, "bcb")
  expect_equal(names(out), c("qsid", "source", "label", "unit"))
  expect_equal(out$qsid, c("bcb:433", "bcb:189"))
  expect_equal(out$unit, c("% a.m.", NA))
})

test_that("search sem source não leva o parâmetro e sem resultado vem vazio", {
  seen <- NULL
  mock <- function(req) {
    seen <<- req
    json_resp(list(data = list()))
  }
  out <- httr2::with_mocked_responses(mock, quantilica_search(client, "nada"))
  expect_null(query_of(seen)$source)
  expect_equal(nrow(out), 0L)
  expect_equal(names(out), c("qsid", "source", "label", "unit"))
})

test_that("releases manda source e since e devolve tibble", {
  seen <- NULL
  mock <- function(req) {
    seen <<- req
    json_resp(list(data = list(
      list(source = "bcb", dataset = "ipca", period = "2025-03",
           release_date = "2025-04-10T12:00:00Z")
    )))
  }
  out <- httr2::with_mocked_responses(
    mock, quantilica_releases(client, source = "bcb", since = "2025-01-01T00:00:00Z")
  )
  expect_equal(path_of(seen), "/api/v2/releases")
  expect_equal(query_of(seen)$source, "bcb")
  expect_equal(query_of(seen)$since, "2025-01-01T00:00:00Z")
  expect_equal(names(out), c("source", "dataset", "period", "release_date"))
  expect_equal(out$dataset, "ipca")
  expect_equal(out$release_date, "2025-04-10T12:00:00Z")
})

test_that("a meta de observations expõe meta$sdmx quando o servidor a traz", {
  mock <- function(req) {
    json_resp(list(
      data = list(list(date = "2025-03-01", value = 0.5)),
      meta = list(
        qsid = "cs:x/y",
        sdmx = list(
          concepts = list(FREQ = "M", OBS_VALUE = "valor"),
          structure = list(
            datastructure = list(url = "https://example.test/api/v2/sdmx/structure/datastructure/QUANTILICA/DSD_X__Y/1.0"),
            dataflow = list(url = "https://example.test/api/v2/sdmx/structure/dataflow/QUANTILICA/DF_X__Y__V/1.0")
          )
        )
      )
    ))
  }
  out <- httr2::with_mocked_responses(mock, quantilica_observations(client, "cs:x/y"))
  sdmx <- attr(out, "meta")$sdmx
  expect_equal(sdmx$concepts$FREQ, "M")
  expect_match(sdmx$structure$datastructure$url, "/sdmx/structure/datastructure/")
  expect_match(sdmx$structure$dataflow$url, "/sdmx/structure/dataflow/")
})

test_that("sem meta$sdmx (séries que não são de conjunto publicado) o atributo não o traz", {
  mock <- function(req) {
    json_resp(list(data = list(list(date = "2025-03-01", value = 0.5)),
                   meta = list(qsid = "bcb:1")))
  }
  out <- httr2::with_mocked_responses(mock, quantilica_observations(client, "bcb:1"))
  expect_null(attr(out, "meta")$sdmx)
})

sdmx_data_type <- "application/vnd.sdmx.data+json; version=2.1.0"
sdmx_structure_type <- "application/vnd.sdmx.structure+json; version=2.1.0"

test_that("format = 'sdmx-json' devolve a mensagem como lista aninhada, com o Accept SDMX", {
  seen <- NULL
  message <- list(
    meta = list(id = "IREF", schema = "https://json.sdmx.org/2.1/sdmx-json-data-schema.json"),
    data = list(
      dataSets = list(list(
        structure = 0L,
        series = list(`0:0` = list(observations = list(`0` = list(0.42), `1` = list(1.31))))
      )),
      structures = list(list(
        dimensions = list(series = list(list(id = "FREQ")),
                          observation = list(list(id = "TIME_PERIOD")))
      ))
    )
  )
  mock <- function(req) {
    seen <<- req
    typed_resp(message, sdmx_data_type, headers = list(ETag = "\"s1\""))
  }
  out <- httr2::with_mocked_responses(
    mock,
    quantilica_observations(client, "cs:x/y", start = "2025-01-01", format = "sdmx-json")
  )
  expect_equal(path_of(seen), "/api/v2/series/cs:x/y/observations")
  expect_equal(query_of(seen)$format, "sdmx-json")
  expect_equal(query_of(seen)$start, "2025-01-01")
  expect_null(query_of(seen)$cursor)
  expect_equal(header_of(seen, "Accept"), sdmx_data_type)
  expect_type(out, "list")
  expect_false(inherits(out, "data.frame"))
  expect_equal(out$meta$id, "IREF")
  # sem simplificar: as séries e as observações seguem como listas aninhadas
  expect_type(out$data$dataSets[[1]]$series[["0:0"]]$observations, "list")
  expect_equal(out$data$dataSets[[1]]$series[["0:0"]]$observations[["1"]][[1]], 1.31)
  expect_equal(out$data$structures[[1]]$dimensions$series[[1]]$id, "FREQ")
})

test_that("format inválido falha antes de qualquer requisição", {
  calls <- 0L
  mock <- function(req) {
    calls <<- calls + 1L
    json_resp(list())
  }
  expect_error(
    httr2::with_mocked_responses(
      mock, quantilica_observations(client, "bcb:1", format = "csv")
    ),
    "should be one of"
  )
  expect_equal(calls, 0L)
})

test_that("sdmx-json em série que não é de conjunto publicado vira condição tipada", {
  mock <- function(req) {
    json_resp(list(type = "https://docs.quantilica.com/problems/invalid-parameter",
                   title = "Parâmetro inválido", status = 400L, detail = "format",
                   parameter = "format"), status = 400L)
  }
  err <- tryCatch(
    httr2::with_mocked_responses(
      mock, quantilica_observations(client, "bcb:1", format = "sdmx-json")
    ),
    error = function(e) e
  )
  expect_s3_class(err, "quantilica_invalid_parameter")
  expect_equal(err$problem$parameter, "format")
})

test_that("structure monta o caminho SDMX REST, a query e o Accept, sem credencial", {
  seen <- NULL
  mock <- function(req) {
    seen <<- req
    typed_resp(list(meta = list(id = "IREF"),
                    data = list(dataStructures = list(list(id = "DSD_X__Y")))),
               sdmx_structure_type)
  }
  out <- httr2::with_mocked_responses(
    mock,
    quantilica_structure(client, "datastructure", id = "DSD_X__Y", version = "1.0",
                         references = c("children", "parents"), detail = "allstubs")
  )
  expect_equal(path_of(seen),
               "/api/v2/sdmx/structure/datastructure/QUANTILICA/DSD_X__Y/1.0")
  expect_equal(query_of(seen)$references, "children,parents")
  expect_equal(query_of(seen)$detail, "allstubs")
  expect_equal(header_of(seen, "Accept"), sdmx_structure_type)
  expect_null(header_of(seen, "Authorization"))
  expect_equal(out$data$dataStructures[[1]]$id, "DSD_X__Y")
})

test_that("structure aceita listagem do tipo, itens e agência NULL", {
  paths <- character()
  mock <- function(req) {
    paths <<- c(paths, path_of(req))
    typed_resp(list(data = list()), sdmx_structure_type)
  }
  httr2::with_mocked_responses(mock, {
    quantilica_structure(client, "codelist")
    quantilica_structure(client, "codelist", agency = NULL)
    quantilica_structure(client, "codelist", id = "CL_FREQ")
    quantilica_structure(client, "codelist", id = "CL_FREQ", version = "~", item = "M")
  })
  expect_equal(paths, c(
    "/api/v2/sdmx/structure/codelist/QUANTILICA",
    "/api/v2/sdmx/structure/codelist",
    "/api/v2/sdmx/structure/codelist/QUANTILICA/CL_FREQ",
    "/api/v2/sdmx/structure/codelist/QUANTILICA/CL_FREQ/~/M"
  ))
})

test_that("structure recusa segmentos fora de ordem ou malformados sem requisição", {
  calls <- 0L
  mock <- function(req) {
    calls <<- calls + 1L
    typed_resp(list(), sdmx_structure_type)
  }
  httr2::with_mocked_responses(mock, {
    expect_error(quantilica_structure(client, "codelist", version = "1.0"), "version")
    expect_error(quantilica_structure(client, "codelist", id = "A", item = "M"), "item")
    expect_error(quantilica_structure(client, "codelist", id = "A/B"), "id")
    expect_error(quantilica_structure(client, ""), "type")
  })
  expect_equal(calls, 0L)
})

test_that("structure com curinga sem resultado (204) devolve lista vazia", {
  mock <- function(req) httr2::response(status_code = 204L)
  out <- httr2::with_mocked_responses(mock, quantilica_structure(client, "dataflow", id = "*"))
  expect_identical(out, list())
})

test_that("structure de artefato inexistente é quantilica_not_found", {
  mock <- function(req) {
    json_resp(list(type = "https://docs.quantilica.com/problems/not-found",
                   title = "Artefato SDMX não encontrado", status = 404L, detail = "x"),
              status = 404L)
  }
  expect_error(
    httr2::with_mocked_responses(
      mock, quantilica_structure(client, "dataflow", id = "DF_NADA")
    ),
    class = "quantilica_not_found"
  )
})

test_that("o NAMESPACE do pacote instalado exporta exatamente a API pública", {
  skip_if_not(isNamespaceLoaded("quantilica"), "pacote não instalado (código lido por source())")
  expect_setequal(
    getNamespaceExports("quantilica"),
    c("quantilica_client", "quantilica_series", "quantilica_observations",
      "quantilica_revisions", "quantilica_batch", "quantilica_search",
      "quantilica_releases", "quantilica_structure", "quantilica_sdmx_data")
  )
})
