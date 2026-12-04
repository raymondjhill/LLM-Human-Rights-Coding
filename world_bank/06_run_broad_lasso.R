# 06_run_broad_lasso.R
#
# Scalable broad-universe LASSO.
#
# Query one country's World Bank rows from DuckDB,
# pivots only that country's eligible candidates, and updates aggregate ranking
# statistics incrementally.
#
# Model settings:
#   - country-specific Gaussian LASSO
#   - Y(t-1) unpenalized when it varies
#   - global <=70% missingness screen
#   - within-country >=70% predictor coverage
#   - minimum 8 observed predictor values
#   - country-mean imputation after screening
#   - nlambda=100, lambda.min.ratio=.01
#   - same path-based ranking logic

stopifnot(exists("ANALYSIS_DIR"))
if (!exists("BROAD_CONFIG_LOADED")) source(file.path(ANALYSIS_DIR, "00_config.R"))

required <- c(
  "DBI", "duckdb", "dplyr", "tidyr", "readr", "glmnet", "openxlsx"
)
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
  library(glmnet)
  library(openxlsx)
})

META_DIR <- file.path(ANALYSIS_DIR, "data", "metadata")
rights <- readRDS(
  file.path(
    ANALYSIS_DIR,
    "data",
    "cirights_15_outcomes_long.rds"
  )
)

db_path <- file.path(ANALYSIS_DIR, DUCKDB_FILE)
if (!file.exists(db_path)) stop("World Bank DuckDB is missing.")

safe_mean <- function(x) {
  z <- x[!is.na(x)]
  if (length(z) == 0) return(NA_real_)
  mean(z)
}

