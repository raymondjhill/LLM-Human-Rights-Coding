# World Bank estimation

These are the recovered original R scripts supporting the panel LASSO/Elastic Net analysis. Run the commands from this directory (or copy the scripts into a clean project with the same relative input layout). R 4.4.3 was used in the verified Windows refit. The principal packages in that refit were DBI 1.3.0, duckdb 1.5.2, dplyr 1.2.1, tidyr 1.3.2, readr 2.2.0, glmnet 4.1-10 and openxlsx 4.2.8.1.

Required for the pooled refit:

- `data/world_bank_master.duckdb`: the original World Bank snapshot, not a fresh API download.
- `data/cirights_15_outcomes_long.rds`: the prepared historical-eligibility-corrected human-coded outcome input.
- `data/metadata/broad_predictor_coverage_{1981,1991,2001,2011}_2022.csv`: the four original coverage files.
- `outputs/start_{1981,1991,2001,2011}/outcome_predictor_rankings.csv`: the original country-specific support results. These must be supplied for exact reproduction of rankings with the country-level robustness signals.

The braces above denote four separate paths. Data inputs are not bundled in this code repository. Exact archived snapshots and support files are required for exact refitting and are not distributed here.

```sh
Rscript --vanilla 00_install_packages.R
Rscript --vanilla RUN_PANEL_LASSO_BY_HUMAN_RIGHT_TWOWAY_FE.R
Rscript --vanilla RUN_PANEL_LASSO_BY_HUMAN_RIGHT_TWOWAY_FE_NONGOV.R
Rscript --vanilla BUILD_UNRESTRICTED_VS_NONGOV_LASSO_COMPARISON.R
```

The included `01`–`06` scripts document the original data acquisition, preparation, screening and country-level models. These are not needed for a refit with the preserved inputs. A current API download may yield different data. If reconstructing the outcome input from the *original uncorrected* prepared RDS, use `correct_historical_outcomes.R` on a copy first; do not use that script on an already corrected input. It applies the historical South Sudan WOSOC exclusion and lag rule. All output folders are relative to the working directory. The R scripts were previously tested against the preserved project; the portable folder layout here has not been independently refitted.

## Source attribution and access

World Bank: World Development Indicators (WDI): original indicator providers as identified in the series metadata. The study used an archived data snapshot. Indicator names, codes and source identifiers are retained in the result tables. The released tables contain estimated statistics and descriptive series metadata, not the raw country-year predictor values.

- Data access: https://databank.worldbank.org/source/world-development-indicators
- Indicator documentation: https://data.worldbank.org/indicator
- Dataset terms: https://www.worldbank.org/ext/en/legal/terms-conditions/datasets

World Bank datasets are generally licensed under CC BY 4.0, subject to the additional dataset terms and source-specific exceptions. Cite the original providers where applicable. The original data acquisition and screening scripts are included in this directory. A current download may differ from the study snapshot; exact refitting requires the archived inputs specified in the code documentation.
