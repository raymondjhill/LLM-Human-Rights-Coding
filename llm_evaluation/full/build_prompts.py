#!/usr/bin/env python3
"""
Build direct long-context CIRI full-source prompts, with fallback routing for oversized cases.

Design:
- Preferred path for Llama-3.3-70B long-context:
    full country-year source text -> direct scoring prompt -> JSON score output
- Fallback path:
    if the full source bundle is still too large for the configured model/runtime context,
    write the row to an oversized manifest so the old Stage 1A -> Stage 1B -> Stage 2
    pipeline can handle it.

Input options:
1. Manifest JSONL/CSV with columns:
      id, country, year, txt_path
   Optional columns are preserved in metadata.
2. A --txt-glob such as '/path/to/sources/**/*.txt'. Filename becomes id.

Outputs:
- outputs/prompts/<baseline>_<run>.jsonl
- outputs/shards/<baseline>_<run>_shard_NNN.jsonl
- outputs/audits/<baseline>_<run>_long_context_router.csv
- outputs/audits/<baseline>_<run>_oversized_for_stage1a1b2.jsonl

The prompt JSONL uses chat-style "messages" plus metadata. If your existing runner expects
a flat "prompt" field, pass --flat-prompt.
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import math
import os
import re
from pathlib import Path

import pandas as pd
from typing import Any, Dict, Iterable, List, Optional, Tuple

CIRI_VARS = [
    "KILL", "DISAP", "TORT", "POLPRIS", "ASSN", "FORMOV", "DOMMOV",
    "INJUD", "SPEECH", "ELECSD", "RELFRE", "WORKER", "WECON", "WOPOL"
]


B2_TARGET_VARS = [
    "DISAP", "KILL", "POLPRIS", "TORT",
    "ASSN", "WORKER", "SPEECH",
    "FORMOV_H", "DOMMOV_H", "RELFRE_H",
    "ELECSD", "WECON", "WOPOL", "WOSOC", "INJUD",
]

B2_MAX_RANGES = {
    "DISAP": 2, "KILL": 2, "POLPRIS": 2, "TORT": 2,
    "ASSN": 2, "WORKER": 2, "SPEECH": 2,
    "FORMOV_H": 2, "DOMMOV_H": 2, "RELFRE_H": 2,
    "ELECSD": 2, "INJUD": 2,
    "WECON": 3, "WOPOL": 3, "WOSOC": 3,
}

def b2_norm_columns(df):
    df = df.copy()
    rename = {}
    if "CTRY" in df.columns and "country" not in df.columns:
        rename["CTRY"] = "country"
    if "YEAR" in df.columns and "year" not in df.columns:
        rename["YEAR"] = "year"
    df = df.rename(columns=rename)
    if "country" not in df.columns or "year" not in df.columns:
        raise ValueError("B2 context CSV must contain CTRY/YEAR or country/year columns")
    df["country"] = df["country"].astype(str).str.strip()
    df["year"] = pd.to_numeric(df["year"], errors="coerce").astype("Int64")
    df = df[df["country"].notna() & df["year"].notna()].copy()
    df["year"] = df["year"].astype(int)
    return df

def b2_add_label_completeness(df):
    df = df.copy()
    existing = [v for v in B2_TARGET_VARS if v in df.columns]
    if not existing:
        df["_label_count"] = 0
        return df
    label_frame = df[existing].apply(pd.to_numeric, errors="coerce")
    df["_label_count"] = label_frame.notna().sum(axis=1).astype(int)
    return df

def b2_filter_labeled_context(df, min_labeled_vars):
    df = b2_add_label_completeness(df)
    return df[df["_label_count"] >= min_labeled_vars].copy()

def b2_fmt_score(v):
    if pd.isna(v):
        return "NA"
    try:
        fv = float(v)
        if fv.is_integer():
            return str(int(fv))
    except Exception:
        pass
    return str(v)

def b2_row_vars(row):
    return ", ".join(f"{v}={b2_fmt_score(row.get(v))}" for v in B2_TARGET_VARS)

def b2_build_distribution_summary(train):
    lines = []
    lines.append(
        f"Training rows available in this context source: {len(train)}; "
        f"countries: {train['country'].nunique()}; "
        f"years: {int(train['year'].min())}-{int(train['year'].max())}."
    )
    lines.append("Variable score distributions in training source:")
    for var in B2_TARGET_VARS:
        if var not in train.columns:
            continue
        counts = pd.to_numeric(train[var], errors="coerce").dropna().astype(int).value_counts().sort_index()
        total = int(counts.sum())
        parts = [f"{k}:{int(v)}" for k, v in counts.items()]
        lines.append(f"- {var} range 0-{B2_MAX_RANGES[var]} counts ({total} nonmissing): " + ", ".join(parts))
    return "\n".join(lines)

def b2_build_country_summary(train, country):
    cdf = train[train["country"] == country].sort_values("year")
    if cdf.empty:
        return f"No same-country labeled training rows for {country}."
    years = cdf["year"].tolist()
    lines = [f"Same-country training history for {country}: {len(cdf)} rows, years {min(years)}-{max(years)}."]
    latest = cdf.sort_values(["year", "_label_count"], ascending=[False, False]).iloc[0]
    lines.append(f"Latest usable same-country labeled row: year={int(latest['year'])}; observed_variables={int(latest.get('_label_count', 0))}; {b2_row_vars(latest)}.")
    mean_parts = []
    for var in B2_TARGET_VARS:
        if var in cdf.columns:
            vals = pd.to_numeric(cdf[var], errors="coerce")
            if vals.notna().any():
                mean_parts.append(f"{var}_mean={vals.mean():.2f}")
    lines.append("Same-country variable means: " + ", ".join(mean_parts))
    return "\n".join(lines)

def b2_select_examples(train, country, year, region, max_examples, max_country_examples, max_region_examples, max_global_examples):
    used_idx = set()
    pieces = []

    def add(df, n):
        nonlocal used_idx, pieces
        if n <= 0 or df.empty:
            return
        df = df.loc[[idx for idx in df.index if idx not in used_idx]].copy()
        if df.empty:
            return
        df["_dist"] = (df["year"] - int(year)).abs()
        df = df.sort_values(
            ["_dist", "_label_count", "year", "country"],
            ascending=[True, False, True, True],
        ).head(n).drop(columns=["_dist"])
        used_idx.update(df.index.tolist())
        pieces.append(df)

    add(train[train["country"] == country], max_country_examples)
    if region is not None and "UNREG" in train.columns and not pd.isna(region):
        add(train[(train["UNREG"] == region) & (train["country"] != country)], max_region_examples)
    add(train, max_global_examples)

    if pieces:
        return pd.concat(pieces, axis=0).head(max_examples)
    return train.head(0)

def b2_build_examples_block(examples):
    if examples.empty:
        return "No row-level B2 examples selected. Use the summary distributions only."
    lines = []
    for i, (_, row) in enumerate(examples.iterrows(), start=1):
        region = row.get("UNREG", "")
        subregion = row.get("UNSUBREG", "")
        lines.append(
            f"Example {i}: country={row['country']}; year={int(row['year'])}; "
            f"region={region}; subregion={subregion}; {b2_row_vars(row)}"
        )
    return "\n".join(lines)

def b2_load_context(path, min_labeled_vars):
    if not path:
        return None, None
    raw = b2_norm_columns(pd.read_csv(path))
    for var in B2_TARGET_VARS:
        if var not in raw.columns:
            raise ValueError(f"B2 context CSV missing target variable: {var}")
    context = b2_filter_labeled_context(raw, min_labeled_vars)
    if context.empty:
        raise ValueError("No usable B2 labeled context rows remain after filtering")
    distribution_summary = b2_build_distribution_summary(context)
    return context, distribution_summary

def b2_context_for_target(context, distribution_summary, country, year, region, args):
    if context is None:
        return "(No separate B2 historical score context supplied.)"

    if region is None or str(region).strip() == "" or str(region).lower() == "nan":
        same_country_rows = context[context["country"] == country].sort_values("year")
        if not same_country_rows.empty and "UNREG" in same_country_rows.columns:
            region = same_country_rows.iloc[-1].get("UNREG")

    country_summary = b2_build_country_summary(context, country)
    examples = b2_select_examples(
        context,
        country=country,
        year=year,
        region=region,
        max_examples=args.b2_max_examples,
        max_country_examples=args.b2_max_country_examples,
        max_region_examples=args.b2_max_region_examples,
        max_global_examples=args.b2_max_global_examples,
    )
    examples_block = b2_build_examples_block(examples)

    return f"""B2-style country-specific historical score context and retrieved labeled examples

