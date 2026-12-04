#!/usr/bin/env python3

from __future__ import annotations

import argparse
import csv
import os
import hashlib
import json
import re
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

parser = argparse.ArgumentParser(description="Build B4 documentary prompts for an evaluation period.")
parser.add_argument("--period", choices=("validation", "test", "rolling"), required=True)
period = parser.parse_args().period

from transformers import AutoTokenizer


PROJECT = Path(os.environ["CIRI_B4_PROJECT"]).resolve()

INDEX_FILE = Path(os.environ["CIRI_B4_INDEX"]).resolve()

GUIDELINE_FILE = Path(os.environ["CIRI_B4_GUIDELINES"]).resolve()

MODEL_PATH = Path(os.environ["CIRI_B4_TOKENIZER"]).resolve()

# Preserve the original period-specific run names, output paths and sample sizes.
period_settings = {
    "validation": ("b4_prompt_token_audit_v1", "validation", 808),
    "test": ("b4_test_prompt_token_audit_v1", "test", 808),
    "rolling": ("b4_rolling_prompt_token_audit_v1", "rolling_2012_2022", 2145),
}
audit_dir, run_period, expected_rows = period_settings[period]
run_name = f"b4_llama33_text_only_{run_period}_v1"
OUT = PROJECT / "outputs" / audit_dir
OUT.mkdir(parents=True, exist_ok=True)

PROMPT_FILE = (
    PROJECT
    / "outputs/prompts/"
    f"{run_name}_candidate.jsonl"
)

TOKEN_TSV = OUT / f"b4_{period}_prompt_token_counts.tsv"
REPORT_FILE = OUT / "B4_PROMPT_TOKEN_AUDIT.md"
SAMPLE_FILE = OUT / "SOURCE_STRUCTURE_SAMPLES.txt"
CONTAMINATION_FILE = OUT / "SOURCE_CONTAMINATION_MATCHES.tsv"

MAX_MODEL_LEN_65K = 65_536
MAX_MODEL_LEN_131K = 131_072

RESERVED_OUTPUT_TOKENS = 4_096
SAFETY_MARGIN_TOKENS = 2_048

USABLE_PROMPT_65K = (
    MAX_MODEL_LEN_65K
    - RESERVED_OUTPUT_TOKENS
    - SAFETY_MARGIN_TOKENS
)

USABLE_PROMPT_131K = (
    MAX_MODEL_LEN_131K
    - RESERVED_OUTPUT_TOKENS
    - SAFETY_MARGIN_TOKENS
)

VARIABLE_RANGES = {
    "KILL": [0, 1, 2],
    "DISAP": [0, 1, 2],
    "TORT": [0, 1, 2],
    "POLPRIS": [0, 1, 2],
    "SPEECH": [0, 1, 2],
    "RELFRE_H": [0, 1, 2],
    "DOMMOV_H": [0, 1, 2],
    "FORMOV_H": [0, 1, 2],
    "ASSN": [0, 1, 2],
    "ELECSD": [0, 1, 2],
    "WORKER": [0, 1, 2],
    "WOPOL": [0, 1, 2, 3],
    "WECON": [0, 1, 2, 3],
    "WOSOC": [0, 1, 2, 3],
    "INJUD": [0, 1, 2],
}

SOURCE_MARKERS = {
    "hrr": re.compile(
        r"\bHRR\b|"
        r"U\.?S\.? Department of State|"
        r"State Department|"
        r"Country Reports? on Human Rights Practices",
        re.I,
    ),
    "aiar": re.compile(
        r"\bAIAR\b|"
        r"Amnesty International|"
        r"Amnesty International Annual Report",
        re.I,
    ),
    "source_unavailable": re.compile(
        r"SOURCE_NOT_AVAILABLE|"
        r"NO_SOURCE_DATA_AVAILABLE|"
        r"SOURCE DATA NOT AVAILABLE|"
        r"NO HRR AVAILABLE|"
        r"NO AIAR AVAILABLE",
        re.I,
    ),
}

