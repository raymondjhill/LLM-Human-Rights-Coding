# BUILD_UNRESTRICTED_VS_NONGOV_LASSO_COMPARISON.R
#
# Compare predictor rankings and model fit across variants:
#
#   A. Which predictors are CONSISTENT across the four temporal windows?
#   B. Which predictors are BEST overall across all 15 human-right outcomes?
#   C. Which predictors are BEST for EACH individual human-right outcome?
#   D. How do the answers differ between:
#        1) unrestricted broad two-way-FE panel LASSO
#        2) non-governance broad two-way-FE panel LASSO
#   E. How does the overall Top-10 model fit compare across the two variants?
#
# This script DOES NOT rerun LASSO.
# Run it only after BOTH analyses exist:
#
#   outputs/panel_lasso_by_human_right_twoway_fe/
#   outputs/panel_lasso_by_human_right_twoway_fe_nongov/
#
# CONSISTENCY DEFINITIONS
#
# BY HUMAN RIGHT
#   Highly consistent: LASSO path Top-10 in 4/4 windows
#   Very consistent:   LASSO path Top-20 in 4/4 windows
#   Consistent:        LASSO path Top-20 in 3/4 windows
#   Moderate:          LASSO path Top-20 in 2/4 windows
#   Period-specific:   LASSO path Top-20 in 1/4 window
#
# OVERALL ACROSS HUMAN RIGHTS
#   First, within EACH temporal window, variables are ranked across all
#   15 outcomes using:
#       1. number of outcomes where predictor is LASSO-path Top-20
#       2. number of outcomes where predictor is LASSO-path Top-10
#       3. median LASSO path rank across outcomes
#       4. median entry-lambda ratio
#       5. Elastic-Net Top-20 outcome count
#       6. median standalone Partial R^2
#
#   Then consistency across windows is summarized by:
#       OverallTop10Windows
#       OverallTop20Windows
#       exact overall rank in 1981, 1991, 2001, 2011
#
# FINAL OVERALL IMPORTANCE RANK
#   Prioritizes:
#       1. Overall Top-20 windows
#       2. Overall Top-10 windows
#       3. median overall rank
#       4. total outcome-level Top-20 support
#       5. total outcome-level Top-10 support
#       6. median Partial R^2
#
# R^2 remains a supporting magnitude measure, not the variable-selection rule.


ANALYSIS_DIR <- normalizePath(
  getwd(),
  winslash = "/",
  mustWork = TRUE
)

required <- c(
  "dplyr",
  "tidyr",
  "readr",
  "openxlsx"
)

missing <- required[
  !vapply(
    required,
    requireNamespace,
    logical(1),
    quietly = TRUE
  )
]

if (length(missing) > 0) {
  stop(
    "Missing packages: ",
    paste(missing, collapse = ", "),
    "\nInstall with install.packages()."
  )
}

suppressPackageStartupMessages({
  library(dplyr)
  library(tidyr)
  library(readr)
  library(openxlsx)
})

WINDOWS <- c(
  1981L,
  1991L,
  2001L,
  2011L
)

END_YEAR <- 2022L

OUTCOME_ORDER <- c(
  "DISAP",
  "KILL",
  "POLPRIS",
  "TORT",
  "ASSN",
  "WORKER",
  "SPEECH",
  "FORMOV_H",
  "DOMMOV_H",
  "RELFRE_H",
  "ELECSD",
  "WECON",
  "WOPOL",
  "WOSOC",
  "INJUD"
)

UNRESTRICTED_DIR <- file.path(
  ANALYSIS_DIR,
  "outputs",
  "panel_lasso_by_human_right_twoway_fe"
)

NONGOV_DIR <- file.path(
  ANALYSIS_DIR,
  "outputs",
  "panel_lasso_by_human_right_twoway_fe_nongov"
)

OUT_DIR <- file.path(
  ANALYSIS_DIR,
  "outputs",
  "unrestricted_vs_nongov_comparison"
)

dir.create(
  OUT_DIR,
  recursive = TRUE,
  showWarnings = FALSE
)

# Helpers