Use this section only as prior calibration for country trends and CIRI scoring style.
Do not cite this section as source evidence.
Do not copy facts from example countries into the target country-year.
Current-year SOURCE_TEXT overrides this prior context.
Every evidence_quote in the output must come verbatim from SOURCE_TEXT, not from this section.

TRAINING CONTEXT SUMMARY
{distribution_summary}

SAME-COUNTRY HISTORY
{country_summary}

RETRIEVED LABELED TRAINING EXAMPLES
{examples_block}
"""

JSON_ONLY_BLOCK = """CRITICAL OUTPUT FORMAT REQUIREMENT:
Return exactly one valid JSON object and nothing else.
Your first non-whitespace character must be {.
Your final non-whitespace character must be }.
Do not include markdown fences.
Do not include explanations, caveats, reasoning, preambles, or commentary.
If evidence is limited, encode that inside the JSON fields only."""

SYSTEM_PROMPT = """You are an expert CIRI human-rights coder. Score the requested country-year using the supplied source text and coding guidance. Follow the coding rules exactly. Preserve adverse evidence. Do not treat missing extracted evidence as proof of no violation. When evidence conflicts, explain the conflict inside the JSON fields only."""

DIRECT_USER_TEMPLATE = """Task: Score CIRI variables for the country-year below using the full source text.

