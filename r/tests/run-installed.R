# Roda a suíte testthat contra o pacote INSTALADO (exercita o NAMESPACE).
#
# Uso (a biblioteca com o pacote e as dependências vem de R_LIBS):
#   R CMD INSTALL --library=<lib> r
#   R_LIBS=<lib> Rscript r/tests/run-installed.R
#
# Sai com status 2 se faltar dependência (nunca "passa" sem rodar), 1 se algum teste
# falhar, der erro ou for pulado (pulo = teste que não rodou), 0 se tudo passou.
needed <- c("quantilica", "httr2", "jsonlite", "tibble", "purrr", "testthat", "webfakes")
missing_pkgs <- needed[!vapply(needed, requireNamespace, logical(1), quietly = TRUE)]
if (length(missing_pkgs) > 0L) {
  cat("Pacotes ausentes:", paste(missing_pkgs, collapse = ", "), "\n")
  quit(status = 2L)
}

args <- commandArgs(trailingOnly = FALSE)
file_arg <- sub("^--file=", "", args[grepl("^--file=", args)])
if (length(file_arg) != 1L) {
  # O R CMD check executa os .R de tests/ por entrada padrão (sem --file=) e a
  # suíte já roda pelo tests/testthat.R; aqui não há caminho do script.
  quit(status = 0L)
}
here <- dirname(normalizePath(file_arg))
res <- as.data.frame(testthat::test_dir(
  file.path(here, "testthat"),
  package = "quantilica", load_package = "installed",
  reporter = "summary", stop_on_failure = FALSE
))
cat(sprintf("\nBlocos: %d | expectativas: %d | falhas: %d | erros: %d | pulados: %d\n",
            nrow(res), sum(res$nb), sum(res$failed), sum(res$error),
            sum(res$skipped)))
bad <- sum(res$failed) + sum(res$error) + sum(res$skipped)
quit(status = if (bad > 0L || nrow(res) == 0L) 1L else 0L)