CONTAMINATION_PATTERNS = {
    "ciri_guidance": re.compile(
        r"BEGIN CIRI CODER GUIDANCE|"
        r"CIRI B[12345] |"
        r"CIRI coding guide",
        re.I,
    ),
    "training_context": re.compile(
        r"TRAINING CONTEXT SUMMARY|"
        r"CIRI learning context|"
        r"country history|"
        r"same-country history|"
        r"country mean|"
        r"score distribution",
        re.I,
    ),
    "examples": re.compile(
        r"retrieved labeled examples|"
        r"retrieved examples|"
        r"representative labeled examples|"
        r"calibration examples",
        re.I,
    ),
    "prior_predictions": re.compile(
        r"candidate predictions?|"
        r"previous model predictions?|"
        r"B2 anchor score|"
        r"adjudicator output|"
        r"selector output",
        re.I,
    ),
    "gold": re.compile(
        r"target_gold|"
        r"gold_for_analysis|"
        r"gold label|"
        r"validation label",
        re.I,
    ),
}


def sha256_text(text: str) -> str:
    return hashlib.sha256(
        text.encode("utf-8")
    ).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()

    with path.open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)

            if not block:
                break

            digest.update(block)

    return digest.hexdigest()


def percentile(
    values: list[int],
    probability: float,
) -> int:
    if not values:
        return 0

    ordered = sorted(values)
    position = int(
        round((len(ordered) - 1) * probability)
    )

    return ordered[position]


def compact_line(text: str, width: int = 300) -> str:
    return re.sub(r"\s+", " ", text).strip()[:width]


def classify_route(tokens: int) -> str:
    if tokens <= USABLE_PROMPT_65K:
        return "FIT_65K"

    if tokens <= USABLE_PROMPT_131K:
        return "FIT_131K_ONLY"

    return "OVER_131K"


def build_schema(
    case_id: str,
    country: str,
    year: int,
) -> dict[str, Any]:
    scores = {}

    for variable, valid_scores in VARIABLE_RANGES.items():
        scores[variable] = {
            "score": None,
            "rationale": "",
            "evidence_quotes": [],
            "valid_scores": valid_scores,
        }

    return {
        "id": case_id,
        "country": country,
        "year": year,
        "source_status": (
            "available | partial | unavailable"
        ),
        "scores": scores,
    }


def build_prompt(
    case_id: str,
    country: str,
    year: int,
    guideline: str,
    source_text: str,
) -> str:
    schema = build_schema(
        case_id=case_id,
        country=country,
        year=year,
    )

    return (
        "You are performing direct text-only CIRI coding for one "
        "country-year.\n\n"
        "The only case-specific evidence permitted is the SOURCE_TEXT "
        "below. Do not use general knowledge, remembered country facts, "
        "existing CIRI scores, training examples, country history, or "
        "previous model predictions.\n\n"
        f"CASE_ID: {case_id}\n"
        f"COUNTRY: {country}\n"
        f"YEAR: {year}\n\n"
        "===== BEGIN CODING GUIDE =====\n"
        f"{guideline.rstrip()}\n"
        "===== END CODING GUIDE =====\n\n"
        "===== BEGIN SOURCE_TEXT =====\n"
        f"{source_text.rstrip()}\n"
        "===== END SOURCE_TEXT =====\n\n"
        "Return one JSON object matching this structure. Replace every "
        "null score with one integer from that variable's valid_scores. "
        "Do not copy valid_scores into the response. Return no text "
        "outside the JSON.\n\n"
        f"{json.dumps(schema, ensure_ascii=False, indent=2)}"
    )


if not INDEX_FILE.exists():
    raise FileNotFoundError(INDEX_FILE)

if not GUIDELINE_FILE.exists():
    raise FileNotFoundError(GUIDELINE_FILE)

if PROMPT_FILE.exists():
    raise FileExistsError(
        f"Candidate prompt file already exists: {PROMPT_FILE}"
    )

print("Loading local Llama tokenizer...")

tokenizer = AutoTokenizer.from_pretrained(
    str(MODEL_PATH),
    local_files_only=True,
    use_fast=True,
)

print("Tokenizer loaded.")

guideline = GUIDELINE_FILE.read_text(
    encoding="utf-8",
    errors="ignore",
)

guideline_tokens = len(
    tokenizer.encode(
        guideline,
        add_special_tokens=False,
    )
)

guideline_sha = sha256_text(guideline)

index_rows = []

with INDEX_FILE.open(
    "r",
    encoding="utf-8",
    newline="",
) as handle:
    reader = csv.DictReader(
        handle,
        delimiter="\t",
    )

    for row in reader:
        index_rows.append(row)

