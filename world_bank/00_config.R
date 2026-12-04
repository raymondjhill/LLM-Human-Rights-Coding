# 00_config.R
# Broad World Bank -> 15 CIRIGHTS analysis.
#
# Default broad universe = ALL indicators in World Development Indicators
# (World Bank API source 2), without a gender/topic relevance filter.
#
# After Phase 1 inventory you may change WB_SOURCE_MODE to "CUSTOM" or
# "ALL_DATA_SOURCES", but the WDI run is the recommended first broad model.

END_YEAR <- 2022L
START_YEARS <- c(1981L, 1991L, 2001L, 2011L)

# ---------------- World Bank universe ----------------
WB_SOURCE_MODE <- "WDI"
# Allowed:
#   "WDI"              -> World Development Indicators only (Source 2)
#   "CUSTOM"           -> source IDs listed in WB_CUSTOM_SOURCE_IDS
#   "ALL_DATA_SOURCES" -> every API source marked dataavailability = Y
#
# WARNING: ALL_DATA_SOURCES can approach the full World Bank Indicators API
# universe and may contain source-specific duplicates of the same series code.
WB_CUSTOM_SOURCE_IDS <- c(2L)

# There is NO substantive gender/topic filter by default.
# Optional regex exclusions can be added later after inventory review.
EXCLUDE_NAME_REGEX <- NA_character_
EXCLUDE_CODE_REGEX <- NA_character_

# ---------------- Coverage/model rules ----------------
# Inherited from the completed restricted analysis so broad/restricted results
# remain methodologically comparable.
MAX_GLOBAL_MISSING_PCT <- 70
MIN_COUNTRY_COVERAGE <- 0.70
MIN_MODEL_N <- 10L
MIN_PREDICTOR_OBS <- 8L
MIN_PREDICTORS <- 2L

USE_UNPENALIZED_LAG <- TRUE
N_LAMBDA <- 100L
LAMBDA_MIN_RATIO <- 0.01
ZERO_TOL <- 1e-10

# ---------------- Download behavior ----------------
WB_API_BASE <- "https://api.worldbank.org/v2"
DOWNLOAD_RETRIES <- 3L
API_PAUSE_SECONDS <- 0.05

# Inf = all candidates. Change to e.g. 25 for a small pipeline test.
DOWNLOAD_LIMIT <- Inf

# Temporary indicator ZIPs are deleted after ingestion by default.
KEEP_RAW_ZIPS <- FALSE

# Existing successful downloads are skipped on rerun.
RETRY_PREVIOUS_ERRORS <- TRUE

# ---------------- Storage ----------------
DUCKDB_FILE <- file.path("data", "world_bank_master.duckdb")
DOWNLOAD_LOG_FILE <- file.path("data", "metadata", "download_status.csv")

# Full country-level LASSO path detail can become very large with a broad
# candidate universe. Default keeps only diagnostics, country Top 10s, and
# aggregate rankings. Set TRUE only if the detailed audit table is needed.
SAVE_FULL_COUNTRY_PATH_DETAIL <- FALSE

# ---------------- CIRIGHTS ----------------
CIRIGHTS_FILE <- file.path(
  "input",
  "cirights_v3.12.10.24(20260810-182703).xlsx"
)

# The final compact table ranks predictors using median Partial R^2 across
# temporal windows in which the variable was successfully evaluated.
TOP3_MIN_WINDOWS <- 1L

BROAD_CONFIG_LOADED <- TRUE
