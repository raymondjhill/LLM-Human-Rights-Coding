# 04_prepare_cirights.R
#
# Prepares the same 15 CIRIGHTS outcomes as the restricted analysis and creates
# a transparent CIRIGHTS -> World Bank country crosswalk from current metadata.

stopifnot(exists("ANALYSIS_DIR"))
if (!exists("BROAD_CONFIG_LOADED")) source(file.path(ANALYSIS_DIR, "00_config.R"))

required <- c("readxl", "dplyr", "tidyr", "readr", "stringr")
missing <- required[
  !vapply(required, requireNamespace, logical(1), quietly = TRUE)
]
if (length(missing) > 0) {
  stop("Install packages first: ", paste(missing, collapse = ", "))
}

suppressPackageStartupMessages({
  library(readxl)
  library(dplyr)
  library(tidyr)
  library(readr)
  library(stringr)
})

META_DIR <- file.path(ANALYSIS_DIR, "data", "metadata")
cirights_path <- file.path(ANALYSIS_DIR, CIRIGHTS_FILE)
countries_path <- file.path(META_DIR, "world_bank_countries.csv")

if (!file.exists(cirights_path)) {
  stop("CIRIGHTS workbook missing: ", cirights_path)
}
if (!file.exists(countries_path)) {
  stop("World Bank country metadata missing. Run Phase 1 inventory first.")
}

outcome_map <- data.frame(
  Outcome = c(
    "DISAP", "KILL", "POLPRIS", "TORT", "ASSN", "WORKER", "SPEECH",
    "FORMOV_H", "DOMMOV_H", "RELFRE_H", "ELECSD", "WECON", "WOPOL",
    "WOSOC", "INJUD"
  ),
  CIRIGHTSColumn = c(
    "Disappearances",
    "Extrajudicial Killings",
    "Political Imprisonment",
    "Torture",
    "Freedom of Assembly and Association",
    "Worker Rights Practice Index",
    "Freedom of Speech",
    "Freedom of Foreign Movement",
    "Freedom of Domestic Movement",
    "Religious Freedom",
    "Electoral Self-determination",
    "Women's Economic Rights",
    "Women's Political Rights",
    "Women's Social Rights",
    "Judicial Independence"
  ),
  stringsAsFactors = FALSE
)

normalize_name <- function(x) {
  x <- iconv(x, from = "", to = "ASCII//TRANSLIT")
  x <- tolower(x)
  x <- gsub("&", " and ", x, fixed = TRUE)
  x <- gsub("[^a-z0-9]+", " ", x)
  trimws(gsub("\\s+", " ", x))
}

# Explicit historically/current-name mappings. These are reviewed mappings,
# not fuzzy matches.
explicit_wb_name <- c(
  "Burma (Myanmar)" = "Myanmar",
  "Burma" = "Myanmar",
  "Côte d’Ivoire" = "Cote d'Ivoire",
  "Cote d'Ivoire" = "Cote d'Ivoire",
  "East Timor (Timor Leste)" = "Timor-Leste",
  "East Timor (Timor-Leste)" = "Timor-Leste",
  "East Timor" = "Timor-Leste",
  "Eswatini" = "Eswatini",
  "Swaziland" = "Eswatini",
  "Korea, Democratic People's Republic of (North Korea)" =
    "Korea, Dem. People's Rep.",
  "North Korea" = "Korea, Dem. People's Rep.",
  "Korea, Republic of (South Korea)" = "Korea, Rep.",
  "South Korea" = "Korea, Rep.",
  "Slovak Republic/ Slovakia" = "Slovak Republic",
  "Slovak Republic" = "Slovak Republic",
  "Bahamas" = "Bahamas, The",
  "Gambia" = "Gambia, The",
  "Egypt" = "Egypt, Arab Rep.",
  "Iran" = "Iran, Islamic Rep.",
  "Kyrgyzstan" = "Kyrgyz Republic",
  "Laos" = "Lao PDR",
  "Russia" = "Russian Federation",
  "Syria" = "Syrian Arab Republic",
  "Venezuela" = "Venezuela, RB",
  "Yemen" = "Yemen, Rep.",
  "Bosnia Herzegovenia" = "Bosnia and Herzegovina",
  "Brunei" = "Brunei Darussalam",
  "Cape Verde" = "Cabo Verde",
  "Congo, Democratic Republic of" = "Congo, Dem. Rep.",
  "Congo, Republic of" = "Congo, Rep.",
  "Czech Republic" = "Czechia",
  "Macedonia" = "North Macedonia",
  "Micronesia, Federated States of" = "Micronesia, Fed. Sts.",
  "Nauru" = "Naoero",
  "Saint Kitts and Nevis" = "St. Kitts and Nevis",
  "Saint Lucia" = "St. Lucia",
  "Saint Vincent and the Grenadines" = "St. Vincent and the Grenadines",
  "Somalia" = "Somalia, Fed. Rep.",
  "Turkey" = "Turkiye",
  "United States of America" = "United States",
  "Vietnam" = "Viet Nam"
)

