# Reconstruct the 1977–2024 panel

`rebuild.py` merges the original human-coded data, archived B4 point predictions and temporal anchors using the reporting-unit eligibility registry. It creates the extended ordinal dataset and its 90% conformal prediction sets, including the strict higher-priority review flags.

## Inputs

- `--data`: root of the extracted Zenodo archive, containing `01_Dataset`, `04_Calibration` and `06_Provenance`.
- `--ciri`: the original `ciri_all_observed.csv` used in the experiments.
- `--cirights`: the original `cirights_v3.12.10.24.xlsx` workbook.
- `--b4` (optional): a CSV of archived documentary point predictions, with columns `ciri_code`, `year`, `variable`, and `b4_point`. Supply source-backed predictions only, with unique observation keys. Without this argument, the script reuses the released B4 point scores from `01_Dataset/CIRIGHTS_1977_2024.csv`; it does not use released human scores or temporal fallback scores as inputs.
- `--out`: a separate output directory.
- `--verify` (optional): compare the reconstructed files with the released dataset and prediction sets; raise an error if they disagree.

Install the repository's Python requirements before running the script. The original CIRI and CIRIGHTS source files must be obtained separately under their applicable source terms.

## Run

From the repository root, adjust the example paths to your local files:

```text
python reconstruction/rebuild.py --data ../01_Zenodo --ciri /path/to/ciri_all_observed.csv --cirights /path/to/cirights_v3.12.10.24.xlsx --out ../rebuilt --verify
```

To start with archived inference outputs instead of the released B4 scores, add `--b4 /path/to/documentary_points.csv`.

The script creates `CIRIGHTS_1977_2024.csv` and `CIRIGHTS_CP90.csv` in the output directory. It does not overwrite the release dataset.

## Reconstruction rules

The 13 comparable indicators prefer valid CIRIGHTS scores over CIRI scores where both exist. Legacy WORKER uses the comparable CIRI series through 2011; WOSOC uses CIRI through 2011 and the revised CIRIGHTS measure from 2012 through 2022. Only the retained reporting-unit years are included. Valid human scores take precedence over reconstruction. A missing cell uses an available documentary estimate; otherwise it uses the latest earlier human score, or the earliest later human score if no earlier score exists. The two partially retained reporting-unit years in the eligibility registry retain their non-documentary fallback cells and withhold the 13 documentary scores each.

Documentary conformal radii are recalculated from the archived residuals, using the nearest ten available calibration years excluding the target year, with earlier years preferred in ties. The predicted-score stratum requires at least 50 calibration observations; otherwise indicator-level calibration is used. Temporal radii are selected from the released temporal threshold table using the independently reconstructed anchor, direction and gap. The conformal recalibration workflow in `conformal/recalibrate.py` separately verifies these thresholds from the calibration residual records. A documentary score is flagged for higher-priority review when it disagrees with a singleton temporal prediction set.

## Reproduction scope

This is a CPU-based reconstruction from saved inference outputs, not a rerun of model inference. The release verification compares every observation and all uncertainty fields, treating equivalent archived calibration-source labels and permutations of the same calibration years as equivalent. Rebuilt files use consistent calibration-source labels and ascending calibration-year order. The numerical data and set membership are unchanged.

Verification using the original human-coded sources and the pre-release archived B4 point predictions reproduced 133,980 panel rows, 28,762 uncertainty sets and 212 higher-priority review flags. The cached-inference workflow requires the Zenodo archive and the original CIRI and CIRIGHTS inputs specified above.
