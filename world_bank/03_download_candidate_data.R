# 03_download_candidate_data.R
#
# Downloads each metadata-retained indicator, ingests ONLY non-missing
# country-year values for START_YEARS minimum through END_YEAR into DuckDB,
# then removes the temporary ZIP unless KEEP_RAW_ZIPS=TRUE.
#
# This is deliberately resumable. World Bank download CSVs may contain a
# trailing blank header, so readr name repair is forced to unique names.
# Download-log timestamps are forced to character to avoid type drift on reruns.
# Successful CandidateIDs in
# data/metadata/download_status.csv are skipped on rerun.

stopifnot(exists("ANALYSIS_DIR"))
if (!exists("BROAD_CONFIG_LOADED")) source(file.path(ANALYSIS_DIR, "00_config.R"))

required <- c(
  "curl", "readr", "dplyr", "tidyr", "DBI", "duckdb"
)
missing <- required[
  !vapply(required, requireNamespace, logical(1), quietly = TRUE)
]
if (length(missing) > 0) {
  stop("Install packages first: ", paste(missing, collapse = ", "))
}

suppressPackageStartupMessages({
  library(curl)
  library(readr)
  library(dplyr)
  library(tidyr)
  library(DBI)
  library(duckdb)
})

META_DIR <- file.path(ANALYSIS_DIR, "data", "metadata")
RAW_DIR <- file.path(ANALYSIS_DIR, "data", "raw_indicator_zips")
dir.create(META_DIR, recursive = TRUE, showWarnings = FALSE)
if (KEEP_RAW_ZIPS) {
  dir.create(RAW_DIR, recursive = TRUE, showWarnings = FALSE)
}

catalog_path <- file.path(
  META_DIR,
  "broad_candidate_catalog_metadata.csv"
)
countries_path <- file.path(
  META_DIR,
  "world_bank_countries.csv"
)

if (!file.exists(catalog_path) || !file.exists(countries_path)) {
  stop(
    "Missing Phase 1 metadata files. Run inventory and candidate catalog first."
  )
}

catalog <- read_csv(catalog_path, show_col_types = FALSE) |>
  filter(MetadataIncluded)

countries <- read_csv(countries_path, show_col_types = FALSE)

real_country_codes <- countries |>
  filter(!IsAggregate) |>
  pull(CountryCode) |>
  unique()

if (is.finite(DOWNLOAD_LIMIT)) {
  catalog <- head(catalog, as.integer(DOWNLOAD_LIMIT))
}

db_path <- file.path(ANALYSIS_DIR, DUCKDB_FILE)
con <- dbConnect(duckdb(), dbdir = db_path)

dbExecute(
  con,
  "
  CREATE TABLE IF NOT EXISTS wb_data (
    CandidateID VARCHAR,
    SourceID INTEGER,
    SeriesCode VARCHAR,
    CountryCode VARCHAR,
    year INTEGER,
    value DOUBLE
  )
  "
)

dbExecute(
  con,
  "
  CREATE INDEX IF NOT EXISTS idx_wb_candidate
  ON wb_data(CandidateID)
  "
)

dbExecute(
  con,
  "
  CREATE INDEX IF NOT EXISTS idx_wb_country_year
  ON wb_data(CountryCode, year)
  "
)

log_path <- file.path(ANALYSIS_DIR, DOWNLOAD_LOG_FILE)

if (file.exists(log_path)) {
  log_df <- read_csv(
    log_path,
    show_col_types = FALSE,
    col_types = cols(
      .default = col_guess(),
      Timestamp = col_character()
    )
  )
  if ("Timestamp" %in% names(log_df)) {
    log_df$Timestamp <- as.character(log_df$Timestamp)
  }
} else {
  log_df <- data.frame(
    CandidateID = character(),
    SourceID = integer(),
    SeriesCode = character(),
    SeriesName = character(),
    Status = character(),
    RowsStored = integer(),
    CountriesStored = integer(),
    FirstYearStored = integer(),
    LastYearStored = integer(),
    ErrorMessage = character(),
    Timestamp = character(),
    stringsAsFactors = FALSE
  )
}

already_ok <- unique(
  log_df$CandidateID[toupper(log_df$Status) == "OK"]
)

if (RETRY_PREVIOUS_ERRORS) {
  todo <- catalog |>
    filter(!CandidateID %in% already_ok)
} else {
  already_any <- unique(log_df$CandidateID)
  todo <- catalog |>
    filter(!CandidateID %in% already_any)
}

append_log <- function(row) {
  current <- if (file.exists(log_path)) {
    read_csv(
      log_path,
      show_col_types = FALSE,
      col_types = cols(
        .default = col_guess(),
        Timestamp = col_character()
      )
    )
  } else {
    log_df[0, ]
  }

  if ("Timestamp" %in% names(current)) {
    current$Timestamp <- as.character(current$Timestamp)
  }
  row$Timestamp <- as.character(row$Timestamp)

  current <- current |>
    filter(CandidateID != row$CandidateID)

  current <- bind_rows(current, row)
  write_csv(current, log_path)
}

