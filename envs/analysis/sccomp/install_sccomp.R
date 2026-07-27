#!/usr/bin/env Rscript
options(repos = c(CRAN = "https://cloud.r-project.org"))
remotes::install_github(
  "MangiolaLaboratory/sccomp@v1.7.12",
  dependencies = TRUE,
  upgrade = "never"
)
