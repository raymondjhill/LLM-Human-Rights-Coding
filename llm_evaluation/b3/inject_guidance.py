#!/usr/bin/env python3
import argparse
import json
from pathlib import Path

MARKER = "{{CIRI_GUIDELINES}}"

def load_guidelines(path: Path) -> str:
    text = path.read_text(encoding="utf-8").strip()
    return (
        "\n\n"
        "BEGIN CONSOLIDATED CIRI CODING GUIDELINES FOR B3\n\n"
        + text +
        "\n\nEND CONSOLIDATED CIRI CODING GUIDELINES FOR B3\n\n"
    )

def inject_into_obj(obj, guide_text: str):
    # Preferred chat format.
    if isinstance(obj.get("messages"), list):
        messages = obj["messages"]
        inserted = False
        for m in messages:
            if isinstance(m, dict) and m.get("role") == "system" and isinstance(m.get("content"), str):
                m["content"] = m["content"].replace(MARKER, guide_text)
                if guide_text not in m["content"]:
                    m["content"] = m["content"].rstrip() + guide_text
                inserted = True
                break
        if not inserted:
            messages.insert(0, {"role": "system", "content": guide_text.strip()})
        return obj

    # Common single-prompt format.
    for key in ("prompt", "input", "instruction"):
        if isinstance(obj.get(key), str):
            if MARKER in obj[key]:
                obj[key] = obj[key].replace(MARKER, guide_text)
            else:
                obj[key] = guide_text + obj[key]
            return obj

    # Fallback: preserve row but add guidelines field.
    obj["ciri_b3_guidelines"] = guide_text
    return obj

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--guidelines", required=True)
    args = ap.parse_args()

    inp = Path(args.input)
    out = Path(args.output)
    guide = load_guidelines(Path(args.guidelines))

    out.parent.mkdir(parents=True, exist_ok=True)

    n = 0
    with inp.open("r", encoding="utf-8") as f, out.open("w", encoding="utf-8") as g:
        for line in f:
            if not line.strip():
                continue
            obj = json.loads(line)
            obj = inject_into_obj(obj, guide)
            obj["baseline_name"] = "b3"
            obj["guidelines_file"] = str(Path(args.guidelines))
            g.write(json.dumps(obj, ensure_ascii=False) + "\n")
            n += 1

    print(f"Wrote {n} B3 prompts to {out}")

if __name__ == "__main__":
    main()