countries <- read_csv(countries_path, show_col_types = FALSE) |>
  filter(!IsAggregate) |>
  mutate(NormalizedWBName = normalize_name(CountryName))

ciri_raw <- read_excel(cirights_path)
required_cols <- c("country", "year", outcome_map$CIRIGHTSColumn)
missing_cols <- setdiff(required_cols, names(ciri_raw))
if (length(missing_cols) > 0) {
  stop(
    "CIRIGHTS workbook missing columns: ",
    paste(missing_cols, collapse = ", ")
  )
}

ciri_names <- sort(unique(as.character(ciri_raw$country)))
crosswalk <- data.frame(
  CIRIGHTSName = ciri_names,
  TargetWBName = ciri_names,
  stringsAsFactors = FALSE
)

has_alias <- crosswalk$CIRIGHTSName %in% names(explicit_wb_name)
crosswalk$TargetWBName[has_alias] <- unname(
  explicit_wb_name[crosswalk$CIRIGHTSName[has_alias]]
)

crosswalk <- crosswalk |>
  mutate(
    NormalizedTarget = normalize_name(TargetWBName)
  ) |>
  left_join(
    countries |>
      select(
        WBCode = CountryCode,
        WBName = CountryName,
        NormalizedWBName
      ),
    by = c("NormalizedTarget" = "NormalizedWBName")
  ) |>
  mutate(
    MatchType = case_when(
      !is.na(WBCode) & CIRIGHTSName %in% names(explicit_wb_name) ~
        "EXPLICIT_ALIAS",
      !is.na(WBCode) ~ "NORMALIZED_EXACT",
      TRUE ~ "UNMATCHED"
    ),
    Include = !is.na(WBCode)
  ) |>
  select(
    CIRIGHTSName,
    WBCode,
    WBName,
    MatchType,
    Include
  )

write_csv(
  crosswalk,
  file.path(META_DIR, "cirights_world_bank_country_crosswalk.csv")
)

write_csv(
  crosswalk |> filter(!Include),
  file.path(META_DIR, "cirights_world_bank_unmatched_countries.csv")
)

# These entries are intentionally not forced onto modern World Bank countries:
#   Czechoslovakia
#   Serbia and Montenegro
#   Soviet Union
#   Taiwan
#   Yugoslavia
#
# The first four historical states do not have a one-to-one successor mapping
# suitable for a country-year panel. Taiwan does not have a direct country
# entry in the current WDI country catalog used by this project.
expected_unmatched <- c(
  "Czechoslovakia",
  "Serbia and Montenegro",
  "Soviet Union",
  "Taiwan",
  "Yugoslavia"
)

actual_unmatched <- sort(crosswalk$CIRIGHTSName[!crosswalk$Include])
unexpected_unmatched <- setdiff(actual_unmatched, expected_unmatched)