safe_median <- function(x) {
  z <- x[
    is.finite(x)
  ]
  if (length(z) == 0) {
    return(NA_real_)
  }
  median(z)
}

safe_max <- function(x) {
  z <- x[
    is.finite(x)
  ]
  if (length(z) == 0) {
    return(NA_real_)
  }
  max(z)
}

consistency_label <- function(
    top10_windows,
    top20_windows) {

  case_when(
    top10_windows >= 4 ~
      "Highly consistent: Top-10 in 4/4",
    top20_windows >= 4 ~
      "Very consistent: Top-20 in 4/4",
    top20_windows >= 3 ~
      "Consistent: Top-20 in 3/4",
    top20_windows >= 2 ~
      "Moderate: Top-20 in 2/4",
    top20_windows >= 1 ~
      "Period-specific: Top-20 in 1/4",
    TRUE ~
      "Not Top-20 in any window"
  )
}


required_files <- c(
  "panel_lasso_window_variable_results.csv",
  "panel_lasso_temporal_importance_rankings.csv",
  "panel_lasso_model_diagnostics.csv"
)

check_variant_dir <- function(path, label) {

  missing_files <- required_files[
    !file.exists(
      file.path(
        path,
        required_files
      )
    )
  ]

  if (length(missing_files) > 0) {
    stop(
      label,
      " outputs are incomplete.\nMissing:\n  ",
      paste(
        missing_files,
        collapse = "\n  "
      ),
      "\nExpected folder:\n",
      path
    )
  }
}

check_variant_dir(
  UNRESTRICTED_DIR,
  "Unrestricted"
)

check_variant_dir(
  NONGOV_DIR,
  "Non-governance"
)


read_variant <- function(
    path,
    variant) {

  list(
    window = read_csv(
      file.path(
        path,
        "panel_lasso_window_variable_results.csv"
      ),
      show_col_types = FALSE
    ) |>
      mutate(
        Variant = variant
      ),

    temporal = read_csv(
      file.path(
        path,
        "panel_lasso_temporal_importance_rankings.csv"
      ),
      show_col_types = FALSE
    ) |>
      mutate(
        Variant = variant
      ),

    diagnostics = read_csv(
      file.path(
        path,
        "panel_lasso_model_diagnostics.csv"
      ),
      show_col_types = FALSE
    ) |>
      mutate(
        Variant = variant
      )
  )
}

u <- read_variant(
  UNRESTRICTED_DIR,
  "Unrestricted"
)

ng <- read_variant(
  NONGOV_DIR,
  "Non-governance"
)

window_all <- bind_rows(
  u$window,
  ng$window
)

temporal_all <- bind_rows(
  u$temporal,
  ng$temporal
)

diagnostics_all <- bind_rows(
  u$diagnostics,
  ng$diagnostics
)

# 1. BY-HUMAN-RIGHT temporal consistency

by_right <- temporal_all |>
  mutate(
    Consistency =
      consistency_label(
        LassoPathTop10Windows,
        LassoPathTop20Windows
      )
  ) |>
  arrange(
    Variant,
    factor(
      Outcome,
      levels = OUTCOME_ORDER
    ),
    ImportanceRank
  )

# Add exact path ranks in every temporal window so consistency is visible,
# not just summarized as x/4.
window_rank_wide <- window_all |>
  select(
    Variant,
    Outcome,
    CandidateID,
    StartYear,
    LassoPathRank,
    ElasticPathRank,
    StandalonePartialR2
  ) |>
  mutate(
    Window = as.character(
      StartYear
    )
  ) |>
  select(
    -StartYear
  ) |>
  pivot_wider(
    names_from = Window,
    values_from = c(
      LassoPathRank,
      ElasticPathRank,
      StandalonePartialR2
    ),
    names_glue = "{.value}_{Window}"
  )

by_right <- by_right |>
  left_join(
    window_rank_wide,
    by = c(
      "Variant",
      "Outcome",
      "CandidateID"
    )
  )