if len(index_rows) != expected_rows:
    raise RuntimeError(
        f"Expected {expected_rows} index rows, found {len(index_rows)}"
    )

token_rows = []
prompt_rows = []
contamination_rows = []
source_marker_counts = Counter()

with PROMPT_FILE.open(
    "x",
    encoding="utf-8",
) as prompt_handle:
    for number, row in enumerate(
        index_rows,
        start=1,
    ):
        case_id = row["id"].strip()
        country = row["country"].strip()
        year = int(row["year"])
        source_path = Path(
            row["resolved_source_bundle_path"]
        )

        if not source_path.exists():
            raise FileNotFoundError(source_path)

        source_text = source_path.read_text(
            encoding="utf-8",
            errors="ignore",
        )

        source_sha = sha256_text(source_text)

        source_tokens = len(
            tokenizer.encode(
                source_text,
                add_special_tokens=False,
            )
        )

        prompt = build_prompt(
            case_id=case_id,
            country=country,
            year=year,
            guideline=guideline,
            source_text=source_text,
        )

        plain_tokens = len(
            tokenizer.encode(
                prompt,
                add_special_tokens=False,
            )
        )

        try:
            chat_tokens = len(
                tokenizer.apply_chat_template(
                    [
                        {
                            "role": "user",
                            "content": prompt,
                        }
                    ],
                    tokenize=True,
                    add_generation_prompt=True,
                )
            )
        except Exception:
            chat_tokens = plain_tokens

        conservative_tokens = max(
            plain_tokens,
            chat_tokens,
        )

        marker_flags = {}

        for marker_name, pattern in SOURCE_MARKERS.items():
            matched = bool(pattern.search(source_text))
            marker_flags[marker_name] = matched

            if matched:
                source_marker_counts[marker_name] += 1

        contamination_flags = []

        for contamination_name, pattern in (
            CONTAMINATION_PATTERNS.items()
        ):
            match = pattern.search(source_text)

            if not match:
                continue

            contamination_flags.append(
                contamination_name
            )

            start = max(0, match.start() - 100)
            end = min(
                len(source_text),
                match.end() + 200,
            )

            contamination_rows.append({
                "id": case_id,
                "country": country,
                "year": year,
                "source_path": str(source_path),
                "type": contamination_name,
                "snippet": compact_line(
                    source_text[start:end]
                ),
            })

        route = classify_route(
            conservative_tokens
        )

        token_row = {
            "id": case_id,
            "country": country,
            "year": year,
            "source_path": str(source_path),
            "source_characters": len(source_text),
            "source_tokens": source_tokens,
            "guideline_tokens": guideline_tokens,
            "prompt_tokens_plain": plain_tokens,
            "prompt_tokens_chat": chat_tokens,
            "prompt_tokens_conservative": (
                conservative_tokens
            ),
            "remaining_context_131k_before_output": (
                MAX_MODEL_LEN_131K
                - conservative_tokens
            ),
            "route": route,
            "has_hrr_marker": marker_flags["hrr"],
            "has_aiar_marker": marker_flags["aiar"],
            "has_unavailable_marker": (
                marker_flags["source_unavailable"]
            ),
            "contamination_flags": (
                ",".join(contamination_flags)
                if contamination_flags
                else "NONE"
            ),
        }

        token_rows.append(token_row)

        prompt_record = {
            "id": case_id,
            "country": country,
            "year": year,
            "run_name": (
                run_name
            ),
            "stage": "direct_scoring",
            "information_regime": (
                "guidelines_plus_target_year_source_text_only"
            ),
            "model_tag": "llama33_70b_longctx",
            "source_bundle_path": str(source_path),
            "source_sha256": source_sha,
            "guideline_path": str(GUIDELINE_FILE),
            "guideline_sha256": guideline_sha,
            "max_model_len": MAX_MODEL_LEN_131K,
            "reserved_output_tokens": (
                RESERVED_OUTPUT_TOKENS
            ),
            "safety_margin_tokens": (
                SAFETY_MARGIN_TOKENS
            ),
            "prompt_tokens_plain": plain_tokens,
            "prompt_tokens_chat": chat_tokens,
            "prompt_tokens_conservative": (
                conservative_tokens
            ),
            "route": route,
            "prompt": prompt,
        }

        prompt_handle.write(
            json.dumps(
                prompt_record,
                ensure_ascii=False,
            )
            + "\n"
        )

        if number % 100 == 0:
            print(
                f"Processed {number}/"
                f"{len(index_rows)}"
            )

