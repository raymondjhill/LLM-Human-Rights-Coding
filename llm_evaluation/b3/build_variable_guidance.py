#!/usr/bin/env python3
import argparse
import json
import re
from pathlib import Path

TARGETS = [
    "DISAP", "KILL", "POLPRIS", "TORT", "ASSN", "WORKER", "SPEECH",
    "FORMOV_H", "DOMMOV_H", "RELFRE_H", "ELECSD",
    "WECON", "WOPOL", "WOSOC", "INJUD",
]

SCORE_RANGES = {
    "DISAP": [0, 1, 2],
    "KILL": [0, 1, 2],
    "POLPRIS": [0, 1, 2],
    "TORT": [0, 1, 2],
    "ASSN": [0, 1, 2],
    "WORKER": [0, 1, 2],
    "SPEECH": [0, 1, 2],
    "FORMOV_H": [0, 1, 2],
    "DOMMOV_H": [0, 1, 2],
    "RELFRE_H": [0, 1, 2],
    "ELECSD": [0, 1, 2],
    "WECON": [0, 1, 2, 3],
    "WOPOL": [0, 1, 2, 3],
    "WOSOC": [0, 1, 2, 3],
    "INJUD": [0, 1, 2],
}

def get_text(obj):
    if isinstance(obj.get("messages"), list):
        return "\n\n".join(str(m.get("content", "")) for m in obj["messages"] if isinstance(m, dict))
    for k in ["prompt", "input", "instruction", "text"]:
        if isinstance(obj.get(k), str):
            return obj[k]
    return json.dumps(obj, ensure_ascii=False)

def set_prompt(obj, new_text):
    if isinstance(obj.get("messages"), list):
        obj["messages"] = [{"role": "user", "content": new_text}]
        return obj
    for k in ["prompt", "input", "instruction", "text"]:
        if isinstance(obj.get(k), str):
            obj[k] = new_text
            return obj
    obj["prompt"] = new_text
    return obj

def extract_country_year(obj, text):
    country = obj.get("country") or obj.get("Country") or obj.get("country_name")
    year = obj.get("year") or obj.get("Year")

    if country is None:
        m = re.search(r"(?:Country|country)\s*[:=]\s*([A-Za-z0-9 .,'()\-]+)", text)
        if m:
            country = m.group(1).strip()

    if year is None:
        m = re.search(r"(?:Year|year)\s*[:=]\s*(\d{4})", text)
        if m:
            year = int(m.group(1))

    return country, year

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--guideline-dir", default="guidelines/b3varfg")
    ap.add_argument("--baseline-name", default="b3varfg")
    args = ap.parse_args()

    guideline_dir = Path(args.guideline_dir)
    guides = {v: (guideline_dir / f"{v}.md").read_text(encoding="utf-8") for v in TARGETS}

    inp = Path(args.input)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)

    n_in = 0
    n_out = 0
    max_chars = 0

    with inp.open("r", encoding="utf-8") as f, out.open("w", encoding="utf-8") as g:
        for row_idx, line in enumerate(f, start=1):
            if not line.strip():
                continue
            base = json.loads(line)
            old_text = get_text(base)
            country, year = extract_country_year(base, old_text)
            n_in += 1

            for var in TARGETS:
                obj = dict(base)
                obj["baseline_name"] = args.baseline_name
                obj["target_variable"] = var
                obj["valid_scores"] = SCORE_RANGES[var]
                if country is not None:
                    obj["country"] = country
                if year is not None:
                    obj["year"] = year

                prompt = f"""
You are coding one CIRI/B3 human-rights variable for one country-year.

Return exactly one JSON object with this schema:
{{
  "country": <country name if known>,
  "year": <year if known>,
  "variable": "{var}",
  "score": <one of {SCORE_RANGES[var]}>,
  "rationale": <brief explanation>
}}

Do not return any other variables. Do not return invalid scores, NA, unknown, or missing.

COUNTRY-YEAR METADATA:
country = {country}
year = {year}
target_variable = {var}
valid_scores = {SCORE_RANGES[var]}

BEGIN VARIABLE-SPECIFIC CIRI GUIDANCE FOR {var}
{guides[var]}
END VARIABLE-SPECIFIC CIRI GUIDANCE FOR {var}

BEGIN ORIGINAL BASELINE CONTEXT / COUNTRY HISTORY / LABELED EXAMPLES
The following is the original B2-style prompt context for this country-year. Use it only as supporting context. The target for this prompt is {var} only.

{old_text}
END ORIGINAL BASELINE CONTEXT / COUNTRY HISTORY / LABELED EXAMPLES

Now code only {var} for country={country}, year={year}.
""".strip()

                obj = set_prompt(obj, prompt)
                obj["prompt_id"] = f"{args.baseline_name}_{row_idx:06d}_{var}"

                s = json.dumps(obj, ensure_ascii=False)
                max_chars = max(max_chars, len(s))
                g.write(s + "\n")
                n_out += 1

    print(f"Read {n_in} source prompts from {inp}")
    print(f"Wrote {n_out} variable-specific prompts to {out}")
    print(f"Max JSON chars: {max_chars}")

if __name__ == "__main__":
    main()
