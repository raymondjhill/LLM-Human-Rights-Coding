#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

ACTIVE_VARS = [
    "DISAP", "KILL", "POLPRIS", "TORT",
    "ASSN", "WORKER", "SPEECH",
    "FORMOV_H", "DOMMOV_H", "RELFRE_H",
    "ELECSD", "WECON", "WOPOL", "WOSOC", "INJUD",
]

VARIABLE_DEFINITIONS = """
VARIABLE DEFINITIONS

DISAP (Disappearances)
Extent to which individuals are forcibly disappeared by state agents or with state involvement.
0 = widespread or systematic disappearances
1 = occasional or limited disappearances
2 = no known disappearances

KILL (Extrajudicial killing)
Extent to which state agents carry out killings outside legal processes.
0 = frequent or systematic extrajudicial killings
1 = occasional or limited extrajudicial killings
2 = no known extrajudicial killings

POLPRIS (Political imprisonment)
Extent to which individuals are imprisoned for political reasons.
0 = many political prisoners or widespread use of political imprisonment
1 = some political imprisonment
2 = no political imprisonment

TORT (Torture)
Extent to which state agents use torture or cruel, inhuman, or degrading treatment.
0 = widespread or systematic torture
1 = occasional or limited use of torture
2 = no known torture

ASSN (Freedom of assembly and association)
Extent to which individuals can organize, protest, and form associations without interference.
0 = severely restricted or prohibited
1 = partially restricted
2 = largely free

WORKER (Worker rights)
Extent to which workers can organize, bargain collectively, and exercise labor rights.
0 = severely restricted
1 = partially restricted
2 = largely protected

SPEECH (Freedom of speech)
Extent to which individuals can express opinions without censorship or punishment.
0 = severely restricted
1 = partially restricted
2 = largely free

FORMOV_H (Freedom of foreign movement)
Extent to which individuals can leave and return to the country.
0 = heavily restricted or denied
1 = partially restricted
2 = largely unrestricted

DOMMOV_H (Freedom of domestic movement)
Extent to which individuals can move freely within the country.
0 = heavily restricted
1 = partially restricted
2 = largely unrestricted

RELFRE_H (Freedom of religion)
Extent to which individuals can practice religion freely.
0 = heavily restricted or controlled
1 = partially restricted
2 = largely unrestricted

ELECSD (Electoral self-determination)
Extent to which political leaders are chosen through meaningful and competitive elections.
0 = no meaningful electoral process
1 = limited, flawed, or constrained elections
2 = competitive and meaningful elections

INJUD (Independence of judiciary)
Extent to which courts operate independently of political influence.
0 = not independent
1 = partially independent
2 = largely independent

WECON (Women's economic rights)
Extent to which women have equal rights in economic activity.
0 = severely restricted
1 = partially restricted
2 = moderately protected
3 = fully protected

WOPOL (Women's political rights)
Extent to which women can participate in political life.
0 = severely restricted
1 = partially restricted
2 = moderately protected
3 = fully protected

WOSOC (Women's social rights)
Extent to which women have equal rights in social and cultural life.
0 = severely restricted
1 = partially restricted
2 = moderately protected
3 = fully protected
""".strip()