if (length(unexpected_unmatched) > 0) {
  warning(
    "Unexpected unmatched CIRIGHTS country names remain: ",
    paste(unexpected_unmatched, collapse = "; ")
  )
}

rights_raw <- ciri_raw |>
  transmute(
    CIRIGHTSName = as.character(country),
    year = as.integer(year),
    across(all_of(outcome_map$CIRIGHTSColumn), as.numeric)
  ) |>
  pivot_longer(
    cols = all_of(outcome_map$CIRIGHTSColumn),
    names_to = "CIRIGHTSColumn",
    values_to = "Value"
  ) |>
  left_join(outcome_map, by = "CIRIGHTSColumn") |>
  left_join(
    crosswalk |>
      select(CIRIGHTSName, WBCode, WBName, Include),
    by = "CIRIGHTSName"
  ) |>
  filter(Include, !is.na(WBCode))

# Different historical/current labels can map to the same World Bank state.
# Stop if that creates conflicting values for the same WB country-year-right.
conflicting_duplicates <- rights_raw |>
  filter(!is.na(Value)) |>
  group_by(WBCode, year, Outcome) |>
  summarise(
    DistinctValues = n_distinct(Value),
    .groups = "drop"
  ) |>
  filter(DistinctValues > 1)

if (nrow(conflicting_duplicates) > 0) {
  stop(
    "Conflicting CIRIGHTS values map to the same World Bank country-year. ",
    "Review the generated country crosswalk before proceeding."
  )
}

rights_long <- rights_raw |>
  group_by(WBCode, WBName, year, Outcome, CIRIGHTSColumn) |>
  summarise(
    Value = if (all(is.na(Value))) {
      NA_real_
    } else {
      dplyr::first(Value[!is.na(Value)])
    },
    .groups = "drop"
  ) |>
  group_by(WBCode, Outcome) |>
  arrange(year, .by_group = TRUE) |>
  mutate(
    PreviousObservedYear = lag(year),
    PreviousObservedValue = lag(Value),
    LagOutcome = ifelse(
      !is.na(PreviousObservedYear) &
        year - PreviousObservedYear == 1L,
      PreviousObservedValue,
      NA_real_
    )
  ) |>
  ungroup() |>
  transmute(
    country = WBName,
    WBCode,
    WBName,
    year,
    Outcome,
    CIRIGHTSColumn,
    Value,
    LagOutcome
  )

saveRDS(
  rights_long,
  file.path(
    ANALYSIS_DIR,
    "data",
    "cirights_15_outcomes_long.rds"
  )
)

write_csv(
  outcome_map,
  file.path(META_DIR, "cirights_outcome_map.csv")
)

coverage <- rights_long |>
  filter(!is.na(Value)) |>
  group_by(Outcome, CIRIGHTSColumn) |>
  summarise(
    FirstYear = min(year),
    LastYear = max(year),
    Observations = n(),
    Countries = n_distinct(WBCode),
    LaggedUsableObservations = sum(!is.na(LagOutcome)),
    .groups = "drop"
  )

write_csv(
  coverage,
  file.path(META_DIR, "cirights_outcome_coverage.csv")
)

message("")
message("============================================================")
message("CIRIGHTS PREPARATION COMPLETE")
message("============================================================")
message(
  "Matched CIRIGHTS country names: ",
  sum(crosswalk$Include),
  " / ",
  nrow(crosswalk)
)
message(
  "Unmatched CIRIGHTS country names: ",
  sum(!crosswalk$Include)
)
message(
  "Unmatched names written to: ",
  file.path(META_DIR, "cirights_world_bank_unmatched_countries.csv")
)
if (length(unexpected_unmatched) == 0) {
  message(
    "Country crosswalk audit: PASS. Remaining unmatched entries are the ",
    "expected historical/no-direct-WDI cases."
  )
} else {
  message(
    "Country crosswalk audit: REVIEW REQUIRED."
  )
}