with TOKEN_TSV.open(
    "w",
    encoding="utf-8",
    newline="",
) as handle:
    fieldnames = list(token_rows[0].keys())

    writer = csv.DictWriter(
        handle,
        fieldnames=fieldnames,
        delimiter="\t",
    )
    writer.writeheader()
    writer.writerows(token_rows)

with CONTAMINATION_FILE.open(
    "w",
    encoding="utf-8",
    newline="",
) as handle:
    fieldnames = [
        "id",
        "country",
        "year",
        "source_path",
        "type",
        "snippet",
    ]

    writer = csv.DictWriter(
        handle,
        fieldnames=fieldnames,
        delimiter="\t",
    )
    writer.writeheader()
    writer.writerows(contamination_rows)

prompt_counts = [
    row["prompt_tokens_conservative"]
    for row in token_rows
]

source_counts = [
    row["source_tokens"]
    for row in token_rows
]

source_characters = [
    row["source_characters"]
    for row in token_rows
]

route_counts = Counter(
    row["route"]
    for row in token_rows
)

largest = sorted(
    token_rows,
    key=lambda row: (
        -row["prompt_tokens_conservative"],
        row["id"],
    ),
)

sample_positions = sorted({
    0,
    len(largest) // 2,
    len(largest) - 1,
})

sample_records = [
    largest[position]
    for position in sample_positions
]

with SAMPLE_FILE.open(
    "w",
    encoding="utf-8",
) as handle:
    handle.write(
        "Samples are selected from the largest-sorted "
        "distribution: largest, middle, and smallest.\n\n"
    )

    for record in sample_records:
        source_path = Path(record["source_path"])
        source_text = source_path.read_text(
            encoding="utf-8",
            errors="ignore",
        )

        handle.write("=" * 100 + "\n")
        handle.write(
            f"ID: {record['id']}\n"
        )
        handle.write(
            f"COUNTRY: {record['country']}\n"
        )
        handle.write(
            f"YEAR: {record['year']}\n"
        )
        handle.write(
            f"SOURCE TOKENS: "
            f"{record['source_tokens']}\n"
        )
        handle.write(
            f"PROMPT TOKENS: "
            f"{record['prompt_tokens_conservative']}\n"
        )
        handle.write(
            f"PATH: {source_path}\n\n"
        )

        lines = source_text.splitlines()

        handle.write("FIRST 40 LINES:\n")

        for line_number, line in enumerate(
            lines[:40],
            start=1,
        ):
            handle.write(
                f"{line_number:4d}: "
                f"{line[:500]}\n"
            )

        handle.write("\nSOURCE-MARKER LINES:\n")

        marker_lines = []

        for line_number, line in enumerate(
            lines,
            start=1,
        ):
            if (
                SOURCE_MARKERS["hrr"].search(line)
                or SOURCE_MARKERS["aiar"].search(line)
                or SOURCE_MARKERS[
                    "source_unavailable"
                ].search(line)
            ):
                marker_lines.append(
                    (line_number, line)
                )

        for line_number, line in marker_lines[:80]:
            handle.write(
                f"{line_number:4d}: "
                f"{line[:500]}\n"
            )

        if not marker_lines:
            handle.write(
                "NO EXPLICIT HRR/AIAR MARKER LINE FOUND\n"
            )

        handle.write("\n")

