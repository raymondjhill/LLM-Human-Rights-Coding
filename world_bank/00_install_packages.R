# 00_install_packages.R
#
# Tested target environment:
#   R 4.4.3 on 64-bit Windows (ucrt)
#
# R >= 4.2.0 is required because the current CRAN duckdb package requires it.
# On Windows, install.packages() will normally use CRAN binaries, so Rtools is
# not expected to be necessary for these packages when binaries are available.

if (getRversion() < "4.2.0") {
  stop(
    "This project requires R >= 4.2.0. Detected: ",
    R.version.string
  )
}

options(
  repos = c(CRAN = "https://cloud.r-project.org")
)

required <- c(
  "httr2",
  "jsonlite",
  "curl",
  "readr",
  "readxl",
  "dplyr",
  "tidyr",
  "stringr",
  "DBI",
  "duckdb",
  "glmnet",
  "openxlsx"
)

missing <- required[
  !vapply(required, requireNamespace, logical(1), quietly = TRUE)
]

message("R version: ", R.version.string)
message("Platform: ", R.version$platform)

if (length(missing) == 0) {
  message("All required packages are already installed.")
} else {
  message("Installing: ", paste(missing, collapse = ", "))
  install.packages(
    missing,
    repos = getOption("repos")
  )
}

still_missing <- required[
  !vapply(required, requireNamespace, logical(1), quietly = TRUE)
]

if (length(still_missing) > 0) {
  stop(
    "These packages are still missing after installation: ",
    paste(still_missing, collapse = ", "),
    "\nIf Windows attempted a source installation, update R/RStudio first ",
    "and rerun this script before installing Rtools."
  )
}

message("")
message("Package installation check passed.")
message(
  "See README.md for the required inputs and run sequence."
)