# Stable variables: at least Top-20 in 3/4 windows.
stable_by_right <- by_right |>
  filter(
    LassoPathTop20Windows >= 3
  ) |>
  select(
    Variant,
    Outcome,
    HumanRight,
    ImportanceRank,
    SeriesCode,
    SeriesName,
    Consistency,
    LassoPathTop10Windows,
    LassoPathTop20Windows,
    ElasticPathTop10Windows,
    ElasticPathTop20Windows,
    MedianLassoPathRank,
    MedianStandalonePartialR2,
    MedianCountrySelectionRate,
    starts_with("LassoPathRank_")
  ) |>
  arrange(
    factor(
      Outcome,
      levels = OUTCOME_ORDER
    ),
    Variant,
    ImportanceRank
  )

write_csv(
  stable_by_right,
  file.path(
    OUT_DIR,
    "stable_predictors_by_human_right.csv"
  )
)

# 2. Top 3 side-by-side for every human right

top3_cells <- by_right |>
  filter(
    ImportanceRank <= 3
  ) |>
  mutate(
    PredictorColumn =
      paste0(
        "Predictor ",
        ImportanceRank
      ),
    Cell = paste0(
      SeriesName,
      " [Top-10 ",
      LassoPathTop10Windows,
      "/4; Top-20 ",
      LassoPathTop20Windows,
      "/4; EN Top-20 ",
      ElasticPathTop20Windows,
      "/4; partial R² ",
      ifelse(
        is.na(
          MedianStandalonePartialR2
        ),
        "NA",
        sprintf(
          "%.4f",
          MedianStandalonePartialR2
        )
      ),
      "]"
    )
  ) |>
  select(
    Variant,
    Code = Outcome,
    HumanRight,
    PredictorColumn,
    Cell
  ) |>
  pivot_wider(
    names_from = PredictorColumn,
    values_from = Cell
  )

top3_unrestricted <- top3_cells |>
  filter(
    Variant ==
      "Unrestricted"
  ) |>
  select(
    -Variant
  ) |>
  rename(
    `Unrestricted Predictor 1` =
      `Predictor 1`,
    `Unrestricted Predictor 2` =
      `Predictor 2`,
    `Unrestricted Predictor 3` =
      `Predictor 3`
  )

top3_nongov <- top3_cells |>
  filter(
    Variant ==
      "Non-governance"
  ) |>
  select(
    -Variant
  ) |>
  rename(
    `Non-governance Predictor 1` =
      `Predictor 1`,
    `Non-governance Predictor 2` =
      `Predictor 2`,
    `Non-governance Predictor 3` =
      `Predictor 3`
  )

top3_comparison <- top3_unrestricted |>
  full_join(
    top3_nongov,
    by = c(
      "Code",
      "HumanRight"
    )
  ) |>
  mutate(
    Code = factor(
      Code,
      levels = OUTCOME_ORDER
    )
  ) |>
  arrange(
    Code
  ) |>
  mutate(
    Code =
      as.character(
        Code
      )
  ) |>
  rename(
    `Human Right` =
      HumanRight
  )

write_csv(
  top3_comparison,
  file.path(
    OUT_DIR,
    "top3_unrestricted_vs_nongov_by_human_right.csv"
  )
)

# 3. Best predictor by human right: concise comparison

best_by_right <- by_right |>
  filter(
    ImportanceRank == 1
  ) |>
  mutate(
    BestCell = paste0(
      SeriesName,
      " | Top-10 ",
      LassoPathTop10Windows,
      "/4 | Top-20 ",
      LassoPathTop20Windows,
      "/4 | Partial R² ",
      ifelse(
        is.na(
          MedianStandalonePartialR2
        ),
        "NA",
        sprintf(
          "%.4f",
          MedianStandalonePartialR2
        )
      )
    )
  ) |>
  select(
    Variant,
    Code = Outcome,
    HumanRight,
    BestCell
  ) |>
  pivot_wider(
    names_from = Variant,
    values_from = BestCell
  ) |>
  mutate(
    Code = factor(
      Code,
      levels = OUTCOME_ORDER
    )
  ) |>
  arrange(
    Code
  ) |>
  mutate(
    Code =
      as.character(
        Code
      )
  ) |>
  rename(
    `Human Right` =
      HumanRight,
    `Best Unrestricted` =
      Unrestricted,
    `Best Non-governance` =
      `Non-governance`
  )