PROMPT_TEMPLATE = """You are evaluating human-rights conditions for a specific country-year.

TASK
Estimate the values of the listed human-rights variables using your general knowledge of the country and year, guided by the conceptual variable definitions below.

Use the definitions below to guide your judgments. Do not assume these definitions correspond exactly to any existing dataset or prior coding system. You are not reproducing any known dataset. Make your own independent assessment based on the definitions and your general knowledge.

COUNTRY-YEAR EXISTENCE RULE
If the named country did not exist as a sovereign or separately assessable political entity in the specified year, set "country_year_exists": false and set every variable score to null.

If the country did exist or is reasonably assessable for that year, set "country_year_exists": true and provide integer scores for all variables.

Do not use country_year_exists=false merely because information is uncertain, limited, the country was occupied, in conflict, colonized, newly independent, renamed, or politically unstable. Use false only when the country-year is not meaningfully applicable.

CONSTRAINTS
- Do NOT use external tools, retrieval, or hidden data.
- Do NOT fabricate quotes, documents, or specific sources.
- Do NOT assume one right determines another.
- Do NOT try to reproduce known coded results from memory.
- If uncertain, make your best estimate and clearly indicate uncertainty.

IMPORTANT
Do NOT assign the same score to all variables by default.
Each variable captures a distinct aspect of human rights and must be evaluated independently.
A country may perform poorly in some areas, such as political imprisonment, while performing differently in others, such as women's social rights or movement rights.
You must consider each variable separately and avoid applying a single overall judgment across all variables.

VARIABLE NAME REQUIREMENTS
Use exactly these variable keys and no others:
DISAP, KILL, POLPRIS, TORT, ASSN, WORKER, SPEECH, FORMOV_H, DOMMOV_H, RELFRE_H, ELECSD, WECON, WOPOL, WOSOC, INJUD.
The religion variable key is exactly RELFRE_H.

{variable_definitions}

SCORING RULES
- If country_year_exists is true, all scores MUST be integers.
- If country_year_exists is false, all scores MUST be null.
- Use ONLY the allowed ranges above.

CONFIDENCE GUIDELINES
- 0.900-1.000 = very high confidence
- 0.600-0.899 = moderate confidence
- 0.300-0.599 = weak or mixed confidence
- 0.000-0.299 = highly uncertain

OUTPUT RULES
- Return valid JSON ONLY.
- Do not include markdown or commentary outside JSON.
- evidence_quotes must always be [].
- Include country_year_exists at the top level.
- For each variable, provide:
  - score (integer if country_year_exists=true; null if country_year_exists=false)
  - confidence (0 to 1)
  - evidence_quotes (always [])
  - rationale (brief)
  - uncertainty_flag (true/false)

JSON TEMPLATE
{{
  "country": "<country>",
  "year": <year>,
  "country_year_exists": true,
  "predictions": {{
    "DISAP": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "KILL": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "POLPRIS": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "TORT": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "ASSN": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "WORKER": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "SPEECH": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "FORMOV_H": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "DOMMOV_H": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "RELFRE_H": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "ELECSD": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "WECON": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "WOPOL": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "WOSOC": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}},
    "INJUD": {{"score": 0, "confidence": 0.0, "evidence_quotes": [], "rationale": "", "uncertainty_flag": true}}
  }}
}}

Country: {country}
Year: {year}
Variables to estimate: {variables}

Return JSON only.
"""


def build_prompt(country: str, year: int) -> str:
    return PROMPT_TEMPLATE.format(
        country=country,
        year=year,
        variables=", ".join(ACTIVE_VARS),
        variable_definitions=VARIABLE_DEFINITIONS,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--countries", required=True, help="CSV with a 'country' column.")
    parser.add_argument("--output", required=True, help="Output JSONL prompt file.")
    parser.add_argument("--start-year", type=int, default=1977)
    parser.add_argument("--end-year", type=int, default=2025)
    args = parser.parse_args()

    countries_df = pd.read_csv(args.countries)
    if "country" not in countries_df.columns:
        raise ValueError("Country file must contain a column named 'country'.")

    countries = (
        countries_df["country"]
        .dropna()
        .astype(str)
        .str.strip()
        .replace("", pd.NA)
        .dropna()
        .drop_duplicates()
        .sort_values()
        .tolist()
    )

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    n_written = 0
    with out_path.open("w", encoding="utf-8") as f:
        for country in countries:
            for year in range(args.start_year, args.end_year + 1):
                rec = {
                    "id": f"{country}_{year}",
                    "country": country,
                    "year": year,
                    "mode": "b1_definitions_1977_2025_with_dne",
                    "prompt": build_prompt(country, year),
                }
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                n_written += 1

    print(f"Countries read: {len(countries)}")
    print(f"Prompts written: {n_written} -> {out_path}")
    print(f"Year range requested: {args.start_year}-{args.end_year}")


if __name__ == "__main__":
    main()
