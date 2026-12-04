#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook

TARGET_YEARS = list(range(2012, 2023))
TARGET_VARS = [
    "DISAP", "KILL", "POLPRIS", "TORT", "ASSN", "WORKER", "SPEECH",
    "FORMOV_H", "DOMMOV_H", "RELFRE_H", "ELECSD", "WECON", "WOPOL",
    "WOSOC", "INJUD",
]
MAX_SCORE = {
    "DISAP": 2, "KILL": 2, "POLPRIS": 2, "TORT": 2, "ASSN": 2,
    "WORKER": 2, "SPEECH": 2, "FORMOV_H": 2, "DOMMOV_H": 2,
    "RELFRE_H": 2, "ELECSD": 2, "WECON": 3, "WOPOL": 3,
    "WOSOC": 3, "INJUD": 2,
}
DIRECT_MAP = {
    "DISAP": "Disappearances",
    "KILL": "Extrajudicial Killings",
    "POLPRIS": "Political Imprisonment",
    "TORT": "Torture",
    "ASSN": "Freedom of Assembly and Association",
    "SPEECH": "Freedom of Speech",
    "FORMOV_H": "Freedom of Foreign Movement",
    "DOMMOV_H": "Freedom of Domestic Movement",
    "RELFRE_H": "Religious Freedom",
    "ELECSD": "Electoral Self-determination",
    "WECON": "Women's Economic Rights",
    "WOPOL": "Women's Political Rights",
    "WOSOC": "Women's Social Rights",
    "INJUD": "Judicial Independence",
}
NATIVE_WORKER = [
    "Union Rights", "Collective Bargaining", "Limitations on Work Hours",
    "Forced Labor", "Child Labor", "Minimum Wage",
    "Occupational Safety and Health", "Worker Rights Practice Index",
]
META_MAP = {
    "ciri": "CIRI", "cow": "COW", "polity": "POLITY", "unctry": "UNCTRY",
    "unreg": "UNREG", "unsubreg": "UNSUBREG",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_workbook(path: Path) -> pd.DataFrame:
    wb = load_workbook(path, read_only=True, data_only=True)
    if len(wb.sheetnames) != 1:
        raise ValueError(f"Expected one worksheet, found {wb.sheetnames}")
    ws = wb[wb.sheetnames[0]]
    rows = ws.iter_rows(values_only=True)
    headers = next(rows)
    if len(headers) != len(set(headers)):
        raise ValueError("Workbook has duplicate column headers")
    return pd.DataFrame(rows, columns=headers)


def numeric_int_or_na(s: pd.Series) -> pd.Series:
    x = pd.to_numeric(s, errors="coerce")
    bad = x.notna() & ((x % 1) != 0)
    if bad.any():
        raise ValueError(f"Non-integer values found: {sorted(x[bad].unique())[:10]}")
    return x.astype("Int64")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workbook", required=True)
    ap.add_argument("--base-context", required=True)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()

    workbook = Path(args.workbook).resolve()
    base_path = Path(args.base_context).resolve()
    root = Path(args.root).resolve()
    audit_dir = root / "audits"
    target_dir = root / "data" / "targets_metadata"
    gold_dir = root / "data" / "gold_escrow"
    audit_dir.mkdir(parents=True, exist_ok=True)
    target_dir.mkdir(parents=True, exist_ok=True)
    gold_dir.mkdir(parents=True, exist_ok=True)

    df = read_workbook(workbook)
    required = {"country", "year", *META_MAP.keys(), *DIRECT_MAP.values(), *NATIVE_WORKER}
    missing = sorted(required - set(df.columns))
    if missing:
        raise ValueError(f"Workbook missing required columns: {missing}")

    df["country"] = df["country"].astype(str).str.strip()
    df["year"] = numeric_int_or_na(df["year"])
    df["ciri"] = numeric_int_or_na(df["ciri"])
    if df[["country", "year"]].duplicated().any():
        dup = df[df[["country", "year"]].duplicated(False)][["country", "year"]]
        raise ValueError(f"Duplicate country-years: {dup.head(20).to_dict('records')}")

    base = pd.read_csv(base_path)
    needed_base = {"CTRY", "YEAR", "CIRI", *TARGET_VARS}
    missing_base = sorted(needed_base - set(base.columns))
    if missing_base:
        raise ValueError(f"Base context missing columns: {missing_base}")
    base["CTRY"] = base["CTRY"].astype(str).str.strip()
    base["YEAR"] = numeric_int_or_na(base["YEAR"])
    base["CIRI"] = numeric_int_or_na(base["CIRI"])
    if int(base["YEAR"].max()) != 2011 or int(base["YEAR"].min()) != 1981:
        raise ValueError("Base context must cover 1981-2011 exactly")
    if base[["CTRY", "YEAR"]].duplicated().any():
        raise ValueError("Base context has duplicate CTRY/YEAR rows")

    latest_names = (
        base.dropna(subset=["CIRI"])
        .sort_values(["CIRI", "YEAR"])
        .groupby("CIRI", as_index=False)
        .tail(1)[["CIRI", "CTRY"]]
        .rename(columns={"CTRY": "B2_CTRY"})
    )

    target_all = df[df["year"].isin(TARGET_YEARS)].copy()
    actual_years = sorted(int(x) for x in target_all["year"].dropna().unique())
    if actual_years != TARGET_YEARS:
        raise ValueError(f"Expected target years {TARGET_YEARS}, found {actual_years}")

    annual_rows = []
    name_rows = []
    for year in TARGET_YEARS:
        y = target_all[target_all["year"] == year].copy()
        if len(y) != 195 or y["country"].nunique() != 195:
            raise ValueError(f"Year {year} expected 195 unique countries; rows={len(y)} unique={y['country'].nunique()}")
        y = y.merge(latest_names, left_on="ciri", right_on="CIRI", how="left", validate="many_to_one")
        if y["B2_CTRY"].isna().any():
            bad = y[y["B2_CTRY"].isna()][["country", "ciri"]]
            raise ValueError(f"No historical B2 name for: {bad.to_dict('records')}")
        y["CTRY"] = y["B2_CTRY"]
        y["CIRIGHTS_CTRY"] = y["country"]
        y["YEAR"] = y["year"].astype(int)
        for src, dst in META_MAP.items():
            y[dst] = y[src]

        metadata_cols = ["CTRY", "CIRIGHTS_CTRY", "YEAR", "CIRI", "COW", "POLITY", "UNCTRY", "UNREG", "UNSUBREG"]
        metadata = y[metadata_cols].sort_values(["CTRY", "YEAR"]).reset_index(drop=True)
        target_path = target_dir / f"target_{year}_metadata.csv"
        metadata.to_csv(target_path, index=False)

        gold = metadata.copy()
        yy = y.set_index(["CTRY", "YEAR"])
        for var in TARGET_VARS:
            if var == "WORKER":
                gold[var] = pd.Series([pd.NA] * len(gold), dtype="Int64")
                continue
            src = DIRECT_MAP[var]
            vals = numeric_int_or_na(yy.loc[list(zip(gold["CTRY"], gold["YEAR"])), src].reset_index(drop=True))
            invalid = vals.notna() & ~vals.between(0, MAX_SCORE[var])
            if invalid.any():
                raise ValueError(f"{year} {var} has out-of-range values: {sorted(vals[invalid].unique())}")
            gold[var] = vals
        for col in NATIVE_WORKER:
            safe = "CIRIGHTS_" + col.upper().replace(" ", "_")
            gold[safe] = yy.loc[list(zip(gold["CTRY"], gold["YEAR"])), col].reset_index(drop=True)
        gold_path = gold_dir / f"gold_{year}.csv"
        gold.to_csv(gold_path, index=False)
        os.chmod(gold_path, 0o400)

        changed = metadata[metadata["CTRY"] != metadata["CIRIGHTS_CTRY"]]
        for r in changed.itertuples(index=False):
            name_rows.append({"year": year, "ciri": r.CIRI, "b2_country": r.CTRY, "cirights_country": r.CIRIGHTS_CTRY})
        row = {"year": year, "rows": len(gold), "unique_countries": gold["CIRI"].nunique()}
        for var in TARGET_VARS:
            row[f"{var}_observed"] = int(gold[var].notna().sum())
        annual_rows.append(row)

    annual = pd.DataFrame(annual_rows)
    annual.to_csv(audit_dir / "annual_target_counts.csv", index=False)
    pd.DataFrame(name_rows).drop_duplicates().to_csv(audit_dir / "country_name_harmonization.csv", index=False)

    # Historical overlap is a schema/construct bridge audit, not model evaluation.
    old = base[["CTRY", "YEAR", "CIRI", *TARGET_VARS]].copy()
    overlap = old.merge(df, left_on=["CIRI", "YEAR"], right_on=["ciri", "year"], how="inner")
    bridge_rows = []
    for var, src in DIRECT_MAP.items():
        a = pd.to_numeric(overlap[var], errors="coerce")
        b = pd.to_numeric(overlap[src], errors="coerce")
        mask = a.notna() & b.notna()
        bridge_rows.append({
            "b2_variable": var,
            "cirights_column": src,
            "status": ("DIRECT_REVISED_SERIES" if var == "WOSOC" else "DIRECT"),
            "overlap_n": int(mask.sum()),
            "historical_exact_agreement": float((a[mask] == b[mask]).mean()) if mask.any() else None,
            "b2_range": f"0-{MAX_SCORE[var]}",
            "cirights_observed_min": int(b[mask].min()) if mask.any() else None,
            "cirights_observed_max": int(b[mask].max()) if mask.any() else None,
        })
    bridge_rows.append({
        "b2_variable": "WORKER",
        "cirights_column": "NO DIRECT COLUMN (native practice index is 0-14)",
        "status": "PREDICT_ONLY_NOT_SCORED",
        "overlap_n": None,
        "historical_exact_agreement": None,
        "b2_range": "0-2",
        "cirights_observed_min": 0,
        "cirights_observed_max": 14,
    })
    bridge = pd.DataFrame(bridge_rows)
    bridge.to_csv(audit_dir / "variable_bridge_audit.csv", index=False)

    manifest = {
        "status": "PASS",
        "design_version": "rolling_b2_2012_2022_v1",
        "workbook": str(workbook),
        "workbook_sha256": sha256(workbook),
        "base_context": str(base_path),
        "base_context_sha256": sha256(base_path),
        "base_context_rows": len(base),
        "base_context_year_min": int(base["YEAR"].min()),
        "base_context_year_max": int(base["YEAR"].max()),
        "target_years": TARGET_YEARS,
        "rows_per_target_year": 195,
        "directly_scored_variables": list(DIRECT_MAP),
        "prediction_only_variables": ["WORKER"],
        "gold_access_note": "Target labels were inspected only for structural mapping, range, missingness, and provenance before prediction. They were not used to tune prompts, models, selectors, or thresholds.",
    }
    (audit_dir / "WORKBOOK_AUDIT_PASS.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    md = [
        "# CIRIGHTS rolling B2 workbook audit",
        "",
        "**Status: PASS**",
        "",
        f"- Workbook rows: {len(df):,}; years: {int(df['year'].min())}-{int(df['year'].max())}.",
        f"- Rolling targets: 2012-2022, exactly 195 unique country-years per year ({len(target_all):,} total).",
        f"- Base labeled context: {len(base):,} rows spanning 1981-2011.",
        "- Country names are harmonized to the historical B2 name by numeric CIRI ID; the original CIRIGHTS name is retained.",
        "- Fourteen B2 outcomes have direct same-scale CIRIGHTS columns and are eligible for scoring.",
        "- WOSOC has the same name and 0-3 scale but shows substantial historical revision; report a 13-variable stable-bridge sensitivity excluding WOSOC.",
        "- WORKER is predicted but not scored: old CIRI WORKER is 0-2, while CIRIGHTS provides separate components and a 0-14 practice index.",
        "",
        "## Direct bridge",
        "",
        bridge.to_markdown(index=False),
        "",
        "## Annual observed-cell counts",
        "",
        annual.to_markdown(index=False),
        "",
        "## Leakage rule",
        "",
        "For each target year, all Llama, Qwen, and Mixtral predictions must be combined, validated, hashed, and frozen before the matching escrow gold file is opened by the reveal script. Only revealed prior years may enter the next year's prompt context.",
    ]
    (audit_dir / "WORKBOOK_AUDIT.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