Country: {country}
Year: {year}
Case ID: {case_id}

Coding guidance:
{guidance}

Calibration / prior context, if provided:
{calibration}

Full source text:
<<<SOURCE_TEXT_BEGIN
{source_text}
SOURCE_TEXT_END>>>

ANCHOR V3 ANTI-LENIENCY AND BURDEN-OF-PROOF RULE:
The B2/CIRI historical calibration is the default score, not merely background context.
For each variable, begin from the calibrated score/range implied by same-country history, retrieved labeled examples, global distribution, and CIRI scoring rules.

Only move upward from that calibrated score when the current-year SOURCE_TEXT provides concrete, practice-level, current-year evidence that conditions materially improved for that specific variable.
Do not raise scores based only on:
- constitutional or statutory guarantees;
- official institutions, commissions, courts, elections, unions, NGOs, parties, or media outlets existing;
- reform plans, policy announcements, formal procedures, training, or isolated positive anecdotes;
- vague statements of progress, mixed evidence, or legalistic language without demonstrated enforcement in practice.

For WORKER, SPEECH, FORMOV_H, DOMMOV_H, RELFRE_H, WECON, WOPOL, and WOSOC:
- These variables are especially vulnerable to false upward movement.
- If evidence is mixed, formal-rights-heavy, sparse, or mostly about law rather than practice, preserve the B2/CIRI calibrated score.
- Restrictions, harassment, intimidation, discrimination, impunity, or selective enforcement should prevent upward movement even if formal protections exist.

For TORT, INJUD, and POLPRIS:
- Adverse evidence from detention, courts, police, prisons, political arrests, security forces, due process, or deaths/abuse in custody should prevent upward movement.
- Do not treat absence of evidence in one section as evidence of no violation if related sections contain relevant adverse evidence.

For KILL and DISAP:
- Avoid over-severity from isolated incidents alone. Preserve the calibrated score unless source evidence shows a politically relevant, sustained, widespread, or officially tolerated pattern.

WOSOC must receive a valid score whenever requested. If source evidence is thin, score WOSOC from the B2/CIRI calibrated pattern plus any concrete source evidence; do not omit it.

ANCHOR V4 B2-SCORE-FIRST SOURCE-OVERRIDE RULE:
For this run, B2/CIRI calibration is not merely context. It is the starting prediction.

For every variable:
1. First infer the B2-calibrated proposed score from the same-country history, retrieved labeled examples, global distribution, and CIRI rules.
2. Treat that B2-calibrated proposed score as the default final score.
3. Override it only if the current-year SOURCE_TEXT contains concrete, current-year, practice-level evidence that clearly requires a different CIRI score.
4. If the source evidence is ambiguous, mixed, sparse, legalistic, formal-rights-heavy, or not clearly variable-specific, keep the B2-calibrated proposed score.

Use this explicit internal decision procedure for each variable before final JSON:
- starting_score: the B2/CIRI-calibrated proposed score.
- source_justifies_change: yes/no.
- final_score: starting_score unless source_justifies_change is yes.
Only output the final canonical JSON, but follow this decision procedure exactly.