for (sy in START_YEARS) {
  message("")
  message("============================================================")
  message("BROAD LASSO WINDOW: ", sy, "-", END_YEAR)
  message("============================================================")

  coverage_path <- file.path(
    META_DIR,
    paste0("broad_predictor_coverage_", sy, "_", END_YEAR, ".csv")
  )
  if (!file.exists(coverage_path)) {
    stop("Missing coverage file: ", coverage_path)
  }

  coverage <- read_csv(
    coverage_path,
    show_col_types = FALSE
  ) |>
    filter(GloballyEligible)

  eligible_ids <- coverage$CandidateID

  lookup <- coverage |>
    select(
      CandidateID,
      SourceID,
      SourceName,
      SeriesCode,
      SeriesName,
      Unit,
      TopicNames
    ) |>
    distinct(CandidateID, .keep_all = TRUE)

  out_dir <- file.path(
    ANALYSIS_DIR,
    "outputs",
    paste0("start_", sy)
  )
  dir.create(out_dir, recursive = TRUE, showWarnings = FALSE)

  rwin <- rights |>
    filter(
      year >= sy,
      year <= END_YEAR,
      !is.na(Value),
      !is.na(LagOutcome)
    )

  model_pairs <- rwin |>
    distinct(Outcome, country, WBCode) |>
    arrange(Outcome, country)

  outcomes <- sort(unique(model_pairs$Outcome))

  # Small aggregate structures: one row per outcome x global candidate.
  agg <- setNames(
    lapply(outcomes, function(o) {
      data.frame(
        CandidateID = eligible_ids,
        EligibleCountries = 0L,
        SelectedCountries = 0L,
        Top10Countries = 0L,
        SumNonZeroFraction = 0,
        SumEntryLambdaRatio = 0,
        EntryLambdaN = 0L,
        SumMaxAbsCoefficient = 0,
        TotalNonZeroCount = 0,
        LegacyTop10NonZeroCount = 0,
        stringsAsFactors = FALSE
      )
    }),
    outcomes
  )

  diagnostics <- vector("list", nrow(model_pairs))
  top10_list <- vector("list", nrow(model_pairs))
  detail_list <- if (SAVE_FULL_COUNTRY_PATH_DETAIL) {
    vector("list", nrow(model_pairs))
  } else NULL

  con <- dbConnect(duckdb(), dbdir = db_path, read_only = TRUE)

  for (i in seq_len(nrow(model_pairs))) {
    if (i == 1 || i %% 100 == 0 || i == nrow(model_pairs)) {
      message("  model pair ", i, "/", nrow(model_pairs))
    }

    country_name <- model_pairs$country[i]
    country_code <- model_pairs$WBCode[i]
    outcome_name <- model_pairs$Outcome[i]

    r <- rwin |>
      filter(
        WBCode == country_code,
        Outcome == outcome_name
      ) |>
      select(year, Value, LagOutcome)

    n_obs <- nrow(r)

    diag_row <- data.frame(
      Country = country_name,
      WBCode = country_code,
      Outcome = outcome_name,
      N = n_obs,
      CandidatePredictors = length(eligible_ids),
      EligiblePredictors = 0L,
      LagVaries = if (n_obs > 0) {
        length(unique(r$LagOutcome)) > 1
      } else FALSE,
      ModelRan = FALSE,
      SkipReason = "",
      LambdaCount = NA_integer_,
      stringsAsFactors = FALSE
    )

    if (n_obs < MIN_MODEL_N) {
      diag_row$SkipReason <- paste0(
        "Fewer than ", MIN_MODEL_N, " usable lagged observations"
      )
      diagnostics[[i]] <- diag_row
      next
    }

    if (length(unique(r$Value)) < 2) {
      diag_row$SkipReason <- "Outcome is constant in usable years"
      diagnostics[[i]] <- diag_row
      next
    }

    wb_country <- dbGetQuery(
      con,
      paste0(
        "
        SELECT CandidateID, year, value
        FROM wb_data
        WHERE CountryCode = ?
          AND year BETWEEN ? AND ?
        "
      ),
      params = list(country_code, sy, END_YEAR)
    )

    wb_country <- wb_country |>
      filter(CandidateID %in% eligible_ids)

    if (nrow(wb_country) == 0) {
      diag_row$SkipReason <- "No World Bank values for country/window"
      diagnostics[[i]] <- diag_row
      next
    }

    wide <- wb_country |>
      distinct(year, CandidateID, .keep_all = TRUE) |>
      pivot_wider(
        names_from = CandidateID,
        values_from = value
      )

    dat <- r |>
      left_join(wide, by = "year")

    pred_ids <- intersect(eligible_ids, names(dat))

    if (length(pred_ids) == 0) {
      diag_row$SkipReason <- "No globally eligible predictors present"
      diagnostics[[i]] <- diag_row
      next
    }

    Xraw <- as.data.frame(dat[, pred_ids, drop = FALSE])
    observed_counts <- vapply(
      Xraw,
      function(x) sum(!is.na(x)),
      integer(1)
    )
    pred_coverage <- observed_counts / n_obs
    varies <- vapply(
      Xraw,
      function(x) {
        z <- x[!is.na(x)]
        length(z) >= 2 && length(unique(z)) > 1
      },
      logical(1)
    )

    keep <- names(pred_coverage)[
      pred_coverage >= MIN_COUNTRY_COVERAGE &
        observed_counts >= MIN_PREDICTOR_OBS &
        varies
    ]

    diag_row$EligiblePredictors <- length(keep)

    if (length(keep) < MIN_PREDICTORS) {
      diag_row$SkipReason <- paste0(
        "Fewer than ", MIN_PREDICTORS, " eligible predictors"
      )
      diagnostics[[i]] <- diag_row
      next
    }

    Xdf <- Xraw[, keep, drop = FALSE]
    for (nm in names(Xdf)) {
      mu <- safe_mean(Xdf[[nm]])
      Xdf[[nm]][is.na(Xdf[[nm]])] <- mu
    }

    Xpred <- as.matrix(Xdf)
    storage.mode(Xpred) <- "double"

    lag_varies <- length(unique(dat$LagOutcome)) > 1

    if (USE_UNPENALIZED_LAG && lag_varies) {
      X <- cbind(
        LagOutcome = as.numeric(dat$LagOutcome),
        Xpred
      )
      penalty_factor <- c(0, rep(1, ncol(Xpred)))
    } else {
      X <- Xpred
      penalty_factor <- rep(1, ncol(Xpred))
    }

    y <- as.numeric(dat$Value)

    fit <- tryCatch(
      glmnet(
        x = X,
        y = y,
        family = "gaussian",
        alpha = 1,
        standardize = TRUE,
        intercept = TRUE,
        penalty.factor = penalty_factor,
        nlambda = N_LAMBDA,
        lambda.min.ratio = LAMBDA_MIN_RATIO
      ),
      error = function(e) e
    )

    if (inherits(fit, "error")) {
      diag_row$SkipReason <- paste0(
        "glmnet error: ",
        conditionMessage(fit)
      )
      diagnostics[[i]] <- diag_row
      next
    }

    beta <- as.matrix(fit$beta)
    beta <- beta[
      intersect(keep, rownames(beta)),
      ,
      drop = FALSE
    ]

    lambda <- fit$lambda
    lambda_count <- length(lambda)

    nonzero <- abs(beta) > ZERO_TOL
    nonzero_count <- rowSums(nonzero)
    nonzero_fraction <- nonzero_count / lambda_count
    max_abs <- apply(abs(beta), 1, max)

    entry_ratio <- rep(NA_real_, nrow(beta))

    for (j in seq_len(nrow(beta))) {
      idx <- which(nonzero[j, ])
      if (length(idx) > 0) {
        entry_ratio[j] <- (
          lambda[idx[1]] / max(lambda)
        )
      }
    }

    stats <- data.frame(
      Country = country_name,
      WBCode = country_code,
      Outcome = outcome_name,
      N = n_obs,
      CandidateID = rownames(beta),
      PredictorObservedCount = observed_counts[rownames(beta)],
      PredictorCoverage = pred_coverage[rownames(beta)],
      NonZeroCount = as.integer(nonzero_count),
      LambdaCount = lambda_count,
      NonZeroFraction = as.numeric(nonzero_fraction),
      SelectedAnywhereOnPath = nonzero_count > 0,
      EntryLambdaRatio = entry_ratio,
      MaxAbsCoefficient = as.numeric(max_abs),
      stringsAsFactors = FALSE
    ) |>
      left_join(lookup, by = "CandidateID") |>
      arrange(
        desc(NonZeroFraction),
        desc(EntryLambdaRatio),
        desc(MaxAbsCoefficient),
        CandidateID
      ) |>
      mutate(
        CountryRank = row_number(),
        Top10 = CountryRank <= 10,
        LegacyTop10NonZeroCount = ifelse(
          Top10,
          NonZeroCount,
          0L
        )
      )

    # Update outcome aggregate in place.
    a <- agg[[outcome_name]]
    pos <- match(stats$CandidateID, a$CandidateID)

    a$EligibleCountries[pos] <- (
      a$EligibleCountries[pos] + 1L
    )
    a$SelectedCountries[pos] <- (
      a$SelectedCountries[pos] +
        as.integer(stats$SelectedAnywhereOnPath)
    )
    a$Top10Countries[pos] <- (
      a$Top10Countries[pos] +
        as.integer(stats$Top10)
    )
    a$SumNonZeroFraction[pos] <- (
      a$SumNonZeroFraction[pos] +
        stats$NonZeroFraction
    )

    has_entry <- !is.na(stats$EntryLambdaRatio)
    p2 <- pos[has_entry]
    a$SumEntryLambdaRatio[p2] <- (
      a$SumEntryLambdaRatio[p2] +
        stats$EntryLambdaRatio[has_entry]
    )
    a$EntryLambdaN[p2] <- (
      a$EntryLambdaN[p2] + 1L
    )

    a$SumMaxAbsCoefficient[pos] <- (
      a$SumMaxAbsCoefficient[pos] +
        stats$MaxAbsCoefficient
    )
    a$TotalNonZeroCount[pos] <- (
      a$TotalNonZeroCount[pos] +
        stats$NonZeroCount
    )
    a$LegacyTop10NonZeroCount[pos] <- (
      a$LegacyTop10NonZeroCount[pos] +
        stats$LegacyTop10NonZeroCount
    )

    agg[[outcome_name]] <- a

    top10_list[[i]] <- stats |>
      filter(Top10)

    if (SAVE_FULL_COUNTRY_PATH_DETAIL) {
      detail_list[[i]] <- stats
    }

    diag_row$ModelRan <- TRUE
    diag_row$LambdaCount <- lambda_count
    diag_row$LagVaries <- lag_varies
    diagnostics[[i]] <- diag_row
  }

  dbDisconnect(con, shutdown = TRUE)

  diagnostics_df <- bind_rows(diagnostics)
  country_top10 <- bind_rows(top10_list)

  outcome_rankings <- bind_rows(lapply(
    names(agg),
    function(o) {
      a <- agg[[o]] |>
        filter(EligibleCountries > 0) |>
        left_join(lookup, by = "CandidateID") |>
        mutate(
          Outcome = o,
          SelectionRate = (
            SelectedCountries / EligibleCountries
          ),
          Top10Rate = (
            Top10Countries / EligibleCountries
          ),
          MeanNonZeroFraction = (
            SumNonZeroFraction / EligibleCountries
          ),
          MeanEntryLambdaRatio = ifelse(
            EntryLambdaN > 0,
            SumEntryLambdaRatio / EntryLambdaN,
            NA_real_
          ),
          MeanMaxAbsCoefficient = (
            SumMaxAbsCoefficient / EligibleCountries
          )
        ) |>
        arrange(
          desc(LegacyTop10NonZeroCount),
          desc(SelectionRate),
          desc(MeanNonZeroFraction),
          desc(MeanEntryLambdaRatio)
        ) |>
        mutate(
          OutcomeRank = row_number(),
          PredictorsRanked = n(),
          RankPercentile = ifelse(
            PredictorsRanked <= 1,
            1,
            1 - (
              (OutcomeRank - 1) /
                (PredictorsRanked - 1)
            )
          )
        )

      a
    }
  ))

  cross_outcome <- outcome_rankings |>
    group_by(
      CandidateID,
      SourceID,
      SourceName,
      SeriesCode,
      SeriesName,
      Unit,
      TopicNames
    ) |>
    summarise(
      OutcomesEligible = n_distinct(Outcome),
      Top10Outcomes = sum(OutcomeRank <= 10),
      Top20Outcomes = sum(OutcomeRank <= 20),
      MeanSelectionRate = mean(SelectionRate),
      MeanTop10Rate = mean(Top10Rate),
      MeanNonZeroFraction = mean(MeanNonZeroFraction),
      MeanRankPercentile = mean(RankPercentile),
      MedianOutcomeRank = median(OutcomeRank),
      TotalEligibleCountryModels = sum(EligibleCountries),
      TotalSelectedCountryModels = sum(SelectedCountries),
      .groups = "drop"
    ) |>
    arrange(
      desc(Top10Outcomes),
      desc(Top20Outcomes),
      desc(MeanSelectionRate),
      desc(MeanNonZeroFraction),
      desc(MeanRankPercentile)
    ) |>
    mutate(CrossOutcomeRank = row_number())

  write_csv(
    diagnostics_df,
    file.path(out_dir, "country_outcome_model_diagnostics.csv")
  )
  write_csv(
    country_top10,
    file.path(out_dir, "country_top10_predictors.csv")
  )
  write_csv(
    outcome_rankings,
    file.path(out_dir, "outcome_predictor_rankings.csv")
  )
  write_csv(
    cross_outcome,
    file.path(out_dir, "cross_outcome_predictor_rankings.csv")
  )

  if (SAVE_FULL_COUNTRY_PATH_DETAIL) {
    write_csv(
      bind_rows(detail_list),
      file.path(out_dir, "country_predictor_path_statistics.csv")
    )
  }

  wb <- createWorkbook()
  header <- createStyle(
    fontColour = "white",
    fgFill = "#1F4E78",
    textDecoration = "bold",
    halign = "center",
    valign = "center",
    wrapText = TRUE
  )

  addWorksheet(wb, "Cross Outcome")
  writeData(wb, "Cross Outcome", cross_outcome)
  addStyle(
    wb, "Cross Outcome", header,
    rows = 1,
    cols = 1:ncol(cross_outcome),
    gridExpand = TRUE
  )
  freezePane(wb, "Cross Outcome", firstRow = TRUE)

  addWorksheet(wb, "Outcome Rankings")
  writeData(wb, "Outcome Rankings", outcome_rankings)
  addStyle(
    wb, "Outcome Rankings", header,
    rows = 1,
    cols = 1:ncol(outcome_rankings),
    gridExpand = TRUE
  )
  freezePane(wb, "Outcome Rankings", firstRow = TRUE)

  addWorksheet(wb, "Country Top10")
  writeData(wb, "Country Top10", country_top10)
  addStyle(
    wb, "Country Top10", header,
    rows = 1,
    cols = 1:ncol(country_top10),
    gridExpand = TRUE
  )
  freezePane(wb, "Country Top10", firstRow = TRUE)

  addWorksheet(wb, "Model Diagnostics")
  writeData(wb, "Model Diagnostics", diagnostics_df)
  addStyle(
    wb, "Model Diagnostics", header,
    rows = 1,
    cols = 1:ncol(diagnostics_df),
    gridExpand = TRUE
  )
  freezePane(wb, "Model Diagnostics", firstRow = TRUE)

  saveWorkbook(
    wb,
    file.path(
      out_dir,
      "Broad_WorldBank_LASSO_Results.xlsx"
    ),
    overwrite = TRUE
  )

  message("Results written to: ", out_dir)
}
