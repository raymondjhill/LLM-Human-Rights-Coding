# 02_build_candidate_catalog.R
#
# Builds the broad, metadata-only candidate catalog.
# No gender/topic relevance filter is used.

stopifnot(exists("ANALYSIS_DIR"))
if (!exists("BROAD_CONFIG_LOADED")) source(file.path(ANALYSIS_DIR, "00_config.R"))

required <- c("dplyr", "readr")
missing <- required[
  !vapply(required, requireNamespace, logical(1), quietly = TRUE)
]
if (length(missing) > 0) {
  stop("Install packages first: ", paste(missing, collapse = ", "))
}

suppressPackageStartupMessages({
  library(dplyr)
  library(readr)
})

META_DIR <- file.path(ANALYSIS_DIR, "data", "metadata")

ind_path <- file.path(
  META_DIR,
  "world_bank_indicators_all_sources.csv"
)
src_path <- file.path(
  META_DIR,
  "world_bank_sources.csv"
)

if (!file.exists(ind_path) || !file.exists(src_path)) {
  stop("Run 01_inventory_world_bank.R first.")
}

indicators <- read_csv(ind_path, show_col_types = FALSE)
sources <- read_csv(src_path, show_col_types = FALSE)

mode <- toupper(WB_SOURCE_MODE)

if (mode == "WDI") {
  selected_source_ids <- 2L
} else if (mode == "CUSTOM") {
  selected_source_ids <- as.integer(WB_CUSTOM_SOURCE_IDS)
} else if (mode == "ALL_DATA_SOURCES") {
  selected_source_ids <- sources |>
    filter(toupper(DataAvailability) == "Y") |>
    pull(SourceID) |>
    as.integer()
} else {
  stop(
    "WB_SOURCE_MODE must be WDI, CUSTOM, or ALL_DATA_SOURCES."
  )
}

catalog <- indicators |>
  filter(SourceID %in% selected_source_ids) |>
  mutate(
    CandidateID = paste0(SourceID, "__", SeriesCode),
    MetadataIncluded = TRUE,
    MetadataExclusionReason = ""
  )

if (
  length(EXCLUDE_NAME_REGEX) == 1 &&
  !is.na(EXCLUDE_NAME_REGEX) &&
  nzchar(EXCLUDE_NAME_REGEX)
) {
  hit <- grepl(
    EXCLUDE_NAME_REGEX,
    catalog$SeriesName,
    ignore.case = TRUE,
    perl = TRUE
  )
  catalog$MetadataIncluded[hit] <- FALSE
  catalog$MetadataExclusionReason[hit] <- "EXCLUDE_NAME_REGEX"
}

if (
  length(EXCLUDE_CODE_REGEX) == 1 &&
  !is.na(EXCLUDE_CODE_REGEX) &&
  nzchar(EXCLUDE_CODE_REGEX)
) {
  hit <- grepl(
    EXCLUDE_CODE_REGEX,
    catalog$SeriesCode,
    ignore.case = TRUE,
    perl = TRUE
  )
  catalog$MetadataIncluded[hit] <- FALSE
  catalog$MetadataExclusionReason[hit] <- "EXCLUDE_CODE_REGEX"
}

catalog <- catalog |>
  arrange(SourceID, SeriesCode)

write_csv(
  catalog,
  file.path(META_DIR, "broad_candidate_catalog_metadata.csv")
)

source_summary <- catalog |>
  group_by(SourceID, SourceName) |>
  summarise(
    Indicators = n(),
    MetadataIncluded = sum(MetadataIncluded),
    .groups = "drop"
  ) |>
  arrange(desc(MetadataIncluded), SourceID)

write_csv(
  source_summary,
  file.path(META_DIR, "broad_candidate_catalog_by_source.csv")
)

message("")
message("============================================================")
message("BROAD METADATA CANDIDATE CATALOG COMPLETE")
message("============================================================")
message("Mode: ", WB_SOURCE_MODE)
message("Candidates before optional regex exclusions: ", nrow(catalog))
message("Candidates retained: ", sum(catalog$MetadataIncluded))
print(source_summary)
message("")
message(
  "This is metadata screening only. Temporal coverage is calculated after ",
  "indicator values are ingested."
)
