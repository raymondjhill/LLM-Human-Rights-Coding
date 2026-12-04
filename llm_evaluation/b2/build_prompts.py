#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Iterable, Sequence

import pandas as pd

TARGET_VARS = [
    "DISAP", "KILL", "POLPRIS", "TORT",
    "ASSN", "WORKER", "SPEECH",
    "FORMOV_H", "DOMMOV_H", "RELFRE_H",
    "ELECSD", "WECON", "WOPOL", "WOSOC", "INJUD",
]

MAX_RANGES = {
    "DISAP": 2, "KILL": 2, "POLPRIS": 2, "TORT": 2,
    "ASSN": 2, "WORKER": 2, "SPEECH": 2,
    "FORMOV_H": 2, "DOMMOV_H": 2, "RELFRE_H": 2,
    "ELECSD": 2, "INJUD": 2,
    "WECON": 3, "WOPOL": 3, "WOSOC": 3,
}

VARIABLE_DEFINITIONS = """
VARIABLE DEFINITIONS AND ALLOWED RANGES

Physical integrity rights, each coded 0-2 where higher means better rights protection:
- DISAP: disappearances by state agents or with state involvement. 0=widespread/systematic, 1=occasional/limited, 2=no known disappearances.
- KILL: extrajudicial killing. 0=frequent/systematic, 1=occasional/limited, 2=no known extrajudicial killings.
- POLPRIS: political imprisonment. 0=many/widespread, 1=some, 2=no political imprisonment.
- TORT: torture or cruel, inhuman, or degrading treatment. 0=widespread/systematic, 1=occasional/limited, 2=no known torture.

Civil and political rights, each coded 0-2 where higher means better rights protection:
- ASSN: freedom of assembly and association. 0=severely restricted/prohibited, 1=partially restricted, 2=largely free.
- WORKER: worker rights. 0=severely restricted, 1=partially restricted, 2=largely protected.
- SPEECH: freedom of speech. 0=severely restricted, 1=partially restricted, 2=largely free.
- FORMOV_H: foreign movement. 0=heavily restricted/denied, 1=partially restricted, 2=largely unrestricted.
- DOMMOV_H: domestic movement. 0=heavily restricted, 1=partially restricted, 2=largely unrestricted.
- RELFRE_H: freedom of religion. 0=heavily restricted/controlled, 1=partially restricted, 2=largely unrestricted.
- ELECSD: electoral self-determination. 0=no meaningful electoral process, 1=limited/flawed/constrained elections, 2=competitive and meaningful elections.
- INJUD: independence of judiciary. 0=not independent, 1=partially independent, 2=largely independent.

Women's rights, each coded 0-3 where higher means better rights protection:
- WECON: women's economic rights. 0=severely restricted, 1=partially restricted, 2=moderately protected, 3=fully protected.
- WOPOL: women's political rights. 0=severely restricted, 1=partially restricted, 2=moderately protected, 3=fully protected.
- WOSOC: women's social rights. 0=severely restricted, 1=partially restricted, 2=moderately protected, 3=fully protected.

Derived variables are NOT to be predicted. PHYSINT_RECALC is computed after prediction as DISAP + KILL + POLPRIS + TORT. OLD_EMPINX and NEW_EMPINX are composite indices and should not be predicted here.
""".strip()