write_csv(
  best_by_right,
  file.path(
    OUT_DIR,
    "best_predictor_unrestricted_vs_nongov_by_human_right.csv"
  )
)

# 4. OVERALL variable ranking WITHIN each temporal window

#
# "Overall" means recurring importance across the 15 CIRIGHTS outcomes,
# not a new combined human-right dependent variable.

overall_window <- window_all |>
  group_by(
    Variant,
    StartYear,
    EndYear,
    CandidateID,
    SourceID,
    SourceName,
    SeriesCode,
    SeriesName,
    Unit,
    TopicNames
  ) |>
  summarise(
    OutcomesEligible =
      n_distinct(
        Outcome
      ),
    OutcomeTop10Count =
      sum(
        LassoPathRank <= 10,
        na.rm = TRUE
      ),
    OutcomeTop20Count =
      sum(
        LassoPathRank <= 20,
        na.rm = TRUE
      ),
    MedianLassoPathRank =
      safe_median(
        LassoPathRank
      ),
    MedianLassoEntryLambdaRatio =
      safe_median(
        LassoEntryLambdaRatio
      ),
    ElasticTop10OutcomeCount =
      sum(
        ElasticPathRank <= 10,
        na.rm = TRUE
      ),
    ElasticTop20OutcomeCount =
      sum(
        ElasticPathRank <= 20,
        na.rm = TRUE
      ),
    MedianStandalonePartialR2 =
      safe_median(
        StandalonePartialR2
      ),
    .groups = "drop"
  ) |>
  group_by(
    Variant,
    StartYear
  ) |>
  arrange(
    desc(
      OutcomeTop20Count
    ),
    desc(
      OutcomeTop10Count
    ),
    MedianLassoPathRank,
    desc(
      MedianLassoEntryLambdaRatio
    ),
    desc(
      ElasticTop20OutcomeCount
    ),
    desc(
      MedianStandalonePartialR2
    ),
    SeriesName,
    .by_group = TRUE
  ) |>
  mutate(
    OverallWindowRank =
      row_number()
  ) |>
  ungroup()

write_csv(
  overall_window,
  file.path(
    OUT_DIR,
    "overall_predictor_rankings_by_window.csv"
  )
)

# 5. OVERALL consistency across temporal windows

overall_temporal <- overall_window |>
  group_by(
    Variant,
    CandidateID,
    SourceID,
    SourceName,
    SeriesCode,
    SeriesName,
    Unit,
    TopicNames
  ) |>
  summarise(
    WindowsEligible =
      n_distinct(
        StartYear
      ),
    OverallTop10Windows =
      sum(
        OverallWindowRank <= 10
      ),
    OverallTop20Windows =
      sum(
        OverallWindowRank <= 20
      ),
    MedianOverallWindowRank =
      safe_median(
        OverallWindowRank
      ),
    BestOverallWindowRank =
      min(
        OverallWindowRank,
        na.rm = TRUE
      ),
    TotalOutcomeTop10Count =
      sum(
        OutcomeTop10Count
      ),
    TotalOutcomeTop20Count =
      sum(
        OutcomeTop20Count
      ),
    MedianOutcomesTop10PerWindow =
      safe_median(
        OutcomeTop10Count
      ),
    MedianOutcomesTop20PerWindow =
      safe_median(
        OutcomeTop20Count
      ),
    MedianOverallPartialR2 =
      safe_median(
        MedianStandalonePartialR2
      ),
    .groups = "drop"
  ) |>
  mutate(
    Consistency =
      consistency_label(
        OverallTop10Windows,
        OverallTop20Windows
      )
  ) |>
  group_by(
    Variant
  ) |>
  arrange(
    desc(
      OverallTop20Windows
    ),
    desc(
      OverallTop10Windows
    ),
    MedianOverallWindowRank,
    desc(
      TotalOutcomeTop20Count
    ),
    desc(
      TotalOutcomeTop10Count
    ),
    desc(
      MedianOverallPartialR2
    ),
    SeriesName,
    .by_group = TRUE
  ) |>
  mutate(
    OverallImportanceRank =
      row_number()
  ) |>
  ungroup()

