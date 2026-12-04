# 05_screen_global_coverage.R
#
# Applies the same <=70% global missingness rule to the BROAD World Bank
# candidate universe for all four temporal windows.
#
# IMPORTANT FIX:
# DuckDB connection lifetime is function-scoped. This avoids top-level
# on.exit() behavior when the script is called via source().

stopifnot(exists("ANALYSIS_DIR"))
if (!exists("BROAD_CONFIG_LOADED")) {
  source(file.path(ANALYSIS_DIR, "00_config.R"))
}

required <- c("DBI", "duckdb", "dplyr", "tidyr", "readr")
missing <- required[
  !vapply(required, requireNamespace, logical(1), quietly = TRUE)
]
if (length(missing) > 0) {
  stop("Install packages first: ", paste(missing, collapse = ", "))
}

suppressPackageStartupMessages({
  library(DBI)
  library(duckdb)
  library(dplyr)
  library(tidyr)
  library(readr)
})

META_DIR <- file.path(ANALYSIS_DIR, "data", "metadata")
catalog_path <- file.path(
  META_DIR,
  "broad_candidate_catalog_metadata.csv"
)
rights_path <- file.path(
  ANALYSIS_DIR,
  "data",
  "cirights_15_outcomes_long.rds"
)
db_path <- file.path(ANALYSIS_DIR, DUCKDB_FILE)

if (
  !file.exists(catalog_path) ||
  !file.exists(rights_path) ||
  !file.exists(db_path)
) {
  stop(
    "Need candidate metadata, prepared CIRIGHTS, and downloaded DuckDB first."
  )
}

run_global_coverage_screen <- function() {

  catalog <- read_csv(
    catalog_path,
    show_col_types = FALSE
  ) |>
    filter(MetadataIncluded)

  rights <- readRDS(rights_path)

  matched_codes <- sort(unique(rights$WBCode))
  matched_codes <- matched_codes[
    !is.na(matched_codes) & nzchar(matched_codes)
  ]
  n_countries <- length(matched_codes)

  if (n_countries == 0) {
    stop("No matched World Bank country codes found in prepared CIRIGHTS data.")
  }

  con <- dbConnect(
    duckdb(),
    dbdir = db_path,
    read_only = TRUE
  )

  on.exit(
    try(
      dbDisconnect(con, shutdown = TRUE),
      silent = TRUE
    ),
    add = TRUE
  )

  # Verify that the expected DuckDB table is present before screening.
  tables <- dbListTables(con)

  if (!"wb_data" %in% tables) {
    stop(
      "DuckDB opened successfully, but table 'wb_data' was not found."
    )
  }

  db_rows <- dbGetQuery(
    con,
    "SELECT COUNT(*) AS n FROM wb_data"
  )$n[[1]]

  db_candidates <- dbGetQuery(
    con,
    "SELECT COUNT(DISTINCT CandidateID) AS n FROM wb_data"
  )$n[[1]]

  message("")
  message("DuckDB connection: PASS")
  message(
    "Stored non-missing country-year observations: ",
    format(db_rows, big.mark = ",")
  )
  message(
    "CandidateIDs with at least one stored observation: ",
    format(db_candidates, big.mark = ",")
  )
  message(
    "Matched CIRIGHTS / World Bank country codes used for screening: ",
    n_countries
  )

  codes_sql <- paste(
    DBI::dbQuoteString(con, matched_codes),
    collapse = ","
  )

  all_parts <- list()

  for (sy in START_YEARS) {

    message("")
    message(
      "Screening global coverage: ",
      sy,
      "-",
      END_YEAR
    )

    total_slots <- n_countries * (END_YEAR - sy + 1L)

    q <- paste0(
      "
      SELECT
        CandidateID,
        COUNT(*) AS ObservedCountryYears
      FROM wb_data
      WHERE CountryCode IN (", codes_sql, ")
        AND year BETWEEN ", sy, " AND ", END_YEAR, "
      GROUP BY CandidateID
      "
    )

    observed <- dbGetQuery(con, q)

    coverage <- catalog |>
      select(
        CandidateID,
        SourceID,
        SourceName,
        SeriesCode,
        SeriesName,
        Unit,
        TopicNames
      ) |>
      left_join(
        observed,
        by = "CandidateID"
      ) |>
      mutate(
        ObservedCountryYears = ifelse(
          is.na(ObservedCountryYears),
          0L,
          ObservedCountryYears
        ),
        TotalPossibleCountryYears = total_slots,
        MissingPct = 100 * (
          1 -
            ObservedCountryYears /
              TotalPossibleCountryYears
        ),
        GloballyEligible = (
          MissingPct <= MAX_GLOBAL_MISSING_PCT
        ),
        StartYear = sy,
        EndYear = END_YEAR
      ) |>
      arrange(
        MissingPct,
        SeriesName
      )

    write_csv(
      coverage,
      file.path(
        META_DIR,
        paste0(
          "broad_predictor_coverage_",
          sy,
          "_",
          END_YEAR,
          ".csv"
        )
      )
    )

    all_parts[[as.character(sy)]] <- coverage

    message(
      "  eligible: ",
      sum(coverage$GloballyEligible),
      " / ",
      nrow(coverage)
    )
  }

  all_coverage <- bind_rows(all_parts)

  write_csv(
    all_coverage,
    file.path(
      META_DIR,
      "broad_predictor_coverage_all_windows.csv"
    )
  )

  summary <- all_coverage |>
    group_by(
      StartYear,
      EndYear
    ) |>
    summarise(
      CandidateVariables = n(),
      GloballyEligible = sum(GloballyEligible),
      MedianMissingPct = median(MissingPct),
      .groups = "drop"
    )

  write_csv(
    summary,
    file.path(
      META_DIR,
      "broad_predictor_coverage_summary.csv"
    )
  )

  message("")
  message("============================================================")
  message("BROAD GLOBAL COVERAGE SCREEN COMPLETE")
  message("============================================================")
  print(summary)

  invisible(summary)
}

broad_coverage_summary <- run_global_coverage_screen()