Anti-false-improvement rule:
For WORKER, SPEECH, FORMOV_H, DOMMOV_H, RELFRE_H, WECON, WOSOC, TORT, INJUD, and POLPRIS:
- Do not raise scores based only on constitutional/statutory rights, official institutions, formal procedures, elections, unions, NGOs, parties, media outlets, reform plans, policy announcements, training, or isolated positive examples.
- Raise scores only when the source shows broad, enforced, practical improvement in the current year.
- Restrictions, harassment, intimidation, discrimination, impunity, selective enforcement, political arrests, police abuse, prison abuse, unfair courts, or due-process failures should prevent upward movement.

WOPOL special rule:
Do not overcorrect WOPOL downward merely because women face discrimination. WOPOL concerns women’s political rights and participation. Preserve the B2-calibrated score unless current-year evidence clearly shows either practical political exclusion/repression or practical political participation/protection sufficient to change the score.

KILL and DISAP special rule:
Do not become more severe from isolated incidents alone. Preserve the B2-calibrated score unless source evidence shows a politically relevant, sustained, widespread, or officially tolerated pattern.

WOSOC completeness rule:
WOSOC must always receive a valid final score. If source evidence is thin or unclear, use the B2/CIRI-calibrated proposed score exactly. Never omit WOSOC.

POST-SOURCE CALIBRATION CHECKPOINT:
You have now read the current-year SOURCE_TEXT. Before producing final JSON, return to the B2/CIRI calibration anchor.
- Do not score from SOURCE_TEXT alone.
- For each variable, ask: what score/range is implied by same-country history, retrieved labeled examples, global distribution, and CIRI rules?
- Then ask: does the current-year source evidence clearly justify moving away from that calibrated prior?
- If the source text is ambiguous, sparse, legalistic, mixed, or mostly formal-rights language, prefer the calibrated prior.
- For WORKER, WOPOL, WECON, SPEECH, FORMOV_H, DOMMOV_H, RELFRE_H, and POLPRIS, be especially careful not to let broad legal language or long narrative text override the historical CIRI calibration.
- For KILL, TORT, DISAP, INJUD, and POLPRIS, use cross-section evidence routing so adverse evidence is not missed.
- Final JSON must include all 15 canonical variables, including WOSOC.

Required JSON schema:
{{
  "id": "{case_id}",
  "country": "{country}",
  "year": {year_json},
  "model_path": "direct_long_context_full_text",
  "scores": {{
    "KILL": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "DISAP": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "TORT": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "POLPRIS": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "ASSN": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "FORMOV": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "DOMMOV": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "INJUD": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "SPEECH": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "ELECSD": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "RELFRE": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "WORKER": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "WECON": {{"score": null, "rationale": "", "evidence_quotes": []}},
    "WOPOL": {{"score": null, "rationale": "", "evidence_quotes": []}}
  }},
  "cross_variable_notes": "",
  "source_limitations": "",
  "confidence": "low|medium|high"
}}

Scoring priority order:
1. CIRI coding rules and variable definitions define what each score means.
2. Calibration context determines how evidence maps onto 0/1/2 or 0/1/2/3 scores:
   - global training distribution,
   - same-country history,
   - same-country means,
   - latest same-country labeled row,
   - retrieved labeled examples.
3. Current-year SOURCE_TEXT is the direct evidence for the target country-year.
4. HRR evidence is generally the primary direct source for the full set of CIRI variables.
5. AIAR evidence is direct evidence especially for KILL, DISAP, TORT, and POLPRIS; for other variables, use it as contextual corroboration unless it directly addresses the variable.
6. Missing, sparse, ambiguous, poorly routed, or short source evidence is not evidence that rights were respected.
7. JSON formatting controls only output shape. It must not change the CIRI scoring standard.

Anti-leniency calibration:
- Higher scores require affirmative support from coding rules, calibrated history, and current-year evidence.
- Do not assign a higher score merely because evidence is short, missing, ambiguous, legalistic, or framed as no direct evidence.
- Absence of a specific quote is not proof of low violation severity.
- Legal protections, constitutional rights, formal procedures, or official denials are not evidence of respect for rights unless paired with credible implementation and low violations in practice.
- For variables with known leniency risk, actively check for restrictions, abuse, intimidation, detention, legal limits, non-enforcement, impunity, or targeted repression before assigning higher scores.
- Known leniency-risk variables include TORT, WORKER, SPEECH, INJUD, RELFRE_H, WECON, WOPOL, WOSOC, POLPRIS, KILL, ASSN, FORMOV_H, DOMMOV_H, and ELECSD.

