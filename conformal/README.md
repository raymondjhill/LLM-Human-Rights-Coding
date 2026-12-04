# Ordinal conformal recalibration

Run from the GitHub repository root with Python 3 and numpy and pandas installed (the repository's existing Python requirements cover these dependencies).

```powershell
python .\conformal\recalibrate.py --data "..\extracted_zenodo" --out "calibration_checks"
```

`--data` points to the extracted Zenodo archive root, containing `01_Dataset` and `04_Calibration`. `--out` is a separate output directory. No inputs are modified. The script exits with code 1 if any comparison fails.

The script recalculates CP0 and CP1 thresholds from archived gold labels and conformal point predictions (one copy per observation), using the finite-sample absolute-error quantile, indicator-level fallback below 50 calibration observations, held-out-year validation, fixed 2004–2007 test calibration, and trailing ten-calendar-year rolling calibration. It independently regenerates the experimental prediction sets and checks thresholds and calibration counts.

For documentary reconstruction it recalculates thresholds and support counts from the closest ten available residual years, excluding the target year and preferring earlier years on ties. For temporal reconstruction it orients each archived endpoint pair in both directions (PRIOR and FUTURE), recomputes the five-level calibration hierarchy, and checks every archived stratum's source, sample size and threshold. Finally it checks the ordinal set geometry of all released reconstruction cells against their archived point scores and thresholds. Independent regeneration of temporal anchors and linkage of temporal strata to individual targets is handled by `reconstruction/rebuild.py`. Original inference and residual-generation procedures are separate upstream workflows.

Expected check counts for the staged manuscript archive: 7,368 experimental thresholds; 594,114 experimental sets; 1,561 temporal strata; 23,051 documentary target thresholds; 28,762 reconstruction set-geometry checks. All matched in the execution test. Output CSVs are generated locally and need not be deposited in the public repositories.