with REPORT_FILE.open(
    "w",
    encoding="utf-8",
) as handle:
    handle.write(
        f"# B4 {period} prompt and token audit\n\n"
    )

    handle.write("## Configuration\n\n")
    handle.write(
        f"- Cases: {len(token_rows)}\n"
    )
    handle.write(
        f"- Guideline: `{GUIDELINE_FILE}`\n"
    )
    handle.write(
        f"- Guideline SHA256: `{guideline_sha}`\n"
    )
    handle.write(
        f"- Guideline tokens: "
        f"{guideline_tokens:,}\n"
    )
    handle.write(
        f"- Candidate prompt file: "
        f"`{PROMPT_FILE}`\n"
    )
    handle.write(
        f"- Reserved output tokens: "
        f"{RESERVED_OUTPUT_TOKENS:,}\n"
    )
    handle.write(
        f"- Safety margin tokens: "
        f"{SAFETY_MARGIN_TOKENS:,}\n"
    )
    handle.write(
        f"- Usable prompt budget at 65,536: "
        f"{USABLE_PROMPT_65K:,}\n"
    )
    handle.write(
        f"- Usable prompt budget at 131,072: "
        f"{USABLE_PROMPT_131K:,}\n\n"
    )

    handle.write("## Source-size distribution\n\n")
    handle.write(
        "| Metric | Characters | Llama tokens |\n"
    )
    handle.write("|---|---:|---:|\n")

    distribution_points = [
        ("Minimum", 0.00),
        ("Median", 0.50),
        ("P90", 0.90),
        ("P95", 0.95),
        ("P99", 0.99),
        ("Maximum", 1.00),
    ]

    for label, probability in distribution_points:
        handle.write(
            f"| {label} | "
            f"{percentile(source_characters, probability):,} | "
            f"{percentile(source_counts, probability):,} |\n"
        )

    handle.write(
        "\n## Exact full-prompt distribution\n\n"
    )
    handle.write(
        "| Metric | Conservative prompt tokens |\n"
    )
    handle.write("|---|---:|\n")

    for label, probability in distribution_points:
        handle.write(
            f"| {label} | "
            f"{percentile(prompt_counts, probability):,} |\n"
        )

    handle.write("\n## Context routing\n\n")
    handle.write(
        "| Route | Cases |\n"
    )
    handle.write("|---|---:|\n")

    for route in [
        "FIT_65K",
        "FIT_131K_ONLY",
        "OVER_131K",
    ]:
        handle.write(
            f"| {route} | "
            f"{route_counts[route]} |\n"
        )

    handle.write(
        "\n## Source section markers\n\n"
    )
    handle.write(
        f"- HRR marker found: "
        f"{source_marker_counts['hrr']} cases\n"
    )
    handle.write(
        f"- AIAR marker found: "
        f"{source_marker_counts['aiar']} cases\n"
    )
    handle.write(
        f"- Source-unavailable marker found: "
        f"{source_marker_counts['source_unavailable']} cases\n"
    )
    handle.write(
        f"- Potential contamination matches: "
        f"{len(contamination_rows)}\n\n"
    )

    handle.write(
        "## Thirty largest complete prompts\n\n"
    )
    handle.write(
        "| Rank | ID | Country | Year | "
        "Source tokens | Prompt tokens | Route |\n"
    )
    handle.write(
        "|---:|---|---|---:|---:|---:|---|\n"
    )

    for rank, record in enumerate(
        largest[:30],
        start=1,
    ):
        handle.write(
            f"| {rank} | `{record['id']}` | "
            f"{record['country']} | "
            f"{record['year']} | "
            f"{record['source_tokens']:,} | "
            f"{record['prompt_tokens_conservative']:,} | "
            f"{record['route']} |\n"
        )

    handle.write("\n## Safety decision\n\n")

    if route_counts["OVER_131K"] == 0:
        handle.write(
            "All candidate prompts fit the 131,072-token "
            "configuration with the reserved output allowance "
            "and safety margin. No source truncation is required.\n"
        )
    else:
        handle.write(
            f"{route_counts['OVER_131K']} prompts exceed the safe "
            "131,072-token budget. Do not submit the full run until "
            "a source-preserving split strategy is defined for "
            "those cases. No source was truncated by this builder.\n"
        )

print()
print(f"Wrote {PROMPT_FILE}")
print(f"Wrote {TOKEN_TSV}")
print(f"Wrote {REPORT_FILE}")
print(f"Wrote {SAMPLE_FILE}")
print(f"Wrote {CONTAMINATION_FILE}")
print()
print(f"Cases: {len(token_rows)}")
print(f"Guideline tokens: {guideline_tokens}")
print(
    "Maximum conservative prompt tokens: "
    f"{max(prompt_counts)}"
)
print(
    "Routes: "
    + ", ".join(
        f"{route}={route_counts[route]}"
        for route in [
            "FIT_65K",
            "FIT_131K_ONLY",
            "OVER_131K",
        ]
    )
)
print(
    "Potential contamination matches: "
    f"{len(contamination_rows)}"
)