read_indicator_zip <- function(zip_path, candidate) {
  listing <- unzip(zip_path, list = TRUE)

  data_name <- listing$Name[
    grepl("(^|/)API_", listing$Name) &
      !grepl("Metadata_", listing$Name)
  ]

  if (length(data_name) == 0) {
    stop("No API_ data CSV was found in downloaded ZIP.")
  }

  exdir <- tempfile("wb_unzip_")
  dir.create(exdir, recursive = TRUE)
  on.exit(unlink(exdir, recursive = TRUE, force = TRUE), add = TRUE)

  unzip(zip_path, files = data_name[1], exdir = exdir)
  data_file <- file.path(exdir, data_name[1])

  wide <- read_csv(
    data_file,
    skip = 4,
    show_col_types = FALSE,
    progress = FALSE,
    name_repair = "unique"
  )

  required_cols <- c(
    "Country Name",
    "Country Code",
    "Indicator Name",
    "Indicator Code"
  )
  if (!all(required_cols %in% names(wide))) {
    stop(
      "Downloaded data CSV did not have the expected World Bank columns."
    )
  }

  year_names <- intersect(
    as.character(min(START_YEARS):END_YEAR),
    names(wide)
  )

  if (length(year_names) == 0) {
    return(data.frame())
  }

  long <- wide |>
    filter(`Country Code` %in% real_country_codes) |>
    select(`Country Code`, all_of(year_names)) |>
    pivot_longer(
      cols = all_of(year_names),
      names_to = "year",
      values_to = "value"
    ) |>
    transmute(
      CandidateID = candidate$CandidateID,
      SourceID = as.integer(candidate$SourceID),
      SeriesCode = candidate$SeriesCode,
      CountryCode = `Country Code`,
      year = as.integer(year),
      value = suppressWarnings(as.numeric(value))
    ) |>
    filter(!is.na(value))

  long
}

message("")
message("============================================================")
message("WORLD BANK BROAD DOWNLOAD / DUCKDB INGEST")
message("============================================================")
message("Candidates in this run: ", nrow(todo))
message("Database: ", db_path)
message(
  "Stored years: ", min(START_YEARS), "-", END_YEAR,
  "; only non-missing real-country observations are stored."
)

for (i in seq_len(nrow(todo))) {
  candidate <- todo[i, ]

  message(
    sprintf(
      "[%d/%d] %s | %s",
      i, nrow(todo), candidate$SeriesCode, candidate$SeriesName
    )
  )

  zip_name <- paste0(
    gsub("[^A-Za-z0-9_.-]", "_", candidate$CandidateID),
    ".zip"
  )

  zip_path <- if (KEEP_RAW_ZIPS) {
    file.path(RAW_DIR, zip_name)
  } else {
    tempfile(fileext = ".zip")
  }

  url <- paste0(
    WB_API_BASE,
    "/en/indicator/",
    utils::URLencode(candidate$SeriesCode, reserved = TRUE),
    "?source=",
    candidate$SourceID,
    "&downloadformat=csv"
  )

  success <- FALSE
  last_error <- ""

  for (attempt in seq_len(DOWNLOAD_RETRIES)) {
    try_result <- tryCatch(
      {
        curl_download(
          url,
          zip_path,
          quiet = TRUE,
          mode = "wb"
        )

        long <- read_indicator_zip(zip_path, candidate)

        # Replace this candidate atomically enough for a resumable local run.
        dbExecute(
          con,
          "DELETE FROM wb_data WHERE CandidateID = ?",
          params = list(candidate$CandidateID)
        )

        if (nrow(long) > 0) {
          dbWriteTable(
            con,
            "wb_data",
            long,
            append = TRUE
          )
        }

        log_row <- data.frame(
          CandidateID = candidate$CandidateID,
          SourceID = as.integer(candidate$SourceID),
          SeriesCode = candidate$SeriesCode,
          SeriesName = candidate$SeriesName,
          Status = "OK",
          RowsStored = nrow(long),
          CountriesStored = if (nrow(long) > 0) {
            dplyr::n_distinct(long$CountryCode)
          } else 0L,
          FirstYearStored = if (nrow(long) > 0) {
            min(long$year)
          } else NA_integer_,
          LastYearStored = if (nrow(long) > 0) {
            max(long$year)
          } else NA_integer_,
          ErrorMessage = "",
          Timestamp = format(Sys.time(), "%Y-%m-%d %H:%M:%S"),
          stringsAsFactors = FALSE
        )

        append_log(log_row)
        success <- TRUE
        TRUE
      },
      error = function(e) {
        last_error <<- conditionMessage(e)
        FALSE
      }
    )

    if (isTRUE(try_result) && success) break

    message(
      "  attempt ", attempt, " failed: ", last_error
    )
    Sys.sleep(min(5, attempt))
  }

  if (!success) {
    log_row <- data.frame(
      CandidateID = candidate$CandidateID,
      SourceID = as.integer(candidate$SourceID),
      SeriesCode = candidate$SeriesCode,
      SeriesName = candidate$SeriesName,
      Status = "ERROR",
      RowsStored = 0L,
      CountriesStored = 0L,
      FirstYearStored = NA_integer_,
      LastYearStored = NA_integer_,
      ErrorMessage = last_error,
      Timestamp = format(Sys.time(), "%Y-%m-%d %H:%M:%S"),
      stringsAsFactors = FALSE
    )
    append_log(log_row)
  }

  if (!KEEP_RAW_ZIPS && file.exists(zip_path)) {
    unlink(zip_path, force = TRUE)
  }

  if (API_PAUSE_SECONDS > 0) {
    Sys.sleep(API_PAUSE_SECONDS)
  }
}

dbDisconnect(con, shutdown = TRUE)

message("")
message("Download/ingest pass complete.")
message("Safe to rerun: successful indicators will be skipped.")