PROMPT_TEMPLATE = """You are a trained human-rights coding assistant learning the CIRI evaluator style from labeled training examples.

TASK
Predict the component CIRI-style human-rights variables for the target country-year. You are not given source documents in this baseline. Learn from the provided TRAINING CONTEXT only and make the best cautious prediction for the target row.

STRICT DATA-SPLIT RULES
- Use only the TRAINING CONTEXT in this prompt as labeled examples.
- Do not use hidden validation/test labels, external tools, retrieval, internet search, or unavailable data.
- Do not claim to know specific documents or evidence.
- The training context may contain examples from other years for the same country and examples from related countries/years, but it intentionally excludes labels for the target row when evaluating validation or test.
- For future/outside-year prediction runs, the training context may use all observed labeled rows because model selection has already occurred.

COUNTRY-YEAR EXISTENCE RULE
Default to "country_year_exists": true for ordinary target rows. If the named country did not exist as a sovereign or separately assessable political entity in the target year, you may set "country_year_exists": false and set every variable score to null. Do not set false merely because the situation is uncertain, conflict affected, newly independent, renamed, or data poor.

CODING RULES
- Predict each variable independently.
- Do not assume one right determines another.
- Use exactly the allowed score range for each variable.
- Predict only component variables; do not predict PHYSINT, OLD_EMPINX, or NEW_EMPINX.
- If uncertain, make the most cautious reasonable estimate and set uncertainty_flag=true.
- Evidence quotes must always be an empty list [].

VARIABLE NAME REQUIREMENTS
Use exactly these variable keys and no others:
{variables}

{variable_definitions}

TRAINING CONTEXT SUMMARY
{summary_block}

RETRIEVED TRAINING EXAMPLES
{examples_block}

TARGET TO PREDICT
Country: {country}
Year: {year}
Region: {region}
Subregion: {subregion}

CONFIDENCE GUIDELINES
- 0.900-1.000 = very high confidence
- 0.600-0.899 = moderate confidence
- 0.300-0.599 = weak or mixed confidence
- 0.000-0.299 = highly uncertain

OUTPUT RULES
- Return valid JSON ONLY.
- Do not include markdown or commentary outside JSON.
- evidence_quotes must always be [].
- confidence must be between 0 and 1 with at most 3 decimal places.
- uncertainty_flag must be true or false.
- rationale must be brief and tied to the training pattern/coding logic, without fabricating events.

JSON TEMPLATE
{{
  "country": "{country_json}",
  "year": {year},
  "country_year_exists": true,
  "predictions": {{
{json_prediction_template}
  }}
}}

Return JSON only.
"""


def norm_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    rename = {}
    if "CTRY" in df.columns and "country" not in df.columns:
        rename["CTRY"] = "country"
    if "YEAR" in df.columns and "year" not in df.columns:
        rename["YEAR"] = "year"
    df = df.rename(columns=rename)
    if "country" not in df.columns or "year" not in df.columns:
        raise ValueError("CSV must contain CTRY/YEAR or country/year columns")
    df["country"] = df["country"].astype(str).str.strip()
    df["year"] = pd.to_numeric(df["year"], errors="coerce").astype("Int64")
    df = df[df["country"].notna() & df["year"].notna()].copy()
    df["year"] = df["year"].astype(int)
    return df


def add_label_completeness(df: pd.DataFrame) -> pd.DataFrame:
    """Add count of non-missing target labels for each row.

    Rows with zero non-missing target labels are not useful as labeled
    examples: they tell the model country/year metadata but provide no CIRI
    coding signal.
    """
    df = df.copy()
    existing = [v for v in TARGET_VARS if v in df.columns]
    if not existing:
        df["_label_count"] = 0
        return df
    label_frame = df[existing].apply(pd.to_numeric, errors="coerce")
    df["_label_count"] = label_frame.notna().sum(axis=1).astype(int)
    return df


def filter_labeled_context(df: pd.DataFrame, min_labeled_vars: int) -> tuple[pd.DataFrame, int]:
    """Drop context rows that do not contain enough observed target labels."""
    df = add_label_completeness(df)
    before = len(df)
    out = df[df["_label_count"] >= min_labeled_vars].copy()
    dropped = before - len(out)
    return out, dropped


def fmt_score(v) -> str:
    if pd.isna(v):
        return "NA"
    try:
        if float(v).is_integer():
            return str(int(v))
    except Exception:
        pass
    return str(v)


def row_vars(row: pd.Series) -> str:
    return ", ".join(f"{v}={fmt_score(row.get(v))}" for v in TARGET_VARS)