overall_rank_wide <- overall_window |>
  select(
    Variant,
    CandidateID,
    StartYear,
    OverallWindowRank
  ) |>
  mutate(
    StartYear =
      as.character(
        StartYear
      )
  ) |>
  pivot_wider(
    names_from =
      StartYear,
    values_from =
      OverallWindowRank,
    names_prefix =
      "OverallRank_"
  )

overall_temporal <- overall_temporal |>
  left_join(
    overall_rank_wide,
    by = c(
      "Variant",
      "CandidateID"
    )
  )

write_csv(
  overall_temporal,
  file.path(
    OUT_DIR,
    "overall_predictor_temporal_consistency.csv"
  )
)

stable_overall <- overall_temporal |>
  filter(
    OverallTop20Windows >= 3
  ) |>
  arrange(
    Variant,
    OverallImportanceRank
  )

write_csv(
  stable_overall,
  file.path(
    OUT_DIR,
    "stable_overall_predictors.csv"
  )
)

# 6. Overall Top 10 comparison: unrestricted vs non-governance

overall_top10 <- overall_temporal |>
  filter(
    OverallImportanceRank <= 10
  ) |>
  mutate(
    Cell = paste0(
      SeriesName,
      " [Top-10 ",
      OverallTop10Windows,
      "/4; Top-20 ",
      OverallTop20Windows,
      "/4; median rank ",
      sprintf(
        "%.1f",
        MedianOverallWindowRank
      ),
      "]"
    )
  ) |>
  select(
    Variant,
    OverallImportanceRank,
    Cell
  ) |>
  pivot_wider(
    names_from =
      Variant,
    values_from =
      Cell
  ) |>
  rename(
    `Rank` =
      OverallImportanceRank,
    `Unrestricted Broad LASSO` =
      Unrestricted,
    `Non-governance Broad LASSO` =
      `Non-governance`
  )

write_csv(
  overall_top10,
  file.path(
    OUT_DIR,
    "overall_top10_unrestricted_vs_nongov.csv"
  )
)

# 7. Overall Top 10 BY WINDOW comparison

window_top10 <- overall_window |>
  filter(
    OverallWindowRank <= 10
  ) |>
  arrange(
    Variant,
    StartYear,
    OverallWindowRank
  ) |>
  select(
    Variant,
    StartYear,
    OverallWindowRank,
    SeriesCode,
    SeriesName,
    OutcomeTop10Count,
    OutcomeTop20Count,
    ElasticTop20OutcomeCount,
    MedianLassoPathRank,
    MedianStandalonePartialR2
  )

write_csv(
  window_top10,
  file.path(
    OUT_DIR,
    "overall_top10_by_temporal_window.csv"
  )
)

# 8. Overall MODEL FIT by window

overall_fit <- diagnostics_all |>
  filter(
    ModelRan
  ) |>
  group_by(
    Variant,
    StartYear,
    EndYear
  ) |>
  summarise(
    WBVariablesAvailable =
      median(
        GloballyEligiblePredictors,
        na.rm = TRUE
      ),
    OutcomesFit =
      n(),
    MedianN =
      median(
        N,
        na.rm = TRUE
      ),
    MedianCountries =
      median(
        Countries,
        na.rm = TRUE
      ),
    MedianBaselineR2 =
      median(
        BaselineR2,
        na.rm = TRUE
      ),
    MedianTop10R2 =
      median(
        LassoPathTop10R2,
        na.rm = TRUE
      ),
    MedianDeltaR2 =
      median(
        LassoPathTop10DeltaR2,
        na.rm = TRUE
      ),
    MedianPartialR2 =
      median(
        LassoPathTop10PartialR2,
        na.rm = TRUE
      ),
    MedianRMSEImprovementPct =
      median(
        LassoPathTop10RMSEImprovementPct,
        na.rm = TRUE
      ),
    .groups = "drop"
  ) |>
  arrange(
    StartYear,
    Variant
  )

write_csv(
  overall_fit,
  file.path(
    OUT_DIR,
    "overall_model_fit_unrestricted_vs_nongov.csv"
  )
)

# 9. Governance exclusion audit

audit_parts <- list()

