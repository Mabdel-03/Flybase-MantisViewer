#!/usr/bin/env Rscript
suppressPackageStartupMessages(library(DESeq2))

args <- commandArgs(trailingOnly = TRUE)
if (length(args) < 4) stop("usage: deg.R counts.csv design.csv results.csv min_gene_total_count")
counts <- as.matrix(read.csv(args[[1]], row.names = 1, check.names = FALSE))
design <- as.matrix(read.csv(args[[2]], row.names = 1, check.names = FALSE))
design <- design[colnames(counts), , drop = FALSE]
if (qr(design)$rank < ncol(design)) stop("numeric design matrix is rank deficient")
col_data <- S4Vectors::DataFrame(row.names = colnames(counts))
dds <- DESeqDataSetFromMatrix(round(counts), col_data, design = design)
keep <- rowSums(counts(dds)) >= as.integer(args[[4]])
dds <- DESeq(dds[keep, ], quiet = TRUE)
if (!("variable" %in% resultsNames(dds))) stop("tested variable coefficient is unavailable")
result <- results(dds, name = "variable")
out <- as.data.frame(result)
out$gene <- rownames(out)
write.csv(out, args[[3]], row.names = FALSE)
