#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pandas as pd

TARGET_VARS = [
    "DISAP", "KILL", "POLPRIS", "TORT", "ASSN", "WORKER", "SPEECH",
    "FORMOV_H", "DOMMOV_H", "RELFRE_H", "ELECSD", "WECON", "WOPOL",
    "WOSOC", "INJUD",
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_jsonl(path: Path):
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--year", required=True, type=int)
    ap.add_argument("--shard-rows", type=int, default=20)
    args = ap.parse_args()
    root = Path(args.root).resolve()
    year = args.year
    if year not in range(2012, 2023):
        raise ValueError("Year must be 2012-2022")

    audit_pass = root / "audits" / "WORKBOOK_AUDIT_PASS.json"
    if not audit_pass.exists():
        raise FileNotFoundError("Run audit_and_extract_cirights.py first")

    out = root / "outputs" / f"year_{year}"
    if out.exists():
        raise FileExistsError(f"Refusing to overwrite existing year directory: {out}")
    preflight = out / "preflight"
    shards = out / "shards"
    predictions = out / "predictions"
    combined = out / "combined"
    evaluation = out / "evaluation"
    for p in [preflight, shards, predictions, combined, evaluation]:
        p.mkdir(parents=True, exist_ok=False)

    base = pd.read_csv(root / "source" / "ciri_all_observed_1981_2011.csv")
    pieces = [base]
    revealed = []
    for prior in range(2012, year):
        pass_path = root / "data" / "revealed_context_additions" / f"REVEAL_{prior}_PASS.json"
        add_path = root / "data" / "revealed_context_additions" / f"revealed_{prior}_context.csv"
        if not pass_path.exists() or not add_path.exists():
            raise FileNotFoundError(f"Missing reveal gate for {prior}; cannot prepare {year}")
        pieces.append(pd.read_csv(add_path))
        revealed.append(prior)

    context = pd.concat(pieces, ignore_index=True, sort=False)
    if context[["CTRY", "YEAR"]].duplicated().any():
        bad = context[context[["CTRY", "YEAR"]].duplicated(False)][["CTRY", "YEAR"]]
        raise ValueError(f"Duplicate context country-years: {bad.head(20).to_dict('records')}")
    if int(pd.to_numeric(context["YEAR"]).max()) != year - 1:
        raise ValueError(f"Context max year must be {year-1}")
    if (pd.to_numeric(context["YEAR"]) >= year).any():
        raise ValueError("Target/future year leaked into context")
    for var in TARGET_VARS:
        if var not in context.columns:
            raise ValueError(f"Context missing {var}")
    context_path = preflight / f"context_visible_through_{year-1}.csv"
    context.to_csv(context_path, index=False)

    target = root / "data" / "targets_metadata" / f"target_{year}_metadata.csv"
    target_df = pd.read_csv(target)
    leaked_cols = sorted(set(TARGET_VARS) & set(target_df.columns))
    if leaked_cols:
        raise ValueError(f"Target metadata contains labels: {leaked_cols}")
    if len(target_df) != 195 or target_df["YEAR"].nunique() != 1 or int(target_df["YEAR"].iloc[0]) != year:
        raise ValueError("Target metadata row/year check failed")

    prompt_path = preflight / f"b2_rolling_{year}.jsonl"
    cmd = [
        sys.executable, str(Path(__file__).resolve().parents[1] / "b2" / "build_prompts.py"),
        "--context-csv", str(context_path), "--target-csv", str(target),
        "--mode", "custom", "--output", str(prompt_path),
        "--max-examples", "20", "--max-country-examples", "10",
        "--max-region-examples", "6", "--max-global-examples", "4",
        "--min-labeled-vars", "1",
    ]
    subprocess.run(cmd, check=True)
    records = read_jsonl(prompt_path)
    if len(records) != 195 or len({r["id"] for r in records}) != 195:
        raise ValueError("Prompt row/ID check failed")
    if any(int(r["year"]) != year for r in records):
        raise ValueError("Prompt target year mismatch")

    example_year_re = re.compile(r"Example \d+: country=.*?; year=(\d+);")
    max_example_year = None
    for r in records:
        years = [int(x) for x in example_year_re.findall(r["prompt"])]
        if years:
            local_max = max(years)
            max_example_year = local_max if max_example_year is None else max(max_example_year, local_max)
            if local_max >= year:
                raise ValueError(f"Prompt {r['id']} contains example year {local_max} >= target year")

    shard_files = []
    for i in range(0, len(records), args.shard_rows):
        shard_id = i // args.shard_rows + 1
        path = shards / f"b2_rolling_{year}_shard_{shard_id:03d}.jsonl"
        with path.open("w", encoding="utf-8") as f:
            for r in records[i:i + args.shard_rows]:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        shard_files.append({
            "shard_id": shard_id, "path": str(path.relative_to(root)),
            "rows": len(records[i:i + args.shard_rows]), "sha256": sha256(path),
            "first_id": records[i]["id"], "last_id": records[min(i + args.shard_rows, len(records)) - 1]["id"],
        })
    pd.DataFrame(shard_files).to_csv(preflight / "shard_manifest.csv", index=False)

    manifest = {
        "status": "PASS", "year": year, "context_year_min": int(pd.to_numeric(context["YEAR"]).min()),
        "context_year_max": int(pd.to_numeric(context["YEAR"]).max()), "context_rows": len(context),
        "revealed_prior_years": revealed, "target_rows": len(target_df), "prompt_rows": len(records),
        "prompt_sha256": sha256(prompt_path), "context_sha256": sha256(context_path),
        "target_metadata_sha256": sha256(target), "shard_rows": args.shard_rows,
        "shard_count": len(shard_files), "max_example_year_found": max_example_year,
        "gold_accessed_by_this_script": False,
    }
    (preflight / "PREFLIGHT_PASS.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