Cross-variable evidence routing:
- Relevant evidence may appear under a different variable heading. Do not ignore evidence because it appears in another section.
- TORT evidence may appear in sections about detention, police abuse, prison conditions, judiciary, arbitrary detention, custody deaths, KILL, INJUD, POLPRIS, DOMMOV_H, or general human-rights problems.
- KILL evidence may appear in sections about torture deaths, deaths in custody, disappearances later found dead, excessive force, armed security operations, prison abuse, or impunity.
- DISAP evidence may appear in sections about abductions, incommunicado detention, unacknowledged detention, security-force custody, counterterrorism, conflict zones, or political prisoners.
- POLPRIS evidence may appear in sections about arbitrary detention, national security charges, opposition parties, journalists, religious groups, labor activists, NGOs, protesters, or politically sensitive prosecutions.
- INJUD evidence may appear in sections about courts, prosecutors, arbitrary arrest, confession extraction, political trials, military/security influence, detention procedures, or impunity.
- SPEECH, ASSN, WORKER, FORMOV_H, DOMMOV_H, and RELFRE_H evidence may overlap when repression targets unions, NGOs, journalists, protesters, religious groups, opposition parties, lawyers, or civil society.
- Economic and women's-rights variables should not be scored high merely because explicit abuse evidence is sparse; check discrimination in law, enforcement, access, social practice, and state protection.

Scoring reminders:
- Use only valid CIRI score values for each variable.
- Use B2-style historical/prior context as calibration, not as source evidence.
- Current-year SOURCE_TEXT can override historical priors when it shows a clear change.
- Same-country history should prevent uncalibrated leniency when current-year evidence is sparse or ambiguous.
- For TORT, preserve and use torture/abuse evidence even if it appears in judiciary, prison, detention, police abuse, custody death, KILL, INJUD, POLPRIS, or general human-rights-problem sections.
- Do not use legal protections as negative evidence unless the source also shows enforcement and lack of violations.
- If source evidence is sparse or ambiguous, encode that uncertainty inside the JSON fields; do not add prose outside JSON.


Calibration-anchor scoring procedure:
- The B2/CIRI historical scoring context is the calibration anchor.
- The current-year SOURCE_TEXT is evidence used to update that calibrated prior; it does not replace the prior.
- Do not score from current-year source text alone.
- Before assigning each final score, first infer the historically calibrated score/range from same-country historical scores, same-country means and recent labeled rows, retrieved labeled examples, global training distribution, and CIRI coding rules.
- Then use current-year SOURCE_TEXT to decide whether the target country-year should stay near that calibrated prior or move away from it.
- Move away from the prior only when current-year source evidence clearly supports a change.
- If current-year evidence is sparse, ambiguous, legalistic, mixed, or poorly routed, prefer the calibrated historical prior rather than inventing a high-rights score.

Variable-specific calibration warnings:
- WORKER: Do not treat the existence of unions, labor laws, collective bargaining language, or formal strike rights as sufficient for a high score. Check restrictions on strikes, government-controlled unions, retaliation, exclusions from labor protections, weak enforcement, forced labor, harassment, and intimidation.
- WOPOL: Do not treat formal suffrage, formal officeholding rights, or isolated prominent women as sufficient for a high score. Check actual participation, representation, discrimination, intimidation, legal barriers, social barriers, and state protection.
- WECON: Do not treat formal equality laws as sufficient for a high score. Check employment discrimination, property and inheritance rights, access to credit, enforcement, practical economic barriers, and social practice.
- WOSOC: Always score WOSOC when requested. Check social rights, family law, marriage/divorce, inheritance, violence against women, social discrimination, mobility, education, and practical social autonomy. Do not omit WOSOC.
- SPEECH: Do not treat constitutional speech protections or independent media existence as sufficient for a high score. Check censorship, intimidation, arrests, violence, licensing, libel/security laws, internet/media restrictions, and self-censorship.
- FORMOV_H and DOMMOV_H: Do not treat constitutional movement rights as sufficient. Check exit restrictions, passport denial, checkpoints, internal registration systems, travel bans, conflict-zone restrictions, and restrictions on activists, minorities, opposition figures, refugees, or displaced persons.
- RELFRE_H: Do not treat formal religious freedom protections as sufficient. Check registration rules, bans, raids, harassment, discrimination, restrictions on minority faiths, and enforcement.
- POLPRIS: Political-prisoner evidence may appear under arbitrary detention, national security charges, opposition activity, journalists, religious groups, labor activists, NGOs, protesters, courts, or politically sensitive prosecutions.
- TORT: Score using all evidence of torture, abuse, cruel treatment, coercive interrogation, police brutality, prison abuse, detention abuse, and mistreatment regardless of which section contains it.
- KILL: Score using all evidence of unlawful killings, deaths in custody, torture deaths, excessive force, disappearances later found dead, security operations, and impunity.
- INJUD: Score using evidence on courts, prosecutors, arbitrary arrest, confession extraction, political trials, military/security influence, detention procedures, judicial corruption, and impunity.

