# RUN_PANEL_LASSO_BY_HUMAN_RIGHT_TWOWAY_FE_NONGOV.R
#
# Pooled World Bank–CIRIGHTS predictor analysis.
#
# NON-GOVERNANCE SENSITIVITY VERSION
#   This is identical to the unrestricted two-way-FE panel LASSO except that
#   WGI governance indicators (GOV_WGI_*) and directly governance-oriented
#   CPIA/IDA ratings are removed from the candidate predictor universe before LASSO.
#   Excluded variables are written to an audit CSV for every temporal window.
#
# Fit pooled LASSO for each outcome and window; Elastic Net (alpha = 0.5)
# provides a correlated-predictor sensitivity analysis. Rank predictors by
# regularization-path entry; Top-10/20 appearances measure temporal stability.
# Cross-validated lambda.1se and lambda.min are diagnostics, and partial R^2
# measures explanatory magnitude after selection. Country-specific support
# results are joined, not refitted here.
#
# MODEL
#   Y_it = country FE + year FE + lag(Y_it) + X_it beta + error_it
#
#   Penalized:     World Bank X variables
#   Unpenalized:   year FE and lagged outcome
#   Country FE:    absorbed by within-country transformation
#
# CROSS-VALIDATION
#   Because year fixed effects are explicit unpenalized controls, a CV fold
#   cannot omit an entire year: the omitted year's effect would be unidentified
#   in the training sample. Therefore the updated script uses YEAR-STRATIFIED
#   folds: every fold contains observations from every sufficiently populated
#   year. This is appropriate for variable-selection stability, not intended as
#   an out-of-time forecasting test.
#
# MISSINGNESS / ELIGIBILITY
#   - Uses the existing global <=70% missingness screen separately by window.
#   - Within a country, a predictor requires:
#         >=70% coverage,
#         >=8 observed values,
#         actual variation.
#   - Remaining gaps for an eligible country/predictor are country-mean
#     imputed; after country demeaning these are exactly zero deviations.
#   - Predictor must be informative in >=5 countries and >=50 pooled rows.
#
# OUTPUTS
#   outputs/panel_lasso_by_human_right_twoway_fe/
#     Panel_LASSO_By_Human_Right_TWOWAY_FE.xlsx
#     panel_lasso_window_variable_results.csv
#     panel_lasso_model_diagnostics.csv
#     panel_lasso_temporal_importance_rankings.csv
#     panel_lasso_top10_by_human_right.csv
#     panel_lasso_top3_slide_table.csv
#     panel_lasso_cross_outcome_summary.csv
#
# RUN FROM THE BROAD PROJECT ROOT:
#   source("RUN_PANEL_LASSO_BY_HUMAN_RIGHT_TWOWAY_FE.R", echo = TRUE)

# 0. SETUP

ANALYSIS_DIR <- normalizePath(
  getwd(),
  winslash = "/",
  mustWork = TRUE
)

source(
  file.path(
    ANALYSIS_DIR,
    "00_config.R"
  )
)

required_packages <- c(
  "DBI",
  "duckdb",
  "dplyr",
  "tidyr",
  "readr",
  "glmnet",
  "openxlsx"
)

missing_packages <- required_packages[
  !vapply(
    required_packages,
    requireNamespace,
    logical(1),
    quietly = TRUE
  )
]

