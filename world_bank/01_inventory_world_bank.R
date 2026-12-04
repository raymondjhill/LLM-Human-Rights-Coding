# 01_inventory_world_bank.R
#
# PHASE 1 ONLY: metadata inventory. This does NOT download indicator values.
#
# Creates:
#   data/metadata/world_bank_sources.csv
#   data/metadata/world_bank_indicators_all_sources.csv
#   data/metadata/world_bank_countries.csv
#   data/metadata/world_bank_inventory_summary.csv

stopifnot(exists("ANALYSIS_DIR"))
if (!exists("BROAD_CONFIG_LOADED")) source(file.path(ANALYSIS_DIR, "00_config.R"))

required <- c("httr2", "jsonlite", "dplyr", "readr")
missing <- required[
  !vapply(required, requireNamespace, logical(1), quietly = TRUE)
]
if (length(missing) > 0) {
  stop("Install packages first: ", paste(missing, collapse = ", "))
}

suppressPackageStartupMessages({
  library(httr2)
  library(jsonlite)
  library(dplyr)
  library(readr)
})

META_DIR <- file.path(ANALYSIS_DIR, "data", "metadata")
dir.create(META_DIR, recursive = TRUE, showWarnings = FALSE)

wb_get_page <- function(path, page = 1L, per_page = 1000L) {
  url <- paste0(WB_API_BASE, path)
  resp <- request(url) |>
    req_url_query(
      format = "json",
      page = page,
      per_page = per_page
    ) |>
    req_retry(max_tries = DOWNLOAD_RETRIES) |>
    req_timeout(120) |>
    req_perform()

  payload <- resp_body_json(resp, simplifyVector = FALSE)

  if (is.null(payload) || length(payload) < 2) {
    stop("Unexpected World Bank API response for: ", url)
  }

  list(meta = payload[[1]], rows = payload[[2]])
}

wb_get_all <- function(path, per_page = 1000L) {
  first <- wb_get_page(path, 1L, per_page)

  pages <- suppressWarnings(as.integer(first$meta$pages))
  if (!is.finite(pages) || pages < 1) pages <- 1L

  rows <- first$rows

  if (pages > 1L) {
    for (p in 2:pages) {
      message("  page ", p, "/", pages)
      nxt <- wb_get_page(path, p, per_page)
      rows <- c(rows, nxt$rows)
    }
  }

  rows
}

collapse_topics <- function(x, field = c("id", "value")) {
  field <- match.arg(field)
  if (is.null(x) || length(x) == 0) return("")
  vals <- vapply(
    x,
    function(z) {
      v <- z[[field]]
      if (is.null(v)) "" else as.character(v)
    },
    character(1)
  )
  paste(unique(vals[nzchar(vals)]), collapse = "; ")
}

message("Downloading World Bank source metadata...")
source_rows <- wb_get_all("/sources", per_page = 500L)

sources <- bind_rows(lapply(source_rows, function(x) {
  data.frame(
    SourceID = as.integer(x$id),
    SourceName = ifelse(is.null(x$name), "", as.character(x$name)),
    Description = ifelse(is.null(x$description), "", as.character(x$description)),
    URL = ifelse(is.null(x$url), "", as.character(x$url)),
    DataAvailability = ifelse(
      is.null(x$dataavailability), "", as.character(x$dataavailability)
    ),
    MetadataAvailability = ifelse(
      is.null(x$metadataavailability), "", as.character(x$metadataavailability)
    ),
    LastUpdated = ifelse(
      is.null(x$lastupdated), "", as.character(x$lastupdated)
    ),
    stringsAsFactors = FALSE
  )
})) |>
  arrange(SourceID)

write_csv(
  sources,
  file.path(META_DIR, "world_bank_sources.csv")
)

message("Downloading complete World Bank indicator metadata inventory...")
indicator_rows <- wb_get_all("/indicator", per_page = 2000L)