for (sy in WINDOWS) {

  p <- file.path(
    NONGOV_DIR,
    paste0(
      "governance_exclusions_",
      sy,
      "_",
      END_YEAR,
      ".csv"
    )
  )

  if (
    file.exists(p)
  ) {

    audit_parts[[
      as.character(
        sy
      )
    ]] <- read_csv(
      p,
      show_col_types = FALSE
    ) |>
      mutate(
        StartYear =
          sy,
        EndYear =
          END_YEAR
      )
  }
}

governance_audit <- if (
  length(
    audit_parts
  ) > 0
) {
  bind_rows(
    audit_parts
  )
} else {
  data.frame(
    Note =
      "No governance exclusion audit CSVs found.",
    stringsAsFactors = FALSE
  )
}

write_csv(
  governance_audit,
  file.path(
    OUT_DIR,
    "governance_exclusion_audit.csv"
  )
)

# 10. Workbook

wb <- createWorkbook()

header_style <- createStyle(
  fontColour =
    "white",
  fgFill =
    "#1F4E78",
  textDecoration =
    "bold",
  halign =
    "center",
  valign =
    "center",
  wrapText =
    TRUE
)

pct_style <- createStyle(
  numFmt =
    "0.00%"
)

r2_style <- createStyle(
  numFmt =
    "0.0000"
)

add_sheet <- function(
    name,
    x,
    default_width = 18) {

  addWorksheet(
    wb,
    name
  )

  writeData(
    wb,
    name,
    x
  )

  if (
    ncol(
      x
    ) > 0
  ) {

    addStyle(
      wb,
      name,
      header_style,
      rows = 1,
      cols =
        seq_len(
          ncol(
            x
          )
        ),
      gridExpand =
        TRUE
    )

    setColWidths(
      wb,
      name,
      cols =
        seq_len(
          ncol(
            x
          )
        ),
      widths =
        default_width
    )
  }

  freezePane(
    wb,
    name,
    firstRow =
      TRUE
  )
}


add_sheet(
  "Overall Top 10 Compare",
  overall_top10,
  20
)

setColWidths(
  wb,
  "Overall Top 10 Compare",
  cols = 2:3,
  widths = 70
)


add_sheet(
  "Overall Stable",
  stable_overall
)

if (
  "SeriesName" %in%
    names(
      stable_overall
    )
) {
  setColWidths(
    wb,
    "Overall Stable",
    cols =
      which(
        names(
          stable_overall
        ) ==
          "SeriesName"
      ),
    widths = 60
  )
}


add_sheet(
  "Overall Window Top 10",
  window_top10
)

if (
  "SeriesName" %in%
    names(
      window_top10
    )
) {
  setColWidths(
    wb,
    "Overall Window Top 10",
    cols =
      which(
        names(
          window_top10
        ) ==
          "SeriesName"
      ),
    widths = 60
  )
}


add_sheet(
  "Overall Model Fit",
  overall_fit
)


add_sheet(
  "Best by Human Right",
  best_by_right,
  20
)

setColWidths(
  wb,
  "Best by Human Right",
  cols = 3:4,
  widths = 75
)


add_sheet(
  "Top 3 by Human Right",
  top3_comparison,
  20
)

setColWidths(
  wb,
  "Top 3 by Human Right",
  cols = 3:ncol(
    top3_comparison
  ),
  widths = 65
)


add_sheet(
  "Stable by Human Right",
  stable_by_right
)

if (
  "SeriesName" %in%
    names(
      stable_by_right
    )
) {
  setColWidths(
    wb,
    "Stable by Human Right",
    cols =
      which(
        names(
          stable_by_right
        ) ==
          "SeriesName"
      ),
    widths = 60
  )
}


add_sheet(
  "All Overall Rankings",
  overall_temporal
)

if (
  "SeriesName" %in%
    names(
      overall_temporal
    )
) {
  setColWidths(
    wb,
    "All Overall Rankings",
    cols =
      which(
        names(
          overall_temporal
        ) ==
          "SeriesName"
      ),
    widths = 60
  )
}


add_sheet(
  "Governance Exclusions",
  governance_audit
)