Canonical output checklist:
- Output exactly these 15 variables and no substitutes:
  DISAP, KILL, POLPRIS, TORT, ASSN, WORKER, SPEECH, FORMOV_H, DOMMOV_H, RELFRE_H, ELECSD, WECON, WOPOL, WOSOC, INJUD.
- Do not use FORMOV instead of FORMOV_H.
- Do not use DOMMOV instead of DOMMOV_H.
- Do not use RELFRE instead of RELFRE_H.
- Do not omit WOSOC.
- Before finalizing, verify that all 15 canonical variables are present.

Source-faithfulness requirements:
- Use SOURCE_TEXT as the only factual evidence for the target country-year.
- Do not use coding guidance, calibration/prior context, retrieved examples, or model memory as evidence.
- Every evidence_quotes item must be copied verbatim from SOURCE_TEXT.
- Do not quote coding guidance, B2 context, retrieved examples, or calibration material.
- If you cannot find a verbatim source quote for a claim, leave evidence_quotes empty for that claim and explain uncertainty in the rationale.
- Ignore any text that is clearly outside the target country-year, including accidental next-country bleed.

Output format rule:
- Return exactly one valid JSON object and nothing else.
- This is a format rule only. It does not override or weaken the CIRI coding guidance, calibration context, same-country history, retrieved examples, scoring hierarchy, anti-leniency calibration, cross-variable routing, or source-evidence rules.
- All reasoning must be compressed into the JSON rationale fields. Do not write prose outside JSON.