indicators <- bind_rows(lapply(indicator_rows, function(x) {
  src <- x$source
  topics <- x$topics

  data.frame(
    SeriesCode = ifelse(is.null(x$id), "", as.character(x$id)),
    SeriesName = ifelse(is.null(x$name), "", as.character(x$name)),
    Unit = ifelse(is.null(x$unit), "", as.character(x$unit)),
    SourceID = ifelse(
      is.null(src) || is.null(src$id), NA_integer_, as.integer(src$id)
    ),
    SourceName = ifelse(
      is.null(src) || is.null(src$value), "", as.character(src$value)
    ),
    SourceNote = ifelse(
      is.null(x$sourceNote), "", as.character(x$sourceNote)
    ),
    SourceOrganization = ifelse(
      is.null(x$sourceOrganization), "", as.character(x$sourceOrganization)
    ),
    TopicIDs = collapse_topics(topics, "id"),
    TopicNames = collapse_topics(topics, "value"),
    stringsAsFactors = FALSE
  )
})) |>
  filter(nzchar(SeriesCode), nzchar(SeriesName)) |>
  mutate(
    CandidateID = paste0(SourceID, "__", SeriesCode)
  ) |>
  distinct(CandidateID, .keep_all = TRUE) |>
  arrange(SourceID, SeriesCode)

write_csv(
  indicators,
  file.path(META_DIR, "world_bank_indicators_all_sources.csv")
)

message("Downloading World Bank country/economy metadata...")
country_rows <- wb_get_all("/country", per_page = 1000L)

countries <- bind_rows(lapply(country_rows, function(x) {
  region <- x$region
  admin <- x$adminregion
  income <- x$incomeLevel
  lending <- x$lendingType

  region_id <- ifelse(
    is.null(region) || is.null(region$id), "", as.character(region$id)
  )

  data.frame(
    CountryCode = ifelse(is.null(x$id), "", as.character(x$id)),
    ISO2Code = ifelse(is.null(x$iso2Code), "", as.character(x$iso2Code)),
    CountryName = ifelse(is.null(x$name), "", as.character(x$name)),
    RegionID = region_id,
    RegionName = ifelse(
      is.null(region) || is.null(region$value), "", as.character(region$value)
    ),
    AdminRegionID = ifelse(
      is.null(admin) || is.null(admin$id), "", as.character(admin$id)
    ),
    AdminRegionName = ifelse(
      is.null(admin) || is.null(admin$value), "", as.character(admin$value)
    ),
    IncomeLevelID = ifelse(
      is.null(income) || is.null(income$id), "", as.character(income$id)
    ),
    IncomeLevelName = ifelse(
      is.null(income) || is.null(income$value), "", as.character(income$value)
    ),
    LendingTypeID = ifelse(
      is.null(lending) || is.null(lending$id), "", as.character(lending$id)
    ),
    LendingTypeName = ifelse(
      is.null(lending) || is.null(lending$value), "", as.character(lending$value)
    ),
    CapitalCity = ifelse(
      is.null(x$capitalCity), "", as.character(x$capitalCity)
    ),
    Longitude = suppressWarnings(as.numeric(
      ifelse(is.null(x$longitude), NA, x$longitude)
    )),
    Latitude = suppressWarnings(as.numeric(
      ifelse(is.null(x$latitude), NA, x$latitude)
    )),
    IsAggregate = !nzchar(region_id),
    stringsAsFactors = FALSE
  )
})) |>
  distinct(CountryCode, .keep_all = TRUE) |>
  arrange(IsAggregate, CountryName)

write_csv(
  countries,
  file.path(META_DIR, "world_bank_countries.csv")
)

inventory_summary <- data.frame(
  Metric = c(
    "World Bank API sources",
    "Sources with data availability = Y",
    "Unique source-specific indicators",
    "Unique indicator codes ignoring source",
    "WDI (Source 2) indicators",
    "Real countries/economies in country metadata",
    "Aggregate/regional entries in country metadata"
  ),
  Value = c(
    nrow(sources),
    sum(toupper(sources$DataAvailability) == "Y", na.rm = TRUE),
    nrow(indicators),
    n_distinct(indicators$SeriesCode),
    sum(indicators$SourceID == 2L, na.rm = TRUE),
    sum(!countries$IsAggregate),
    sum(countries$IsAggregate)
  ),
  stringsAsFactors = FALSE
)

write_csv(
  inventory_summary,
  file.path(META_DIR, "world_bank_inventory_summary.csv")
)

message("")
message("============================================================")
message("WORLD BANK METADATA INVENTORY COMPLETE")
message("============================================================")
print(inventory_summary)
message("")
message("No indicator values were downloaded.")
message("Next: run 02_build_candidate_catalog.R or RUN_02_DOWNLOAD_AND_SCREEN.R.")