def build_distribution_summary(train: pd.DataFrame) -> str:
    lines = []
    lines.append(f"Training rows available in this context source: {len(train)}; countries: {train['country'].nunique()}; years: {int(train['year'].min())}-{int(train['year'].max())}.")
    lines.append("Variable score distributions in training source:")
    for var in TARGET_VARS:
        if var not in train.columns:
            continue
        counts = pd.to_numeric(train[var], errors="coerce").dropna().astype(int).value_counts().sort_index()
        total = int(counts.sum())
        parts = [f"{k}:{int(v)}" for k, v in counts.items()]
        lines.append(f"- {var} range 0-{MAX_RANGES[var]} counts ({total} nonmissing): " + ", ".join(parts))
    return "\n".join(lines)


def build_country_summary(train: pd.DataFrame, country: str) -> str:
    cdf = train[train["country"] == country].sort_values("year")
    if cdf.empty:
        return f"No same-country labeled training rows for {country}."
    years = cdf["year"].tolist()
    lines = [f"Same-country training history for {country}: {len(cdf)} rows, years {min(years)}-{max(years)}."]
    latest = cdf.sort_values(["year", "_label_count"], ascending=[False, False]).iloc[0]
    lines.append(f"Latest usable same-country labeled row: year={int(latest['year'])}; observed_variables={int(latest.get('_label_count', 0))}; {row_vars(latest)}.")
    mean_parts = []
    for var in TARGET_VARS:
        if var in cdf.columns:
            s = pd.to_numeric(cdf[var], errors="coerce")
            if s.notna().any():
                mean_parts.append(f"{var}_mean={s.mean():.2f}")
    lines.append("Same-country variable means: " + ", ".join(mean_parts))
    return "\n".join(lines)


def select_examples(train: pd.DataFrame, target: pd.Series, max_examples: int, max_country_examples: int, max_region_examples: int, max_global_examples: int) -> pd.DataFrame:
    country = str(target["country"])
    year = int(target["year"])
    region = target.get("UNREG")
    used_idx: set[int] = set()
    pieces = []

    def add(df: pd.DataFrame, n: int):
        nonlocal used_idx, pieces
        if n <= 0 or df.empty:
            return
        df = df.loc[[idx for idx in df.index if idx not in used_idx]].copy()
        if df.empty:
            return
        df["_dist"] = (df["year"] - year).abs()
        df = df.sort_values(["_dist", "_label_count", "year", "country"], ascending=[True, False, True, True]).head(n).drop(columns=["_dist"])
        used_idx.update(df.index.tolist())
        pieces.append(df)

    add(train[train["country"] == country], max_country_examples)
    if pd.notna(region) and "UNREG" in train.columns:
        add(train[(train["UNREG"] == region) & (train["country"] != country)], max_region_examples)
    add(train, max_global_examples)

    if pieces:
        out = pd.concat(pieces, axis=0).head(max_examples)
    else:
        out = train.head(0)
    return out


def build_examples_block(examples: pd.DataFrame) -> str:
    if examples.empty:
        return "No row-level examples selected. Use the summary distributions only."
    lines = []
    for i, (_, row) in enumerate(examples.iterrows(), start=1):
        region = row.get("UNREG", "")
        subregion = row.get("UNSUBREG", "")
        lines.append(f"Example {i}: country={row['country']}; year={int(row['year'])}; region={region}; subregion={subregion}; {row_vars(row)}")
    return "\n".join(lines)


def json_template_lines() -> str:
    lines = []
    for i, var in enumerate(TARGET_VARS):
        comma = "," if i < len(TARGET_VARS) - 1 else ""
        lines.append(f'    "{var}": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}}{comma}')
    return "\n".join(lines)


def build_prompt(train: pd.DataFrame, target: pd.Series, distribution_summary: str, country_summary_map: dict[str, str], args) -> str:
    examples = select_examples(train, target, args.max_examples, args.max_country_examples, args.max_region_examples, args.max_global_examples)
    country = str(target["country"])
    year = int(target["year"])
    region = target.get("UNREG", "unknown")
    subregion = target.get("UNSUBREG", "unknown")
    summary_block = distribution_summary + "\n" + country_summary_map.get(country, f"No same-country labeled training rows for {country}.")
    return PROMPT_TEMPLATE.format(
        variables=", ".join(TARGET_VARS),
        variable_definitions=VARIABLE_DEFINITIONS,
        summary_block=summary_block,
        examples_block=build_examples_block(examples),
        country=country,
        country_json=country.replace('\\', '\\\\').replace('"', '\\"'),
        year=year,
        region=region if pd.notna(region) else "unknown",
        subregion=subregion if pd.notna(subregion) else "unknown",
        json_prediction_template=json_template_lines(),
    )