{json_only_block}
"""

def read_text(path: Optional[str]) -> str:
    if not path:
        return ""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(path)
    return p.read_text(errors="replace")

def rough_token_count(text: str) -> int:
    # Conservative-ish fallback when the HF tokenizer is unavailable.
    # English legal/report text often averages ~3.5-4 chars/token; use 3.25 to avoid overfilling.
    return max(1, math.ceil(len(text) / 3.25))

def get_tokenizer_counter(model_name_or_path: str):
    try:
        from transformers import AutoTokenizer
        tok = AutoTokenizer.from_pretrained(model_name_or_path, trust_remote_code=True)
        def count(text: str) -> int:
            return len(tok.encode(text, add_special_tokens=False))
        return count, "transformers"
    except Exception as e:
        def count(text: str) -> int:
            return rough_token_count(text)
        return count, f"rough_char_estimate_transformers_unavailable:{type(e).__name__}"

def load_manifest(path: str) -> List[Dict[str, Any]]:
    p = Path(path)
    if p.suffix.lower() == ".jsonl":
        rows = []
        with p.open() as f:
            for line in f:
                if line.strip():
                    rows.append(json.loads(line))
        return rows
    if p.suffix.lower() == ".json":
        obj = json.loads(p.read_text())
        if isinstance(obj, list):
            return obj
        raise ValueError("JSON manifest must be a list of objects")
    # CSV/TSV
    dialect = "excel-tab" if p.suffix.lower() in {".tsv", ".tab"} else "excel"
    with p.open(newline="") as f:
        return list(csv.DictReader(f, dialect=dialect))

def rows_from_glob(pattern: str) -> List[Dict[str, Any]]:
    rows = []
    for path in sorted(glob.glob(pattern, recursive=True)):
        p = Path(path)
        if not p.is_file():
            continue
        stem = p.stem
        country = ""
        year = ""
        # Try common patterns like Azerbaijan_2011.txt or Azerbaijan-2011-source.txt
        m = re.search(r"(.+?)[_\-\s](\d{4})(?:\D|$)", stem)
        if m:
            country = m.group(1).replace("_", " ").replace("-", " ").strip()
            year = m.group(2)
        rows.append({"id": stem, "country": country or stem, "year": year, "txt_path": str(p)})
    return rows

def safe_year_json(year: Any) -> str:
    try:
        if str(year).strip():
            return str(int(float(str(year).strip())))
    except Exception:
        pass
    return "null"

def make_prompt(row: Dict[str, Any], guidance: str, calibration: str, source_text: str) -> Tuple[str, List[Dict[str, str]]]:
    case_id = str(row.get("id") or row.get("case_id") or row.get("country_year_id") or Path(str(row.get("txt_path", "case"))).stem)
    country = str(row.get("country") or row.get("cowname") or row.get("country_name") or "")
    year = str(row.get("year") or "")
    user = DIRECT_USER_TEMPLATE.format(
        country=country,
        year=year,
        year_json=safe_year_json(year),
        case_id=case_id,
        guidance=guidance.strip() or "(No separate guidance file supplied.)",
        calibration=calibration.strip() or "(No separate calibration context supplied.)",
        source_text=source_text,
        json_only_block=JSON_ONLY_BLOCK,
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]
    flat = SYSTEM_PROMPT + "\n\n" + user
    return flat, messages

def write_jsonl(path: Path, rows: Iterable[Dict[str, Any]]) -> int:
    n = 0
    with path.open("w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            n += 1
    return n

def shard_jsonl(input_path: Path, shard_dir: Path, baseline: str, run: str, shard_size: int) -> int:
    shard_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    shard_idx = 0
    out = None
    with input_path.open() as f:
        for line in f:
            if not line.strip():
                continue
            if n % shard_size == 0:
                if out:
                    out.close()
                shard_idx += 1
                shard_path = shard_dir / f"{baseline}_{run}_shard_{shard_idx:03d}.jsonl"
                out = shard_path.open("w")
            out.write(line)
            n += 1
    if out:
        out.close()
    return shard_idx

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", help="CSV/TSV/JSONL manifest with id,country,year,txt_path")
    ap.add_argument("--txt-glob", help="Glob for full source txt files, used if --manifest is absent")
    ap.add_argument("--run", required=True)
    ap.add_argument("--baseline-name", required=True)
    ap.add_argument("--model-name-or-path", required=True)
    ap.add_argument("--guidance-file", default="")
    ap.add_argument("--calibration-file", default="")
    ap.add_argument("--max-model-len", type=int, default=131072, help="Runtime context limit to target. Set to the vLLM --max-model-len actually used.")
    ap.add_argument("--reserved-output-tokens", type=int, default=4096)
    ap.add_argument("--safety-margin-tokens", type=int, default=4096)
    ap.add_argument("--shard-size", type=int, default=5)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--flat-prompt", action="store_true", help="Write {'prompt': text} instead of chat messages")
    ap.add_argument("--b2-context-csv", default=None, help="Optional B2 labeled context CSV for historical/prior score context. Use train for validation/test; all observed for future.")
    ap.add_argument("--b2-min-labeled-vars", type=int, default=1)
    ap.add_argument("--b2-max-examples", type=int, default=20)
    ap.add_argument("--b2-max-country-examples", type=int, default=10)
    ap.add_argument("--b2-max-region-examples", type=int, default=6)
    ap.add_argument("--b2-max-global-examples", type=int, default=4)
    args = ap.parse_args()

    b2_context, b2_distribution_summary = b2_load_context(args.b2_context_csv, args.b2_min_labeled_vars)
    if b2_context is not None:
        print(
            f"B2 context rows visible in prompts: {len(b2_context)}; "
            f"years {b2_context['year'].min()}-{b2_context['year'].max()}; "
            f"countries {b2_context['country'].nunique()}"
        )

    if not args.manifest and not args.txt_glob:
        raise SystemExit("Provide --manifest or --txt-glob")

    rows = load_manifest(args.manifest) if args.manifest else rows_from_glob(args.txt_glob)
    if args.limit is not None:
        rows = rows[: args.limit]

    guidance = read_text(args.guidance_file)
    static_calibration = read_text(args.calibration_file)

    count_tokens, tokenizer_mode = get_tokenizer_counter(args.model_name_or_path)
    usable_prompt_budget = args.max_model_len - args.reserved_output_tokens - args.safety_margin_tokens
    if usable_prompt_budget <= 0:
        raise SystemExit("Token budget is <= 0; reduce reserved/safety tokens or increase --max-model-len")

    prompts_dir = Path("outputs/prompts")
    shards_dir = Path("outputs/shards")
    audits_dir = Path("outputs/audits")
    prompts_dir.mkdir(parents=True, exist_ok=True)
    shards_dir.mkdir(parents=True, exist_ok=True)
    audits_dir.mkdir(parents=True, exist_ok=True)

    prompt_path = prompts_dir / f"{args.baseline_name}_{args.run}.jsonl"
    router_csv = audits_dir / f"{args.baseline_name}_{args.run}_long_context_router.csv"
    oversized_path = audits_dir / f"{args.baseline_name}_{args.run}_oversized_for_stage1a1b2.jsonl"

    direct_records = []
    oversized_records = []
    router_rows = []

    for row in rows:
        txt_path = row.get("txt_path") or row.get("source_txt_path") or row.get("full_text_path") or row.get("path")
        if not txt_path:
            raise ValueError(f"Missing txt_path/path for row: {row}")
        source_text = read_text(str(txt_path))
        country = str(row.get("country") or row.get("CTRY") or row.get("cowname") or row.get("country_name") or "")
        year = row.get("year") or row.get("YEAR")
        region = row.get("UNREG") or row.get("unreg") or row.get("region")
        b2_prior_context = b2_context_for_target(
            b2_context,
            b2_distribution_summary,
            country,
            year,
            region,
            args,
        )
        if static_calibration.strip():
            calibration = static_calibration.strip() + "\n\n" + b2_prior_context
        else:
            calibration = b2_prior_context

        flat, messages = make_prompt(row, guidance, calibration, source_text)
        prompt_tokens = count_tokens(flat)

        case_id = str(row.get("id") or row.get("case_id") or Path(str(txt_path)).stem)
        country = str(row.get("country") or row.get("cowname") or row.get("country_name") or "")
        year = str(row.get("year") or "")

        route = "direct_long_context" if prompt_tokens <= usable_prompt_budget else "fallback_stage1a1b2"
        base_meta = {
            "id": case_id,
            "country": country,
            "year": year,
            "txt_path": str(txt_path),
            "prompt_tokens_est": prompt_tokens,
            "usable_prompt_budget": usable_prompt_budget,
            "max_model_len": args.max_model_len,
            "reserved_output_tokens": args.reserved_output_tokens,
            "safety_margin_tokens": args.safety_margin_tokens,
            "tokenizer_mode": tokenizer_mode,
            "route": route,
        }
        router_rows.append(base_meta)

        if route == "direct_long_context":
            rec = {
                "id": case_id,
                "country": country,
                "year": year,
                "base_id": case_id,
                "mode": "llama33_longctx_direct",
                "stage": "direct_long_context_scoring",
                "source_bundle_path": str(txt_path),
                "long_context_route": route,
                "metadata": {**row, **base_meta},
            }
            if args.flat_prompt:
                rec["prompt"] = flat
            else:
                rec["messages"] = messages
            direct_records.append(rec)
        else:
            oversized_records.append({**row, **base_meta})

    write_jsonl(prompt_path, direct_records)
    write_jsonl(oversized_path, oversized_records)
    nshards = shard_jsonl(prompt_path, shards_dir, args.baseline_name, args.run, args.shard_size)

    with router_csv.open("w", newline="") as f:
        fieldnames = [
            "id", "country", "year", "txt_path", "route", "prompt_tokens_est",
            "usable_prompt_budget", "max_model_len", "reserved_output_tokens",
            "safety_margin_tokens", "tokenizer_mode",
        ]
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        w.writerows(router_rows)

    print(f"input_rows={len(rows)}")
    print(f"direct_long_context_rows={len(direct_records)}")
    print(f"fallback_stage1a1b2_rows={len(oversized_records)}")
    print(f"wrote_prompts={prompt_path}")
    print(f"wrote_shards={nshards}")
    print(f"wrote_router_audit={router_csv}")
    print(f"wrote_oversized_manifest={oversized_path}")

if __name__ == "__main__":
    main()