if (
  "SeriesName" %in%
    names(
      governance_audit
    )
) {
  setColWidths(
    wb,
    "Governance Exclusions",
    cols =
      which(
        names(
          governance_audit
        ) ==
          "SeriesName"
      ),
    widths = 60
  )
}


method <- data.frame(
  Item = c(
    "Unrestricted analysis",
    "Non-governance analysis",
    "Governance exclusion",
    "By-right consistency",
    "Overall meaning",
    "Overall within-window rank",
    "Overall temporal consistency",
    "Overall final rank",
    "Partial R2",
    "Overall model fit",
    "Recommended slide use"
  ),
  Definition = c(
    "Two-way-FE panel LASSO using every globally eligible broad WDI predictor.",
    "Same two-way-FE panel LASSO after removing WGI governance indicators and directly governance-oriented CPIA/IDA ratings.",
    "Excludes GOV_WGI_* plus CPIA/IDA governance codes IQ.CPA.PROP.XQ, IQ.CPA.PUBS.XQ, IQ.CPA.PADM.XQ, IQ.CPA.TRAN.XQ, and IQ.CPA.IRAI.XQ. Other CPIA policy ratings and substantive political, gender, economic, demographic, health, education, trade, aid, debt, and labor indicators remain eligible.",
    "Highly consistent = Top-10 in 4/4 windows; Very consistent = Top-20 in 4/4; Consistent = Top-20 in 3/4.",
    "Overall does NOT create a composite human-right outcome. It means recurring predictor importance across the 15 separate human-right LASSOs.",
    "Within a window: outcomes Top-20 count, outcomes Top-10 count, median LASSO path rank, entry lambda ratio, Elastic-Net support, then Partial R2.",
    "Count how many of the four windows the predictor is Overall Top-10 / Top-20 and display exact rank in 1981, 1991, 2001, 2011.",
    "Prioritize Overall Top-20 windows, Overall Top-10 windows, median overall rank, total outcome-level support, then Partial R2.",
    "Standalone contribution after country FE + year FE + lagged human-right outcome. Supporting magnitude measure only; it does not choose the variable.",
    "Median across the 15 outcome-specific models within each temporal window, reported separately for unrestricted and non-governance variants.",
    "Use Overall Top 10 Compare for the broad summary, Best by Human Right or Top 3 by Human Right for outcome-specific slides, and Stable sheets to document temporal robustness."
  ),
  stringsAsFactors =
    FALSE
)

add_sheet(
  "Method",
  method
)

setColWidths(
  wb,
  "Method",
  cols = 1,
  widths = 28
)

setColWidths(
  wb,
  "Method",
  cols = 2,
  widths = 110
)


xlsx_path <- file.path(
  OUT_DIR,
  "Unrestricted_vs_NonGovernance_LASSO_Comparison.xlsx"
)

saveWorkbook(
  wb,
  xlsx_path,
  overwrite = TRUE
)

# 11. Console summary

cat(
  "\n============================================================\n"
)

cat(
  "UNRESTRICTED vs NON-GOVERNANCE LASSO COMPARISON COMPLETE\n"
)

cat(
  "============================================================\n\n"
)

cat(
  "Workbook:\n",
  xlsx_path,
  "\n\n",
  sep = ""
)

cat(
  "OVERALL TOP 10 COMPARISON:\n"
)

print(
  as.data.frame(
    overall_top10
  ),
  row.names = FALSE
)

cat(
  "\nBEST PREDICTOR BY HUMAN RIGHT:\n"
)

print(
  as.data.frame(
    best_by_right
  ),
  row.names = FALSE
)

cat(
  "\nOVERALL MODEL FIT:\n"
)

print(
  as.data.frame(
    overall_fit
  ),
  row.names = FALSE
)

cat(
  "\nConsistency labels:\n",
  "  Highly consistent = Top-10 in 4/4 windows\n",
  "  Very consistent   = Top-20 in 4/4 windows\n",
  "  Consistent        = Top-20 in 3/4 windows\n",
  "  Moderate          = Top-20 in 2/4 windows\n",
  "  Period-specific   = Top-20 in 1/4 window\n",
  sep = ""
)