def build_future_targets(observed: pd.DataFrame, years: Sequence[int]) -> pd.DataFrame:
    meta_cols = [c for c in ["country", "CIRI", "COW", "POLITY", "UNCTRY", "UNREG", "UNSUBREG"] if c in observed.columns]
    latest_meta = observed.sort_values("year").groupby("country", as_index=False).tail(1)[meta_cols]
    rows = []
    for _, row in latest_meta.iterrows():
        base = row.to_dict()
        for year in years:
            rec = dict(base)
            rec["year"] = int(year)
            rows.append(rec)
    return pd.DataFrame(rows)


def parse_years(text: str) -> list[int]:
    years: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            years.extend(range(int(a), int(b) + 1))
        else:
            years.append(int(part))
    return sorted(dict.fromkeys(years))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--context-csv", required=True, help="Labeled rows visible in the prompt. Use train for validation/test; use all observed for future.")
    ap.add_argument("--target-csv", default=None, help="Rows to predict. Required for validation/test/custom modes.")
    ap.add_argument("--mode", choices=["validation", "test", "future", "custom"], required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--future-years", default="1977-1980,2012-2025")
    ap.add_argument("--max-examples", type=int, default=20)
    ap.add_argument("--max-country-examples", type=int, default=10)
    ap.add_argument("--max-region-examples", type=int, default=6)
    ap.add_argument("--max-global-examples", type=int, default=4)
    ap.add_argument("--min-labeled-vars", type=int, default=1, help="Minimum number of non-missing target labels required for a row to be used as training context/example. Default drops all-NA label rows only.")
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()

    raw_context = norm_columns(pd.read_csv(args.context_csv))
    for var in TARGET_VARS:
        if var not in raw_context.columns:
            raise ValueError(f"Context CSV missing target variable: {var}")

    context, dropped_context_rows = filter_labeled_context(raw_context, args.min_labeled_vars)
    if context.empty:
        raise ValueError("No usable labeled context rows remain after filtering. Lower --min-labeled-vars or inspect the context CSV.")

    if args.mode == "future":
        years = parse_years(args.future_years)
        targets = build_future_targets(raw_context, years)
    else:
        if not args.target_csv:
            raise ValueError("--target-csv is required for validation, test, and custom modes")
        targets = norm_columns(pd.read_csv(args.target_csv))

    if args.limit is not None:
        targets = targets.head(args.limit).copy()

    distribution_summary = build_distribution_summary(context)
    country_summary_map = {country: build_country_summary(group, country) for country, group in context.groupby("country", sort=False)}
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)

    with out.open("w", encoding="utf-8") as f:
        for _, target in targets.sort_values(["country", "year"]).iterrows():
            country = str(target["country"])
            year = int(target["year"])
            prompt = build_prompt(context, target, distribution_summary, country_summary_map, args)
            rec = {
                "id": f"{country}_{year}",
                "country": country,
                "year": year,
                "mode": f"b2_ciri_learning_{args.mode}",
                "prompt": prompt,
            }
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print(f"Mode: {args.mode}")
    print(f"Raw context rows: {len(raw_context)}")
    print(f"Dropped all/low-label context rows: {dropped_context_rows} using --min-labeled-vars={args.min_labeled_vars}")
    print(f"Usable context rows visible in prompts: {len(context)}; years {context['year'].min()}-{context['year'].max()}; countries {context['country'].nunique()}")
    print(f"Target rows written: {len(targets)}")
    print(f"Output: {out}")


if __name__ == "__main__":
    main()
