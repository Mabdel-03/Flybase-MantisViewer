#!/usr/bin/env Rscript
suppressPackageStartupMessages({
  library(scDblFinder)
  library(zellkonverter)
  library(jsonlite)
})

args <- commandArgs(trailingOnly = TRUE)
value_after <- function(flag, default = NULL) {
  hit <- match(flag, args)
  if (is.na(hit) || hit == length(args)) return(default)
  args[[hit + 1]]
}

input <- value_after("--input")
output <- value_after("--output")
seed <- as.integer(value_after("--seed", "123"))
expected <- value_after("--expected-doublet-rate")
if (is.null(input) || is.null(output)) stop("--input and --output are required")

set.seed(seed)
sce <- readH5AD(input, use_hdf5 = TRUE)
if (!is.null(expected) && expected != "auto") {
  sce <- scDblFinder(sce, dbr = as.numeric(expected))
} else {
  sce <- scDblFinder(sce)
}

barcodes <- colnames(sce)
scores <- setNames(as.numeric(colData(sce)$scDblFinder.score), barcodes)
calls <- setNames(as.character(colData(sce)$scDblFinder.class), barcodes)
write_json(list(scores = scores, calls = calls), output, auto_unbox = TRUE, digits = NA)
