# Large language models for longitudinal human-rights coding

Code for the CIRIGHTS evaluation, uncertainty and data reconstruction study. 

## Reproduce the reported results without GPU inference

Download the accompanying [Zenodo data archive](https://doi.org/10.5281/zenodo.24806996) and extract it into a directory. From this repository, using Python 3.13.5 (the tested environment):

```sh
python -m pip install -r requirements.txt
python reproduce_results.py --data /path/to/extracted/zenodo --out results
```

On Windows, `--data` and `--out` may be ordinary quoted Windows paths. The script does not change the input data or download any external material. It writes CSV summaries and rolling accuracy plots to the specified output directory. The plots reproduce the numerical series, not necessarily the manuscript's exact visual formatting.

| Results | Output files in `results/` |
|---|---|
| Main Tables 2–3 | `table2_validation.csv`, `table3_test.csv` |
| Model comparison and rolling figures | `B2_model_selection.csv`, `rolling_accuracy.csv`, `rolling_B2.png`, `rolling_B4.png` |
| Main Table 4 | `table4_CP1.csv` |
| Main Tables 5–6 and persistence | `table5_review.csv`, `table6_examples.csv`, `persistence.csv` |
| Main Table 7 | `table7_database.csv`, `table7_period_counts.csv` |
| Main Tables 8–10 | `table8_overall_predictors.csv`, `table9_leading_predictors.csv`, `table10_performance.csv` |
| S1–S4 | `S1_transitions.csv`, `S2_source_coverage.csv`, `S3_regions.csv`, `S3_temporal.csv`, `S4_CP0_CP1.csv`, `S4_set_sizes.csv`, `S4_calibration_groups.csv` |
| S5 | `S5_paired_comparisons.csv` |
| S6 | `masking_expanded.csv`, `masking_pilot.csv` |

Accuracy counts missing validation/test predictions as incorrect; MAE, macro-F1 and quadratic-weighted kappa use valid predictions. Macro-F1 and kappa are averaged across indicators. Rolling single-model point results use the available predictions per model. Conformal and review analyses use their distinct archived point-prediction policies. Paired comparisons use country resampling (10,000 replications, seed 20261123), finite-cluster-corrected country/year variance, and an exact two-sided McNemar test. New bootstrap samples can produce slightly different percentile bounds from the original manuscript. The S5 script calculates the principal paired comparisons and the three supporting Mixtral and Qwen2.5 validation contrasts using the supplied validation columns. The region lookup is the recovered study classification with explicit country-name aliases in the analysis script.

Table 6's quantitative example rows can be retrieved, but the documentary summaries require inspection of the original reports. Table 8 and Table 9 are reproduced from the archived rankings and Table 10 from the model diagnostics. The source-coverage summary is inventory coverage, not a guarantee of documentary suitability. This script summarizes stored conformal sets. The separate workflows below recalculate calibration and reconstruct the database.

## Recalculate conformal thresholds and reconstruct the database

```sh
python conformal/recalibrate.py --data /path/to/extracted/zenodo --out calibration_checks
```

See `conformal/README.md` for calibration scope and `reconstruction/README.md` for the original human-coded inputs and reconstruction command. Both operate on saved predictions and do not require a GPU.

## Repeat LLM inference

See `llm_evaluation/README.md` for prompt builders, period-specific inputs, and GPU runners. End-to-end inference requires the original documentary and historical inputs, model snapshots and compatible GPU software. Exact prompt equivalence and GPU execution have not been established for the portable layout.

## Refit the World Bank analysis

See `world_bank/README.md`. The R estimation scripts use the final historical outcome rule and the original World Bank snapshot and coverage/support tables. The snapshot is not duplicated in this code package.

## Data and licensing

The associated dataset and numerical research outputs are available at https://doi.org/10.5281/zenodo.24806996. The documentary prompt benchmark is not distributed. Original inputs needed for upstream inference and exact World Bank refits are not bundled; obtain them separately where permitted by their respective rights holders. Third-party data, model weights, coding guidelines and report text are subject to their own terms. See the Zenodo archive for dataset licensing and attribution.

The author-owned research code is released under the [MIT License](LICENSE). This license does not grant rights to third-party materials or change the licensing of the associated Zenodo dataset.
