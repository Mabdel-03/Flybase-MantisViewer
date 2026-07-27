#!/usr/bin/env Rscript
suppressPackageStartupMessages({library(sccomp); library(dplyr); library(readr)})

args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 4) stop("usage: sccomp.R data.csv results.csv test_variability mcmc_seed")
data <- read_csv(args[[1]], show_col_types = FALSE)
terms <- grep("^(variable|term_)", colnames(data), value = TRUE)
rhs <- paste(terms, collapse = " + ")
formula_comp <- as.formula(paste("~", rhs))
formula_var <- if (tolower(args[[3]]) == "true") ~ variable else ~ 1
cores <- as.integer(Sys.getenv("SLURM_CPUS_PER_TASK", unset = "1"))
fit <- data |>
  sccomp_estimate(
    formula_composition = formula_comp,
    formula_variability = formula_var,
    .sample = sample, .cell_group = cell_group, .count = count,
    bimodal_mean_variability_association = TRUE,
    cores = cores, mcmc_seed = as.integer(args[[4]]), verbose = FALSE
  ) |>
  sccomp_remove_outliers(cores = cores, verbose = FALSE) |>
  sccomp_test()
out <- as_tibble(fit)
if ("parameter" %in% colnames(out)) out <- out |> filter(parameter == "variable")
else if ("factor" %in% colnames(out)) out <- out |> filter(factor == "variable")
else stop("sccomp result has no parameter/factor column")
write_csv(out, args[[2]])