if (length(missing_packages) > 0) {
  stop(
    "Missing R packages: ",
    paste(
      missing_packages,
      collapse = ", "
    ),
    "\nInstall with: install.packages(c(",
    paste(
      sprintf(
        '"%s"',
        missing_packages
      ),
      collapse = ", "
    ),
    "))"
  )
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

# 1. SETTINGS

# Defaults for optional configuration parameters.
if (!exists("START_YEARS")) {
  START_YEARS <- c(
    1981L,
    1991L,
    2001L,
    2011L
  )
}

if (!exists("END_YEAR")) {
  END_YEAR <- 2022L
}

if (!exists("MIN_COUNTRY_COVERAGE")) {
  MIN_COUNTRY_COVERAGE <- 0.70
}

if (!exists("MIN_PREDICTOR_OBS")) {
  MIN_PREDICTOR_OBS <- 8L
}

if (!exists("MIN_MODEL_N")) {
  MIN_MODEL_N <- 10L
}

if (!exists("MIN_PREDICTORS")) {
  MIN_PREDICTORS <- 2L
}

if (!exists("N_LAMBDA")) {
  N_LAMBDA <- 100L
}

if (!exists("LAMBDA_MIN_RATIO")) {
  LAMBDA_MIN_RATIO <- 0.01
}

if (!exists("MAX_GLOBAL_MISSING_PCT")) {
  MAX_GLOBAL_MISSING_PCT <- 70
}

PANEL_LASSO_ALPHA <- 1
ELASTIC_NET_ALPHA <- 0.5

# Year-stratified CV folds. Every sufficiently populated year contributes
# observations to every fold.
CV_FOLDS <- 5L

# A predictor must contain useful within-country variation in at least this
# many countries and pooled outcome rows.
MIN_PANEL_COUNTRIES <- 5L
MIN_PANEL_ROWS <- 50L

VAR_TOL <- 1e-12
COEF_TOL <- 1e-10

BASE_SEED <- 20260824L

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

OUTCOME_LABELS <- c(
  DISAP = "Enforced Disappearance",
  KILL = "Extrajudicial Killing",
  POLPRIS = "Political Imprisonment",
  TORT = "Torture",
  ASSN = "Freedom of Assembly & Association",
  WORKER = "Workers' Rights",
  SPEECH = "Freedom of Speech & Press",
  FORMOV_H = "Freedom of Foreign Movement",
  DOMMOV_H = "Freedom of Domestic Movement",
  RELFRE_H = "Freedom of Religion",
  ELECSD = "Electoral Self-Determination",
  WECON = "Women's Economic Rights",
  WOPOL = "Women's Political Rights",
  WOSOC = "Women's Social Rights",
  INJUD = "Independence of the Judiciary"
)

META_DIR <- file.path(
  ANALYSIS_DIR,
  "data",
  "metadata"
)

OUT_DIR <- file.path(
  ANALYSIS_DIR,
  "outputs",
  "panel_lasso_by_human_right_twoway_fe_nongov"
)

dir.create(
  OUT_DIR,
  recursive = TRUE,
  showWarnings = FALSE
)

RIGHTS_PATH <- file.path(
  ANALYSIS_DIR,
  "data",
  "cirights_15_outcomes_long.rds"
)

DB_PATH <- file.path(
  ANALYSIS_DIR,
  DUCKDB_FILE
)

if (!file.exists(RIGHTS_PATH)) {
  stop(
    "Missing prepared CIRIGHTS file: ",
    RIGHTS_PATH
  )
}

if (!file.exists(DB_PATH)) {
  stop(
    "Missing World Bank DuckDB: ",
    DB_PATH
  )
}

rights <- readRDS(
  RIGHTS_PATH
)

required_rights_cols <- c(
  "WBCode",
  "country",
  "year",
  "Outcome",
  "Value",
  "LagOutcome"
)

missing_rights_cols <- setdiff(
  required_rights_cols,
  names(rights)
)

if (length(missing_rights_cols) > 0) {
  stop(
    "Prepared CIRIGHTS data are missing: ",
    paste(
      missing_rights_cols,
      collapse = ", "
    )
  )
}

# 2. HELPERS

safe_mean <- function(x) {
  z <- x[
    is.finite(x)
  ]
  if (length(z) == 0) {
    return(NA_real_)
  }
  mean(z)
}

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


demean_by_group <- function(
    x,
    g) {

  as.numeric(
    x -
      ave(
        x,
        g,
        FUN = mean
      )
  )
}


# Country-demean every column of a small control matrix.
demean_matrix_by_group <- function(
    X,
    g) {

  if (
    is.null(X) ||
      ncol(X) == 0
  ) {
    return(
      matrix(
        numeric(0),
        nrow = length(g),
        ncol = 0
      )
    )
  }

  X <- as.matrix(X)
  storage.mode(X) <- "double"

  out <- matrix(
    0,
    nrow = nrow(X),
    ncol = ncol(X)
  )

  colnames(out) <- colnames(X)

  for (j in seq_len(ncol(X))) {
    out[, j] <- demean_by_group(
      X[, j],
      g
    )
  }

  keep <- vapply(
    seq_len(ncol(out)),
    function(j) {
      z <- out[, j]
      all(is.finite(z)) &&
        sd(z) > VAR_TOL
    },
    logical(1)
  )

  out[
    ,
    keep,
    drop = FALSE
  ]
}


# Create explicit YEAR fixed effects and then country-demean them.
#
# One year dummy is dropped before the within transform to avoid exact
# collinearity because all year dummies sum to one.
make_year_fe_controls <- function(
    year,
    country_code) {

  years <- sort(
    unique(
      as.integer(year)
    )
  )

  if (length(years) <= 1) {
    return(
      matrix(
        numeric(0),
        nrow = length(year),
        ncol = 0
      )
    )
  }

  fyear <- factor(
    as.integer(year),
    levels = years
  )

  YFE <- model.matrix(
    ~ 0 + fyear
  )

  colnames(YFE) <- paste0(
    "YearFE_",
    years
  )

  # Drop the first year as the reference year.
  if (ncol(YFE) > 1) {
    YFE <- YFE[
      ,
      -1,
      drop = FALSE
    ]
  }

  demean_matrix_by_group(
    YFE,
    country_code
  )
}


# CV folds stratified by year.
#
# Every year is spread across all possible folds. This is deliberate: with
# explicit unpenalized year fixed effects, leaving an entire year out would
# make that year's fixed-effect column unidentifiable in training.
make_year_stratified_foldid <- function(
    year,
    requested_folds = 5L,
    seed = 1L) {

  year <- as.integer(year)

  counts <- table(year)

  if (length(counts) < 3) {
    return(NULL)
  }

  k <- min(
    as.integer(requested_folds),
    as.integer(
      min(counts)
    )
  )

  if (k < 3L) {
    return(NULL)
  }

  foldid <- integer(
    length(year)
  )

  years <- sort(
    unique(year)
  )

  for (yr in years) {

    idx <- which(
      year == yr
    )

    set.seed(
      as.integer(seed) +
        as.integer(yr)
    )

    idx <- sample(
      idx,
      length(idx),
      replace = FALSE
    )

    foldid[idx] <- rep(
      seq_len(k),
      length.out = length(idx)
    )
  }

  foldid
}


sql_in <- function(
    con,
    x) {

  x <- unique(
    as.character(x)
  )

  if (length(x) == 0) {
    return("NULL")
  }

  paste(
    DBI::dbQuoteString(
      con,
      x
    ),
    collapse = ","
  )
}


fit_sse <- function(
    y,
    X = NULL) {

  if (
    is.null(X) ||
      ncol(
        as.matrix(X)
      ) == 0
  ) {
    resid <- y
    return(
      list(
        SSE = sum(
          resid^2
        ),
        RMSE = sqrt(
          mean(
            resid^2
          )
        ),
        Rank = 0L
      )
    )
  }

  X <- as.matrix(X)

  keep <- vapply(
    seq_len(
      ncol(X)
    ),
    function(j) {
      z <- X[, j]
      all(
        is.finite(z)
      ) &&
        sd(z) >
          VAR_TOL
    },
    logical(1)
  )

  X <- X[
    ,
    keep,
    drop = FALSE
  ]

  if (ncol(X) == 0) {
    resid <- y
    rank <- 0L
  } else {
    fit <- lm.fit(
      x = X,
      y = y
    )
    resid <- as.numeric(
      fit$residuals
    )
    rank <- fit$rank
  }

  list(
    SSE = sum(
      resid^2
    ),
    RMSE = sqrt(
      mean(
        resid^2
      )
    ),
    Rank = rank
  )
}


# Prepare World Bank predictors.
#
# Each predictor is first country-centered after enforcing the existing
# within-country coverage / N / variation rules. This absorbs country FE for
# the penalized predictors and maintains the same country-level eligibility
# philosophy as the original broad LASSO.
prepare_panel_predictors <- function(
    Xraw,
    country_code,
    predictor_ids) {

  Xraw <- as.matrix(
    Xraw
  )

  storage.mode(
    Xraw
  ) <- "double"

  Xraw[
    !is.finite(
      Xraw
    )
  ] <- NA_real_

  n <- nrow(
    Xraw
  )

  p <- ncol(
    Xraw
  )

  Xcentered <- matrix(
    0,
    nrow = n,
    ncol = p
  )

  colnames(
    Xcentered
  ) <- predictor_ids

  eligible_countries <- integer(
    p
  )

  eligible_rows <- integer(
    p
  )

  observed_values <- integer(
    p
  )

  country_rows <- split(
    seq_len(n),
    as.character(
      country_code
    )
  )

  for (idx in country_rows) {

    Xi <- Xraw[
      idx,
      ,
      drop = FALSE
    ]

    ni <- length(
      idx
    )

    observed <- !is.na(
      Xi
    )

    nobs <- colSums(
      observed
    )

    coverage <- nobs /
      ni

    sums <- colSums(
      Xi,
      na.rm = TRUE
    )

    sumsq <- colSums(
      Xi^2,
      na.rm = TRUE
    )

    centered_ss <- rep(
      0,
      p
    )

    valid_n <- nobs >= 2

    centered_ss[
      valid_n
    ] <- pmax(
      0,
      sumsq[
        valid_n
      ] -
        (
          sums[
            valid_n
          ]^2 /
            nobs[
              valid_n
            ]
        )
    )

    scale_ref <- pmax(
      abs(
        sumsq
      ),
      1
    )

    varies <- (
      valid_n &
        centered_ss >
          VAR_TOL *
            scale_ref
    )

    eligible <- (
      coverage >=
        MIN_COUNTRY_COVERAGE &
        nobs >=
          MIN_PREDICTOR_OBS &
        varies
    )

    if (!any(eligible)) {
      next
    }

    eidx <- which(
      eligible
    )

    means <- sums[eidx] /
      nobs[eidx]

    Xsub <- Xi[
      ,
      eidx,
      drop = FALSE
    ]

    Xsub <- sweep(
      Xsub,
      2,
      means,
      FUN = "-"
    )

    # Country-mean imputation => zero after country demeaning.
    Xsub[
      is.na(
        Xsub
      )
    ] <- 0

    Xcentered[
      idx,
      eidx
    ] <- Xsub

    eligible_countries[eidx] <-
      eligible_countries[eidx] +
        1L

    eligible_rows[eidx] <-
      eligible_rows[eidx] +
        ni

    observed_values[eidx] <-
      observed_values[eidx] +
        nobs[eidx]
  }

  predictor_ss <- colSums(
    Xcentered^2
  )

  keep <- (
    eligible_countries >=
      MIN_PANEL_COUNTRIES &
      eligible_rows >=
        MIN_PANEL_ROWS &
      predictor_ss >
        VAR_TOL
  )

  if (!any(keep)) {
    return(
      list(
        X = matrix(
          numeric(0),
          nrow = n,
          ncol = 0
        ),
        predictor_ids =
          character(0),
        eligible_countries =
          integer(0),
        eligible_rows =
          integer(0),
        observed_values =
          integer(0),
        observed_rate =
          numeric(0),
        original_sd =
          numeric(0)
      )
    )
  }

  idx <- which(
    keep
  )

  X <- Xcentered[
    ,
    idx,
    drop = FALSE
  ]

  ids <- predictor_ids[
    idx
  ]

  # Predictors are already country-centered. Standardize them manually so
  # coefficients are comparable and glmnet penalizes them on the same scale.
  denom_n <- max(
    nrow(X) - 1,
    1
  )

  sds <- sqrt(
    colSums(
      X^2
    ) /
      denom_n
  )

  good_sd <- (
    is.finite(sds) &
      sds >
        VAR_TOL
  )

  X <- X[
    ,
    good_sd,
    drop = FALSE
  ]

  ids <- ids[
    good_sd
  ]

  sds <- sds[
    good_sd
  ]

  X <- sweep(
    X,
    2,
    sds,
    FUN = "/"
  )

  ec <- eligible_countries[
    idx
  ][
    good_sd
  ]

  er <- eligible_rows[
    idx
  ][
    good_sd
  ]

  ov <- observed_values[
    idx
  ][
    good_sd
  ]

  list(
    X = X,
    predictor_ids = ids,
    eligible_countries = ec,
    eligible_rows = er,
    observed_values = ov,
    observed_rate = ifelse(
      er > 0,
      ov / er,
      NA_real_
    ),
    original_sd = sds
  )
}


# Build unpenalized controls after country demeaning.
#
# LagOutcome is country-demeaned.
# Year fixed effects are explicit dummies, then country-demeaned.
make_controls <- function(
    lag_outcome,
    year,
    country_code) {

  controls <- matrix(
    numeric(0),
    nrow = length(
      lag_outcome
    ),
    ncol = 0
  )

  lag_dm <- demean_by_group(
    as.numeric(
      lag_outcome
    ),
    country_code
  )

  if (
    is.finite(
      sd(
        lag_dm
      )
    ) &&
      sd(
        lag_dm
      ) >
        VAR_TOL
  ) {

    controls <- cbind(
      controls,
      LagOutcome =
        lag_dm
    )
  }

  year_fe <- make_year_fe_controls(
    year = year,
    country_code =
      country_code
  )

  if (
    ncol(
      year_fe
    ) > 0
  ) {

    controls <- cbind(
      controls,
      year_fe
    )
  }

  controls
}


# Residualize y and all predictor columns against the unpenalized controls.
# Country FE have already been absorbed by country demeaning.
residualize_against_controls <- function(
    y,
    X,
    controls) {

  if (
    is.null(
      controls
    ) ||
      ncol(
        controls
      ) == 0
  ) {

    return(
      list(
        y_res = as.numeric(
          y
        ),
        X_res = X
      )
    )
  }

  q <- qr(
    controls,
    tol = 1e-10
  )

  y_res <- as.numeric(
    qr.resid(
      q,
      as.numeric(
        y
      )
    )
  )

  X_res <- qr.resid(
    q,
    as.matrix(
      X
    )
  )

  list(
    y_res = y_res,
    X_res = X_res
  )
}


# Standalone Partial R^2 for EVERY panel-eligible World Bank predictor after:
#   country FE + year FE + lagged outcome.
#
# This is validation / explanatory magnitude, NOT the selection rule.
standalone_partial_r2_all <- function(
    y_dm,
    X,
    controls) {

  if (
    ncol(
      X
    ) == 0
  ) {
    return(
      numeric(0)
    )
  }

  resid <- residualize_against_controls(
    y = y_dm,
    X = X,
    controls = controls
  )

  y_res <- resid$y_res
  X_res <- resid$X_res

  baseline_sse <- sum(
    y_res^2
  )

  if (
    !is.finite(
      baseline_sse
    ) ||
      baseline_sse <=
        VAR_TOL
  ) {
    return(
      rep(
        NA_real_,
        ncol(
          X
        )
      )
    )
  }

  x_ss <- colSums(
    X_res^2
  )

  xy <- as.numeric(
    crossprod(
      X_res,
      y_res
    )
  )

  improvement <- rep(
    NA_real_,
    ncol(
      X
    )
  )

  good <- (
    is.finite(
      x_ss
    ) &
      x_ss >
        VAR_TOL
  )

  improvement[
    good
  ] <- (
    xy[
      good
    ]^2 /
      x_ss[
        good
      ]
  )

  r2 <- improvement /
    baseline_sse

  pmax(
    0,
    pmin(
      1,
      r2
    )
  )
}


# Post-selection block performance on the full pooled sample.
block_fit_stats <- function(
    y_raw,
    y_dm,
    controls,
    Xselected = NULL) {

  base <- fit_sse(
    y = y_dm,
    X = controls
  )

  full_X <- controls

  if (
    !is.null(
      Xselected
    ) &&
      ncol(
        Xselected
      ) > 0
  ) {

    full_X <- cbind(
      controls,
      Xselected
    )
  }

  full <- fit_sse(
    y = y_dm,
    X = full_X
  )

  tss_raw <- sum(
    (
      y_raw -
        mean(
          y_raw
        )
    )^2
  )

  baseline_r2 <- if (
    is.finite(
      tss_raw
    ) &&
      tss_raw >
        VAR_TOL
  ) {
    1 -
      base$SSE /
        tss_raw
  } else {
    NA_real_
  }

  full_r2 <- if (
    is.finite(
      tss_raw
    ) &&
      tss_raw >
        VAR_TOL
  ) {
    1 -
      full$SSE /
        tss_raw
  } else {
    NA_real_
  }

  partial_r2 <- if (
    base$SSE >
      VAR_TOL
  ) {
    (
      base$SSE -
        full$SSE
    ) /
      base$SSE
  } else {
    NA_real_
  }

  rmse_improvement <- if (
    base$RMSE >
      VAR_TOL
  ) {
    100 *
      (
        base$RMSE -
          full$RMSE
      ) /
      base$RMSE
  } else {
    NA_real_
  }

  list(
    BaselineR2 =
      baseline_r2,
    FullR2 =
      full_r2,
    DeltaR2 =
      full_r2 -
        baseline_r2,
    PartialR2 =
      partial_r2,
    BaselineRMSE =
      base$RMSE,
    FullRMSE =
      full$RMSE,
    RMSEImprovementPct =
      rmse_improvement,
    BaselineSSE =
      base$SSE,
    FullSSE =
      full$SSE
  )
}


# Extract one coefficient vector at a specific cv.glmnet lambda.
extract_predictor_coef <- function(
    cvfit,
    s,
    predictor_ids) {

  b <- as.matrix(
    coef(
      cvfit,
      s = s
    )
  )

  out <- rep(
    0,
    length(
      predictor_ids
    )
  )

  names(
    out
  ) <- predictor_ids

  matched <- intersect(
    predictor_ids,
    rownames(
      b
    )
  )

  if (
    length(
      matched
    ) > 0
  ) {

    out[
      matched
    ] <- b[
      matched,
      1
    ]
  }

  out
}


# LASSO-native path importance.
#
# glmnet lambda is ordered from strongest to weakest penalty.
# Predictors that become nonzero earlier are stronger path entries.
#
# PathRank uses:
#   1. earlier entry lambda,
#   2. greater fraction of the path nonzero,
#   3. larger max standardized coefficient,
# as deterministic tie-breakers.
extract_path_importance <- function(
    cvfit,
    predictor_ids) {

  fit <- cvfit$glmnet.fit

  b <- as.matrix(
    coef(
      fit
    )
  )

  p <- length(
    predictor_ids
  )

  bp <- matrix(
    0,
    nrow = p,
    ncol = length(
      fit$lambda
    )
  )

  rownames(
    bp
  ) <- predictor_ids

  matched <- intersect(
    predictor_ids,
    rownames(
      b
    )
  )

  if (
    length(
      matched
    ) > 0
  ) {

    bp[
      matched,
    ] <- b[
      matched,
      ,
      drop = FALSE
    ]
  }

  nz <- abs(
    bp
  ) >
    COEF_TOL

  entry_index <- apply(
    nz,
    1,
    function(z) {
      hit <- which(
        z
      )
      if (
        length(
          hit
        ) == 0
      ) {
        NA_integer_
      } else {
        min(
          hit
        )
      }
    }
  )

  entry_lambda <- rep(
    NA_real_,
    p
  )

  entered <- !is.na(
    entry_index
  )

  entry_lambda[
    entered
  ] <- fit$lambda[
    entry_index[
      entered
    ]
  ]

  path_fraction <- rowMeans(
    nz
  )

  max_abs_coef <- apply(
    abs(
      bp
    ),
    1,
    max
  )

  path_rank <- rep(
    NA_integer_,
    p
  )

  if (
    any(
      entered
    )
  ) {

    idx <- which(
      entered
    )

    ord <- order(
      -entry_lambda[
        idx
      ],
      -path_fraction[
        idx
      ],
      -max_abs_coef[
        idx
      ],
      predictor_ids[
        idx
      ]
    )

    path_rank[
      idx[
        ord
      ]
    ] <- seq_along(
      ord
    )
  }

  data.frame(
    CandidateID =
      predictor_ids,
    PathEntered =
      entered,
    PathRank =
      path_rank,
    EntryLambda =
      entry_lambda,
    EntryLambdaRatio =
      ifelse(
        entered,
        entry_lambda /
          max(
            fit$lambda
          ),
        NA_real_
      ),
    PathNonzeroFraction =
      path_fraction,
    PathMaxAbsCoef =
      max_abs_coef,
    stringsAsFactors = FALSE
  )
}


cv_mse_at <- function(
    cvfit,
    lambda_value) {

  idx <- which.min(
    abs(
      cvfit$lambda -
        lambda_value
    )
  )

  cvfit$cvm[
    idx
  ]
}

# 3. MAIN ANALYSIS

window_variable_parts <- list()
model_diag_parts <- list()

variable_i <- 1L
diag_i <- 1L

con <- dbConnect(
  duckdb(),
  dbdir = DB_PATH,
  read_only = TRUE
)

for (sy in START_YEARS) {

  cat(
    "\n",
    paste(
      rep(
        "=",
        72
      ),
      collapse = ""
    ),
    "\n",
    sep = ""
  )

  cat(
    "TWO-WAY FE PANEL LASSO: ",
    sy,
    "-",
    END_YEAR,
    "\n",
    sep = ""
  )

  cat(
    paste(
      rep(
        "=",
        72
      ),
      collapse = ""
    ),
    "\n",
    sep = ""
  )

  coverage_path <- file.path(
    META_DIR,
    paste0(
      "broad_predictor_coverage_",
      sy,
      "_",
      END_YEAR,
      ".csv"
    )
  )

  if (
    !file.exists(
      coverage_path
    )
  ) {
    stop(
      "Missing coverage file: ",
      coverage_path
    )
  }

  coverage_all <- read_csv(
    coverage_path,
    show_col_types = FALSE
  ) |>
    filter(
      GloballyEligible
    )

  # NON-GOVERNANCE / GOVERNANCE-OVERLAP SENSITIVITY
  #
  # The purpose is NOT to remove every variable involving governments.
  # It is to remove governance indices that are conceptually close to
  # the CIRIGHTS outcomes and could dominate because they measure a
  # neighboring institutional construct.
  #
  # Excluded:
  #
  #   1) ALL Worldwide Governance Indicators (GOV_WGI_*):
  #      Voice & Accountability, Political Stability,
  #      Government Effectiveness, Regulatory Quality,
  #      Rule of Law, Control of Corruption.
  #
  #   2) Directly governance-oriented CPIA/IDA ratings:
  #      IQ.CPA.PROP.XQ  property rights / rule-based governance
  #      IQ.CPA.PUBS.XQ  public-sector management/institutions cluster
  #      IQ.CPA.PADM.XQ  quality of public administration
  #      IQ.CPA.TRAN.XQ  transparency/accountability/corruption
  #      IQ.CPA.IRAI.XQ  IDA resource-allocation institutional index
  #
  # Intentionally RETAINED:
  #   CPIA gender equality, social inclusion, human resources,
  #   economic management, trade, debt, fiscal policy, etc.;
  #   women's parliamentary representation; military expenditure;
  #   aid, debt, education, health, labor, demographic and business
  #   environment variables.
  #
  # Every excluded series is written to an audit CSV.

  direct_cpia_governance_codes <- c(
    "IQ.CPA.PROP.XQ",
    "IQ.CPA.PUBS.XQ",
    "IQ.CPA.PADM.XQ",
    "IQ.CPA.TRAN.XQ",
    "IQ.CPA.IRAI.XQ"
  )

  coverage_all <- coverage_all |>
    mutate(
      GovernanceExcluded =
        grepl("^GOV_WGI_", SeriesCode) |
        SeriesCode %in% direct_cpia_governance_codes,
      GovernanceExclusionReason = case_when(
        grepl("^GOV_WGI_", SeriesCode) ~
          "Worldwide Governance Indicators (GOV_WGI_*)",
        SeriesCode %in% direct_cpia_governance_codes ~
          "Direct CPIA/IDA governance or institutional composite",
        TRUE ~ ""
      )
    )

  governance_audit_path <- file.path(
    OUT_DIR,
    paste0(
      "governance_exclusions_",
      sy,
      "_",
      END_YEAR,
      ".csv"
    )
  )

  write_csv(
    coverage_all |>
      filter(GovernanceExcluded) |>
      select(
        CandidateID,
        SourceID,
        SourceName,
        SeriesCode,
        SeriesName,
        Unit,
        TopicNames,
        GovernanceExclusionReason
      ),
    governance_audit_path
  )

  coverage <- coverage_all |>
    filter(!GovernanceExcluded) |>
    select(-GovernanceExcluded, -GovernanceExclusionReason)

  message(
    "Non-governance screen: excluded ",
    sum(coverage_all$GovernanceExcluded),
    " governance/institutional indicators; retained ",
    nrow(coverage),
    " globally eligible predictors."
  )

  eligible_ids <- unique(
    as.character(
      coverage$CandidateID
    )
  )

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
    distinct(
      CandidateID,
      .keep_all = TRUE
    )

  rwin <- rights |>
    filter(
      year >= sy,
      year <= END_YEAR,
      !is.na(
        Value
      ),
      !is.na(
        LagOutcome
      ),
      Outcome %in%
        OUTCOME_ORDER
    )

  window_country_codes <- unique(
    as.character(
      rwin$WBCode
    )
  )

  message(
    "Loading ",
    format(
      length(
        eligible_ids
      ),
      big.mark = ","
    ),
    " globally eligible WDI predictors from local DuckDB..."
  )

  sql <- paste0(
    "
    SELECT
      CountryCode,
      year,
      CandidateID,
      value
    FROM wb_data
    WHERE year BETWEEN ",
    as.integer(
      sy
    ),
    " AND ",
    as.integer(
      END_YEAR
    ),
    "
      AND CandidateID IN (",
    sql_in(
      con,
      eligible_ids
    ),
    ")
      AND CountryCode IN (",
    sql_in(
      con,
      window_country_codes
    ),
    ")
    "
  )

  wb_long <- dbGetQuery(
    con,
    sql
  ) |>
    mutate(
      year =
        as.integer(
          year
        )
    ) |>
    distinct(
      CountryCode,
      year,
      CandidateID,
      .keep_all = TRUE
    )

  if (
    nrow(
      wb_long
    ) == 0
  ) {
    warning(
      "No WDI rows for window ",
      sy
    )
    next
  }

  message(
    "Pivoting to one reusable country-year predictor matrix..."
  )

  wb_wide <- wb_long |>
    select(
      CountryCode,
      year,
      CandidateID,
      value
    ) |>
    pivot_wider(
      names_from =
        CandidateID,
      values_from =
        value
    )

  rm(
    wb_long
  )
  invisible(
    gc()
  )

  # Prior country-specific broad-LASSO support.
  country_lasso_path <- file.path(
    ANALYSIS_DIR,
    "outputs",
    paste0(
      "start_",
      sy
    ),
    "outcome_predictor_rankings.csv"
  )

  country_lasso_support <- NULL

  if (
    file.exists(
      country_lasso_path
    )
  ) {

    country_lasso_support <- read_csv(
      country_lasso_path,
      show_col_types = FALSE
    ) |>
      select(
        Outcome,
        CandidateID,
        CountryEligibleCountries =
          EligibleCountries,
        CountrySelectedCountries =
          SelectedCountries,
        CountrySelectionRate =
          SelectionRate,
        CountryTop10Rate =
          Top10Rate,
        CountryOutcomeRank =
          OutcomeRank
      )
  }

  outcome_names <- OUTCOME_ORDER[
    OUTCOME_ORDER %in%
      unique(
        as.character(
          rwin$Outcome
        )
      )
  ]

  for (
    outcome_idx in
      seq_along(
        outcome_names
      )
  ) {

    outcome_name <- outcome_names[
      outcome_idx
    ]

    cat(
      "\n  Outcome ",
      outcome_idx,
      "/",
      length(
        outcome_names
      ),
      ": ",
      outcome_name,
      " - ",
      unname(
        OUTCOME_LABELS[
          outcome_name
        ]
      ),
      "\n",
      sep = ""
    )

    dat0 <- rwin |>
      filter(
        Outcome ==
          outcome_name
      ) |>
      select(
        country,
        WBCode,
        year,
        Value,
        LagOutcome
      ) |>
      left_join(
        wb_wide,
        by = c(
          "WBCode" =
            "CountryCode",
          "year" =
            "year"
        )
      )

    # Keep countries with enough usable outcome years and within-country
    # outcome variation.
    good_countries <- dat0 |>
      group_by(
        WBCode
      ) |>
      summarise(
        N = n(),
        OutcomeVaries =
          n_distinct(
            Value
          ) > 1,
        .groups = "drop"
      ) |>
      filter(
        N >=
          MIN_MODEL_N,
        OutcomeVaries
      ) |>
      pull(
        WBCode
      )

    dat <- dat0 |>
      filter(
        WBCode %in%
          good_countries
      ) |>
      arrange(
        WBCode,
        year
      )

    n_obs <- nrow(
      dat
    )

    n_countries <- n_distinct(
      dat$WBCode
    )

    n_years <- n_distinct(
      dat$year
    )

    diag_row <- data.frame(
      StartYear = sy,
      EndYear = END_YEAR,
      Outcome =
        outcome_name,
      HumanRight =
        unname(
          OUTCOME_LABELS[
            outcome_name
          ]
        ),
      N = n_obs,
      Countries =
        n_countries,
      Years =
        n_years,
      GloballyEligiblePredictors =
        length(
          eligible_ids
        ),
      PanelEligiblePredictors =
        0L,
      YearFEColumns =
        0L,
      LassoPathEntered =
        NA_integer_,
      LassoTop10PathCount =
        NA_integer_,
      LassoSelected1SE =
        NA_integer_,
      LassoSelectedMin =
        NA_integer_,
      ElasticPathEntered =
        NA_integer_,
      ElasticTop10PathCount =
        NA_integer_,
      ElasticSelected1SE =
        NA_integer_,
      ElasticSelectedMin =
        NA_integer_,
      LassoLambda1SE =
        NA_real_,
      LassoLambdaMin =
        NA_real_,
      ElasticLambda1SE =
        NA_real_,
      ElasticLambdaMin =
        NA_real_,
      LassoCV_MSE_1SE =
        NA_real_,
      LassoCV_MSE_Min =
        NA_real_,
      ElasticCV_MSE_1SE =
        NA_real_,
      ElasticCV_MSE_Min =
        NA_real_,
      BaselineR2 =
        NA_real_,
      LassoPathTop10R2 =
        NA_real_,
      LassoPathTop10DeltaR2 =
        NA_real_,
      LassoPathTop10PartialR2 =
        NA_real_,
      LassoPathTop10RMSEImprovementPct =
        NA_real_,
      ModelRan =
        FALSE,
      SkipReason = "",
      stringsAsFactors = FALSE
    )

    if (
      n_obs < 30 ||
        n_countries < 2 ||
        n_years < 3
    ) {

      diag_row$SkipReason <-
        "Insufficient pooled outcome sample"

      model_diag_parts[[
        diag_i
      ]] <- diag_row

      diag_i <- diag_i +
        1L

      next
    }

    predictor_ids <- intersect(
      eligible_ids,
      names(
        dat
      )
    )

    if (
      length(
        predictor_ids
      ) <
        MIN_PREDICTORS
    ) {

      diag_row$SkipReason <-
        "Fewer than minimum candidate predictors present"

      model_diag_parts[[
        diag_i
      ]] <- diag_row

      diag_i <- diag_i +
        1L

      next
    }

    prep <- prepare_panel_predictors(
      Xraw = dat[
        ,
        predictor_ids,
        drop = FALSE
      ],
      country_code =
        dat$WBCode,
      predictor_ids =
        predictor_ids
    )

    if (
      ncol(
        prep$X
      ) <
        MIN_PREDICTORS
    ) {

      diag_row$SkipReason <-
        "Fewer than minimum predictors after panel eligibility screen"

      model_diag_parts[[
        diag_i
      ]] <- diag_row

      diag_i <- diag_i +
        1L

      next
    }

    Xpred <- prep$X

    panel_ids <-
      prep$predictor_ids

    diag_row$PanelEligiblePredictors <-
      length(
        panel_ids
      )

    y_raw <- as.numeric(
      dat$Value
    )

    y_dm <- demean_by_group(
      y_raw,
      dat$WBCode
    )

    if (
      !is.finite(
        sd(
          y_dm
        )
      ) ||
        sd(
          y_dm
        ) <=
          VAR_TOL
    ) {

      diag_row$SkipReason <-
        "No usable within-country outcome variation"

      model_diag_parts[[
        diag_i
      ]] <- diag_row

      diag_i <- diag_i +
        1L

      next
    }

    controls <- make_controls(
      lag_outcome =
        dat$LagOutcome,
      year =
        dat$year,
      country_code =
        dat$WBCode
    )

    diag_row$YearFEColumns <-
      sum(
        grepl(
          "^YearFE_",
          colnames(
            controls
          )
        )
      )

    # Penalized design:
    #   [unpenalized lag + unpenalized year FE] + [penalized WDI]
    Xmodel <- cbind(
      controls,
      Xpred
    )

    penalty_factor <- c(
      rep(
        0,
        ncol(
          controls
        )
      ),
      rep(
        1,
        ncol(
          Xpred
        )
      )
    )

    foldid <- make_year_stratified_foldid(
      year =
        dat$year,
      requested_folds =
        CV_FOLDS,
      seed =
        BASE_SEED +
          sy +
          outcome_idx
    )

    if (
      is.null(
        foldid
      ) ||
        length(
          unique(
            foldid
          )
        ) < 3
    ) {

      diag_row$SkipReason <-
        "Could not construct >=3 year-stratified CV folds"

      model_diag_parts[[
        diag_i
      ]] <- diag_row

      diag_i <- diag_i +
        1L

      next
    }

    lasso_cv <- tryCatch(
      cv.glmnet(
        x = Xmodel,
        y = y_dm,
        family =
          "gaussian",
        alpha =
          PANEL_LASSO_ALPHA,
        standardize =
          FALSE,
        intercept =
          FALSE,
        penalty.factor =
          penalty_factor,
        foldid =
          foldid,
        type.measure =
          "mse",
        nlambda =
          N_LAMBDA,
        lambda.min.ratio =
          LAMBDA_MIN_RATIO
      ),
      error = function(e) e
    )

    if (
      inherits(
        lasso_cv,
        "error"
      )
    ) {

      diag_row$SkipReason <- paste0(
        "Panel LASSO error: ",
        conditionMessage(
          lasso_cv
        )
      )

      model_diag_parts[[
        diag_i
      ]] <- diag_row

      diag_i <- diag_i +
        1L

      next
    }

    elastic_cv <- tryCatch(
      cv.glmnet(
        x = Xmodel,
        y = y_dm,
        family =
          "gaussian",
        alpha =
          ELASTIC_NET_ALPHA,
        standardize =
          FALSE,
        intercept =
          FALSE,
        penalty.factor =
          penalty_factor,
        foldid =
          foldid,
        type.measure =
          "mse",
        nlambda =
          N_LAMBDA,
        lambda.min.ratio =
          LAMBDA_MIN_RATIO
      ),
      error = function(e) e
    )

    if (
      inherits(
        elastic_cv,
        "error"
      )
    ) {

      diag_row$SkipReason <- paste0(
        "Elastic Net error: ",
        conditionMessage(
          elastic_cv
        )
      )

      model_diag_parts[[
        diag_i
      ]] <- diag_row

      diag_i <- diag_i +
        1L

      next
    }

    # LASSO-native path rankings

    lasso_path <- extract_path_importance(
      cvfit =
        lasso_cv,
      predictor_ids =
        panel_ids
    ) |>
      rename(
        LassoPathEntered =
          PathEntered,
        LassoPathRank =
          PathRank,
        LassoEntryLambda =
          EntryLambda,
        LassoEntryLambdaRatio =
          EntryLambdaRatio,
        LassoPathNonzeroFraction =
          PathNonzeroFraction,
        LassoPathMaxAbsCoef =
          PathMaxAbsCoef
      )

    elastic_path <- extract_path_importance(
      cvfit =
        elastic_cv,
      predictor_ids =
        panel_ids
    ) |>
      rename(
        ElasticPathEntered =
          PathEntered,
        ElasticPathRank =
          PathRank,
        ElasticEntryLambda =
          EntryLambda,
        ElasticEntryLambdaRatio =
          EntryLambdaRatio,
        ElasticPathNonzeroFraction =
          PathNonzeroFraction,
        ElasticPathMaxAbsCoef =
          PathMaxAbsCoef
      )

    # CV-lambda diagnostics.
    lasso_coef_1se <- extract_predictor_coef(
      lasso_cv,
      "lambda.1se",
      panel_ids
    )

    lasso_coef_min <- extract_predictor_coef(
      lasso_cv,
      "lambda.min",
      panel_ids
    )

    elastic_coef_1se <- extract_predictor_coef(
      elastic_cv,
      "lambda.1se",
      panel_ids
    )

    elastic_coef_min <- extract_predictor_coef(
      elastic_cv,
      "lambda.min",
      panel_ids
    )

    lasso_sel_1se <- abs(
      lasso_coef_1se
    ) >
      COEF_TOL

    lasso_sel_min <- abs(
      lasso_coef_min
    ) >
      COEF_TOL

    elastic_sel_1se <- abs(
      elastic_coef_1se
    ) >
      COEF_TOL

    elastic_sel_min <- abs(
      elastic_coef_min
    ) >
      COEF_TOL

    # Partial R^2 after country FE + year FE + lag.
    standalone_r2 <- standalone_partial_r2_all(
      y_dm =
        y_dm,
      X =
        Xpred,
      controls =
        controls
    )

    names(
      standalone_r2
    ) <- panel_ids

    # Fixed-size post-LASSO Top-10 model based on path entry rank.
    top10_ids <- lasso_path |>
      filter(
        !is.na(
          LassoPathRank
        )
      ) |>
      arrange(
        LassoPathRank
      ) |>
      slice_head(
        n = 10
      ) |>
      pull(
        CandidateID
      )

    top10_idx <- match(
      top10_ids,
      panel_ids
    )

    top10_idx <- top10_idx[
      !is.na(
        top10_idx
      )
    ]

    top10_fit <- block_fit_stats(
      y_raw =
        y_raw,
      y_dm =
        y_dm,
      controls =
        controls,
      Xselected =
        if (
          length(
            top10_idx
          ) > 0
        ) {
          Xpred[
            ,
            top10_idx,
            drop = FALSE
          ]
        } else {
          NULL
        }
    )

    # Diagnostics.
    diag_row$LassoPathEntered <-
      sum(
        lasso_path$LassoPathEntered,
        na.rm = TRUE
      )

    diag_row$LassoTop10PathCount <-
      sum(
        lasso_path$LassoPathRank <= 10,
        na.rm = TRUE
      )

    diag_row$LassoSelected1SE <-
      sum(
        lasso_sel_1se
      )

    diag_row$LassoSelectedMin <-
      sum(
        lasso_sel_min
      )

    diag_row$ElasticPathEntered <-
      sum(
        elastic_path$ElasticPathEntered,
        na.rm = TRUE
      )

    diag_row$ElasticTop10PathCount <-
      sum(
        elastic_path$ElasticPathRank <= 10,
        na.rm = TRUE
      )

    diag_row$ElasticSelected1SE <-
      sum(
        elastic_sel_1se
      )

    diag_row$ElasticSelectedMin <-
      sum(
        elastic_sel_min
      )

    diag_row$LassoLambda1SE <-
      lasso_cv$lambda.1se

    diag_row$LassoLambdaMin <-
      lasso_cv$lambda.min

    diag_row$ElasticLambda1SE <-
      elastic_cv$lambda.1se

    diag_row$ElasticLambdaMin <-
      elastic_cv$lambda.min

    diag_row$LassoCV_MSE_1SE <-
      cv_mse_at(
        lasso_cv,
        lasso_cv$lambda.1se
      )

    diag_row$LassoCV_MSE_Min <-
      cv_mse_at(
        lasso_cv,
        lasso_cv$lambda.min
      )

    diag_row$ElasticCV_MSE_1SE <-
      cv_mse_at(
        elastic_cv,
        elastic_cv$lambda.1se
      )

    diag_row$ElasticCV_MSE_Min <-
      cv_mse_at(
        elastic_cv,
        elastic_cv$lambda.min
      )

    diag_row$BaselineR2 <-
      top10_fit$BaselineR2

    diag_row$LassoPathTop10R2 <-
      top10_fit$FullR2

    diag_row$LassoPathTop10DeltaR2 <-
      top10_fit$DeltaR2

    diag_row$LassoPathTop10PartialR2 <-
      top10_fit$PartialR2

    diag_row$LassoPathTop10RMSEImprovementPct <-
      top10_fit$RMSEImprovementPct

    diag_row$ModelRan <-
      TRUE

    model_diag_parts[[
      diag_i
    ]] <- diag_row

    diag_i <- diag_i +
      1L

    variable_rows <- data.frame(
      StartYear =
        sy,
      EndYear =
        END_YEAR,
      Outcome =
        outcome_name,
      HumanRight =
        unname(
          OUTCOME_LABELS[
            outcome_name
          ]
        ),
      CandidateID =
        panel_ids,
      PanelEligibleCountries =
        prep$eligible_countries,
      PanelEligibleRows =
        prep$eligible_rows,
      PredictorObservedValues =
        prep$observed_values,
      PredictorObservedRate =
        prep$observed_rate,
      PredictorOriginalSD =
        prep$original_sd,
      LassoSelected1SE =
        lasso_sel_1se,
      LassoCoef1SE =
        as.numeric(
          lasso_coef_1se
        ),
      LassoSelectedMin =
        lasso_sel_min,
      LassoCoefMin =
        as.numeric(
          lasso_coef_min
        ),
      ElasticSelected1SE =
        elastic_sel_1se,
      ElasticCoef1SE =
        as.numeric(
          elastic_coef_1se
        ),
      ElasticSelectedMin =
        elastic_sel_min,
      ElasticCoefMin =
        as.numeric(
          elastic_coef_min
        ),
      StandalonePartialR2 =
        as.numeric(
          standalone_r2[
            panel_ids
          ]
        ),
      stringsAsFactors =
        FALSE
    ) |>
      left_join(
        lasso_path,
        by =
          "CandidateID"
      ) |>
      left_join(
        elastic_path,
        by =
          "CandidateID"
      ) |>
      left_join(
        lookup,
        by =
          "CandidateID"
      )

    if (
      !is.null(
        country_lasso_support
      )
    ) {

      variable_rows <- variable_rows |>
        left_join(
          country_lasso_support |>
            filter(
              Outcome ==
                outcome_name
            ),
          by = c(
            "Outcome",
            "CandidateID"
          )
        )

    } else {

      variable_rows <- variable_rows |>
        mutate(
          CountryEligibleCountries =
            NA_integer_,
          CountrySelectedCountries =
            NA_integer_,
          CountrySelectionRate =
            NA_real_,
          CountryTop10Rate =
            NA_real_,
          CountryOutcomeRank =
            NA_real_
        )
    }

    window_variable_parts[[
      variable_i
    ]] <- variable_rows

    variable_i <- variable_i +
      1L

    cat(
      "    Panel predictors: ",
      format(
        length(
          panel_ids
        ),
        big.mark = ","
      ),
      " | LASSO path Top-10: ",
      length(
        top10_ids
      ),
      " | CV 1SE selected: ",
      sum(
        lasso_sel_1se
      ),
      " | CV min selected: ",
      sum(
        lasso_sel_min
      ),
      " | EN 1SE selected: ",
      sum(
        elastic_sel_1se
      ),
      "\n",
      sep = ""
    )

    rm(
      prep,
      Xpred,
      Xmodel,
      controls,
      lasso_cv,
      elastic_cv,
      variable_rows,
      lasso_path,
      elastic_path
    )

    invisible(
      gc()
    )
  }

  rm(
    wb_wide
  )

  invisible(
    gc()
  )
}

try(
  dbDisconnect(
    con,
    shutdown = TRUE
  ),
  silent = TRUE
)

# 4. ASSEMBLE WINDOW-LEVEL RESULTS

window_variables <- bind_rows(
  window_variable_parts
)

model_diagnostics <- bind_rows(
  model_diag_parts
)

if (
  nrow(
    window_variables
  ) == 0
) {
  stop(
    "No panel-LASSO results were produced. Review model diagnostics."
  )
}

write_csv(
  window_variables,
  file.path(
    OUT_DIR,
    "panel_lasso_window_variable_results.csv"
  )
)

write_csv(
  model_diagnostics,
  file.path(
    OUT_DIR,
    "panel_lasso_model_diagnostics.csv"
  )
)

# 5. TEMPORAL IMPORTANCE BY HUMAN-RIGHT VARIABLE

temporal_importance <- window_variables |>
  group_by(
    Outcome,
    HumanRight,
    CandidateID,
    SourceID,
    SourceName,
    SeriesCode,
    SeriesName,
    Unit,
    TopicNames
  ) |>
  summarise(
    WindowsPanelEligible =
      n_distinct(
        StartYear
      ),
    LassoPathWindows =
      sum(
        LassoPathEntered,
        na.rm = TRUE
      ),
    LassoPathTop10Windows =
      sum(
        LassoPathRank <= 10,
        na.rm = TRUE
      ),
    LassoPathTop20Windows =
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
    MedianLassoPathFraction =
      safe_median(
        LassoPathNonzeroFraction
      ),
    Lasso1SEWindows =
      sum(
        LassoSelected1SE,
        na.rm = TRUE
      ),
    LassoMinWindows =
      sum(
        LassoSelectedMin,
        na.rm = TRUE
      ),
    ElasticPathTop10Windows =
      sum(
        ElasticPathRank <= 10,
        na.rm = TRUE
      ),
    ElasticPathTop20Windows =
      sum(
        ElasticPathRank <= 20,
        na.rm = TRUE
      ),
    MedianElasticPathRank =
      safe_median(
        ElasticPathRank
      ),
    Elastic1SEWindows =
      sum(
        ElasticSelected1SE,
        na.rm = TRUE
      ),
    ElasticMinWindows =
      sum(
        ElasticSelectedMin,
        na.rm = TRUE
      ),
    MedianAbsLassoCoefMin =
      safe_median(
        abs(
          LassoCoefMin[
            LassoSelectedMin
          ]
        )
      ),
    MedianStandalonePartialR2 =
      safe_median(
        StandalonePartialR2
      ),
    MaxStandalonePartialR2 =
      safe_max(
        StandalonePartialR2
      ),
    MedianPanelEligibleCountries =
      safe_median(
        PanelEligibleCountries
      ),
    MedianPredictorObservedRate =
      safe_median(
        PredictorObservedRate
      ),
    MedianCountrySelectionRate =
      safe_median(
        CountrySelectionRate
      ),
    MedianCountryTop10Rate =
      safe_median(
        CountryTop10Rate
      ),
    MedianCountryOutcomeRank =
      safe_median(
        CountryOutcomeRank
      ),
    .groups = "drop"
  ) |>
  # Keep variables that appeared somewhere on the primary LASSO path.
  filter(
    LassoPathWindows > 0
  ) |>
  group_by(
    Outcome
  ) |>
  arrange(
    # PRIMARY: stable LASSO path importance across time.
    desc(
      LassoPathTop20Windows
    ),
    desc(
      LassoPathTop10Windows
    ),
    MedianLassoPathRank,
    desc(
      MedianLassoEntryLambdaRatio
    ),

    # Correlated-predictor robustness.
    desc(
      ElasticPathTop20Windows
    ),
    desc(
      ElasticPathTop10Windows
    ),

    # CV diagnostics / previous country-level evidence.
    desc(
      LassoMinWindows
    ),
    desc(
      MedianCountrySelectionRate
    ),

    # Explanatory magnitude only AFTER LASSO-based ranking criteria.
    desc(
      MedianStandalonePartialR2
    ),
    desc(
      MedianAbsLassoCoefMin
    ),

    SeriesName,
    .by_group = TRUE
  ) |>
  mutate(
    ImportanceRank =
      row_number(),
    StableTop20 =
      LassoPathTop20Windows >= 3,
    StableTop10 =
      LassoPathTop10Windows >= 3,
    CrossMethodTop20 =
      LassoPathTop20Windows >= 3 &
        ElasticPathTop20Windows >= 3
  ) |>
  ungroup() |>
  mutate(
    Outcome = factor(
      Outcome,
      levels =
        OUTCOME_ORDER
    )
  ) |>
  arrange(
    Outcome,
    ImportanceRank
  ) |>
  mutate(
    Outcome =
      as.character(
        Outcome
      )
  )

write_csv(
  temporal_importance,
  file.path(
    OUT_DIR,
    "panel_lasso_temporal_importance_rankings.csv"
  )
)

# 6. TOP 10 / TOP 3 TABLES

top10 <- temporal_importance |>
  filter(
    ImportanceRank <= 10
  ) |>
  arrange(
    factor(
      Outcome,
      levels =
        OUTCOME_ORDER
    ),
    ImportanceRank
  )

write_csv(
  top10,
  file.path(
    OUT_DIR,
    "panel_lasso_top10_by_human_right.csv"
  )
)

top3_long <- temporal_importance |>
  filter(
    ImportanceRank <= 3
  ) |>
  mutate(
    PredictorColumn =
      paste0(
        "Predictor ",
        ImportanceRank
      ),
    PredictorCell =
      paste0(
        SeriesName,
        " (partial R² ",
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
        "; LASSO Top-20 ",
        LassoPathTop20Windows,
        "/4; EN Top-20 ",
        ElasticPathTop20Windows,
        "/4)"
      )
  )

top3_slide <- top3_long |>
  select(
    Code =
      Outcome,
    HumanRight,
    PredictorColumn,
    PredictorCell
  ) |>
  pivot_wider(
    names_from =
      PredictorColumn,
    values_from =
      PredictorCell
  ) |>
  mutate(
    Code = factor(
      Code,
      levels =
        OUTCOME_ORDER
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
  ) |>
  select(
    Code,
    `Human Right`,
    `Predictor 1`,
    `Predictor 2`,
    `Predictor 3`
  )

write_csv(
  top3_slide,
  file.path(
    OUT_DIR,
    "panel_lasso_top3_slide_table.csv"
  )
)

# 7. CROSS-OUTCOME SUMMARY

cross_outcome <- temporal_importance |>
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
    OutcomesRanked =
      n_distinct(
        Outcome
      ),
    OutcomeTop3Count =
      sum(
        ImportanceRank <= 3
      ),
    OutcomeTop10Count =
      sum(
        ImportanceRank <= 10
      ),
    TotalLassoTop20Windows =
      sum(
        LassoPathTop20Windows
      ),
    TotalLassoTop10Windows =
      sum(
        LassoPathTop10Windows
      ),
    TotalElasticTop20Windows =
      sum(
        ElasticPathTop20Windows
      ),
    MedianOutcomeImportanceRank =
      safe_median(
        ImportanceRank
      ),
    MedianStandalonePartialR2 =
      safe_median(
        MedianStandalonePartialR2
      ),
    MedianCountrySelectionRate =
      safe_median(
        MedianCountrySelectionRate
      ),
    .groups = "drop"
  ) |>
  arrange(
    desc(
      OutcomeTop3Count
    ),
    desc(
      OutcomeTop10Count
    ),
    desc(
      TotalLassoTop20Windows
    ),
    desc(
      TotalLassoTop10Windows
    ),
    desc(
      TotalElasticTop20Windows
    ),
    desc(
      MedianCountrySelectionRate
    ),
    desc(
      MedianStandalonePartialR2
    ),
    SeriesName
  ) |>
  mutate(
    CrossOutcomeImportanceRank =
      row_number()
  )

write_csv(
  cross_outcome,
  file.path(
    OUT_DIR,
    "panel_lasso_cross_outcome_summary.csv"
  )
)

# 8. EXCEL WORKBOOK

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

add_table_sheet <- function(
    wb,
    sheet_name,
    x,
    widths = 18) {

  addWorksheet(
    wb,
    sheet_name
  )

  writeData(
    wb,
    sheet_name,
    x
  )

  if (
    ncol(
      x
    ) > 0
  ) {

    addStyle(
      wb,
      sheet_name,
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
      sheet_name,
      cols =
        seq_len(
          ncol(
            x
          )
        ),
      widths =
        widths
    )
  }

  freezePane(
    wb,
    sheet_name,
    firstRow =
      TRUE
  )
}


add_table_sheet(
  wb,
  "Top 3 by Human Right",
  top3_slide,
  widths = 18
)

setColWidths(
  wb,
  "Top 3 by Human Right",
  cols = 1,
  widths = 13
)

setColWidths(
  wb,
  "Top 3 by Human Right",
  cols = 2,
  widths = 32
)

setColWidths(
  wb,
  "Top 3 by Human Right",
  cols = 3:5,
  widths = 62
)


add_table_sheet(
  wb,
  "Top 10 by Human Right",
  top10
)

if (
  "SeriesName" %in%
    names(
      top10
    )
) {

  setColWidths(
    wb,
    "Top 10 by Human Right",
    cols =
      which(
        names(
          top10
        ) ==
          "SeriesName"
      ),
    widths = 55
  )
}


add_table_sheet(
  wb,
  "Importance Rankings",
  temporal_importance
)

if (
  "SeriesName" %in%
    names(
      temporal_importance
    )
) {

  setColWidths(
    wb,
    "Importance Rankings",
    cols =
      which(
        names(
          temporal_importance
        ) ==
          "SeriesName"
      ),
    widths = 55
  )
}


add_table_sheet(
  wb,
  "Model Diagnostics",
  model_diagnostics
)


add_table_sheet(
  wb,
  "Cross Outcome",
  cross_outcome
)


method <- data.frame(
  Item = c(
    "Primary unit",
    "Primary discovery model",
    "Country effects",
    "Year effects",
    "Lagged outcome",
    "Penalized variables",
    "Global coverage screen",
    "Within-country predictor screen",
    "Panel predictor screen",
    "Missing values",
    "Scaling",
    "CV folds",
    "Why not year-block CV",
    "Primary ranking",
    "lambda.1se",
    "lambda.min",
    "Elastic Net",
    "Partial R2",
    "Country-specific LASSO",
    "Interpretation"
  ),
  Detail = c(
    "One pooled model for each human-right outcome in each of four temporal windows.",
    "Gaussian LASSO (alpha=1) with hundreds of eligible WDI predictors competing simultaneously.",
    "Absorbed by within-country demeaning.",
    "Explicit unpenalized year fixed effects after the country within transformation.",
    "Consecutive-year lagged CIRIGHTS outcome, unpenalized.",
    "Only World Bank predictors receive the L1 penalty.",
    paste0(
      "Existing window-specific <= ",
      MAX_GLOBAL_MISSING_PCT,
      "% global missingness screen."
    ),
    paste0(
      "Within a country: >= ",
      round(
        100 *
          MIN_COUNTRY_COVERAGE
      ),
      "% coverage, >= ",
      MIN_PREDICTOR_OBS,
      " observations, and variation."
    ),
    paste0(
      "Predictor must be informative in >= ",
      MIN_PANEL_COUNTRIES,
      " countries and >= ",
      MIN_PANEL_ROWS,
      " pooled rows."
    ),
    "Country-mean imputation after the country eligibility screen; after country demeaning the imputed deviation is zero.",
    "World Bank predictors are standardized after country demeaning; glmnet standardization is then turned off.",
    paste0(
      CV_FOLDS,
      "-fold year-stratified CV: each sufficiently populated year contributes observations to each fold."
    ),
    "With explicit year fixed effects, holding an entire year out would leave that year's unpenalized year effect unidentified in training.",
    "LASSO regularization-path entry: repeated Top-10/Top-20 path appearances across windows are primary. This avoids forcing either the often-empty lambda.1se model or the very dense lambda.min model to define importance.",
    "Retained as the strict conservative CV diagnostic. Zero selections are allowed and informative.",
    "Retained as the minimum-CV-error diagnostic; it is not the primary rank because it can select hundreds of variables.",
    paste0(
      "Elastic Net alpha=",
      ELASTIC_NET_ALPHA,
      " on the identical panel and folds; used to test correlated-predictor robustness."
    ),
    "Standalone incremental explanatory contribution after country FE + year FE + lagged outcome. Used after LASSO ranking, not for variable selection.",
    "Prior country-specific broad-LASSO selection rates and ranks are joined as geographic/cross-country stability evidence; those models are not rerun.",
    "Exploratory/predictive variable importance only; not a causal estimate and not a formal spatial-lag model."
  ),
  stringsAsFactors =
    FALSE
)

add_table_sheet(
  wb,
  "Method",
  method
)

setColWidths(
  wb,
  "Method",
  cols = 1,
  widths = 30
)

setColWidths(
  wb,
  "Method",
  cols = 2,
  widths = 110
)


xlsx_path <- file.path(
  OUT_DIR,
  "Panel_LASSO_By_Human_Right_TWOWAY_FE_NONGOV.xlsx"
)

saveWorkbook(
  wb,
  xlsx_path,
  overwrite = TRUE
)

# 9. CONSOLE SUMMARY

cat(
  "\n",
  paste(
    rep(
      "=",
      72
    ),
    collapse = ""
  ),
  "\n",
  sep = ""
)

cat(
  "TWO-WAY FE PANEL LASSO — NON-GOVERNANCE SENSITIVITY COMPLETE\n"
)

cat(
  paste(
    rep(
      "=",
      72
    ),
    collapse = ""
  ),
  "\n",
  sep = ""
)

cat(
  "Output folder:\n",
  OUT_DIR,
  "\n\n",
  sep = ""
)

cat(
  "Workbook:\n",
  xlsx_path,
  "\n\n",
  sep = ""
)

cat(
  "TOP 3 BY HUMAN RIGHT:\n"
)

# Use print.data.frame-compatible arguments only.
print(
  as.data.frame(
    top3_slide
  ),
  row.names = FALSE
)

cat(
  "\nMODEL RUN SUMMARY:\n"
)

model_run_summary <- model_diagnostics |>
  count(
    ModelRan,
    SkipReason,
    name =
      "Models"
  ) |>
  arrange(
    desc(
      ModelRan
    ),
    desc(
      Models
    )
  )

print(
  as.data.frame(
    model_run_summary
  ),
  row.names = FALSE
)

cat(
  "\nLAMBDA.1SE DIAGNOSTIC:\n"
)

one_se_summary <- model_diagnostics |>
  filter(
    ModelRan
  ) |>
  summarise(
    Models =
      n(),
    ModelsWithZeroLasso1SE =
      sum(
        LassoSelected1SE == 0,
        na.rm = TRUE
      ),
    MedianLasso1SESelected =
      median(
        LassoSelected1SE,
        na.rm = TRUE
      ),
    MedianLassoMinSelected =
      median(
        LassoSelectedMin,
        na.rm = TRUE
      )
  )

print(
  as.data.frame(
    one_se_summary
  ),
  row.names = FALSE
)

cat(
  "\nInterpretation:\n",
  "  - Primary discovery = TWO-WAY-FE panel LASSO regularization-path rank.\n",
  "  - Elastic Net = correlated-predictor robustness.\n",
  "  - Existing country LASSOs = geographic/cross-country robustness.\n",
  "  - Partial R^2 = post-LASSO explanatory magnitude.\n",
  "  - lambda.1se / lambda.min remain diagnostics rather than the final ranking rule.\n",
  sep = ""
)
