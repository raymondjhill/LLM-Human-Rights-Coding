#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import base64
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


@dataclass
class PromptRecord:
    rec_id: str
    country: str
    year: int
    prompt: str


def load_jsonl(path: Path) -> List[PromptRecord]:
    rows: List[PromptRecord] = []

    with path.open("r", encoding="utf-8") as f:
        for i, line in enumerate(f, start=1):
            if not line.strip():
                continue

            obj = json.loads(line)
            for k in ["id", "country", "year", "prompt"]:
                if k not in obj:
                    raise ValueError(f"Missing key {k} on line {i}")

            rows.append(
                PromptRecord(
                    rec_id=str(obj["id"]),
                    country=str(obj["country"]),
                    year=int(obj["year"]),
                    prompt=str(obj["prompt"]),
                )
            )

    return rows


def read_completed_ids(output_path: Path) -> set[str]:
    completed = set()

    if not output_path.exists():
        return completed

    with output_path.open("r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue

            try:
                obj = json.loads(line)
                if "id" in obj:
                    completed.add(str(obj["id"]))
            except json.JSONDecodeError:
                # Ignore partial/corrupt trailing lines from interrupted runs.
                pass

    return completed


def chunk_records(records: List[PromptRecord], chunk_size: int):
    for i in range(0, len(records), chunk_size):
        yield records[i:i + chunk_size]


def extract_first_json_object(text: str):
    """Return first valid complete top-level JSON object from model text, or None.

    This scans all opening braces because Mixtral may emit prose before JSON,
    and prose can contain earlier brace-like fragments.
    """
    if not text:
        return None

    for start in [i for i, ch in enumerate(text) if ch == "{"]:
        depth = 0
        in_string = False
        escape = False

        for i in range(start, len(text)):
            ch = text[i]

            if in_string:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_string = False
                continue

            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start:i + 1]
                    try:
                        obj = json.loads(candidate)
                    except Exception:
                        break
                    if isinstance(obj, dict):
                        return obj
                    break

    return None

def normalize_output(
    rec: PromptRecord,
    raw_text: str,
    model_name: str,
    backend: str,
    temperature: float,
    max_new_tokens: int,
) -> Dict[str, Any]:
    parsed = extract_first_json_object(raw_text)

    return {
        "id": rec.rec_id,
        "country": rec.country,
        "year": rec.year,
        "prompt": rec.prompt,
        "raw_text": raw_text,
        "parsed_json": parsed,
        "parse_success": parsed is not None,
        "model_name": model_name,
        "backend": backend,
        "temperature": temperature,
        "max_new_tokens": max_new_tokens,
    }


def write_jsonl(path: Path, records: Iterable[Dict[str, Any]]) -> None:
    with path.open("a", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        f.flush()


def build_messages(prompt: str, system_prompt: Optional[str]) -> List[Dict[str, str]]:
    msgs = []

    if system_prompt:
        msgs.append({"role": "system", "content": system_prompt})

    msgs.append({"role": "user", "content": prompt})
    return msgs


class TransformersRunner:
    """Persistent Transformers backend.

    Loads tokenizer/model once, then reuses them for all chunks.
    """

    def __init__(
        self,
        model_name: str,
        system_prompt: Optional[str],
        max_new_tokens: int,
        temperature: float,
        top_p: float,
        trust_remote_code: bool,
        seed: Optional[int],
        device_map: str,
        torch_dtype: str,
    ) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.model_name = model_name
        self.system_prompt = system_prompt
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature
        self.top_p = top_p

        if seed is not None:
            try:
                torch.manual_seed(seed)
            except Exception:
                pass

        dtype_map = {
            "auto": "auto",
            "float16": torch.float16,
            "bfloat16": torch.bfloat16,
            "float32": torch.float32,
        }

        print(f"Loading tokenizer once: {model_name}")
        self.tokenizer = AutoTokenizer.from_pretrained(
            model_name,
            trust_remote_code=trust_remote_code,
        )

        print(f"Loading model once: {model_name}")
        self.model = AutoModelForCausalLM.from_pretrained(
            model_name,
            trust_remote_code=trust_remote_code,
            device_map=device_map,
            torch_dtype=dtype_map.get(torch_dtype, "auto"),
        )
        self.model.eval()

    def format_prompt(self, rec: PromptRecord) -> str:
        msgs = build_messages(rec.prompt, self.system_prompt)

        try:
            return self.tokenizer.apply_chat_template(
                msgs,
                tokenize=False,
                add_generation_prompt=True,
            )
        except Exception:
            return (
                (f"System:\n{self.system_prompt}\n\n" if self.system_prompt else "")
                + f"User:\n{rec.prompt}\n\nAssistant:\n"
            )

    def generate_chunk(self, chunk: List[PromptRecord]) -> List[Dict[str, Any]]:
        batch_out = []

        for rec in chunk:
            input_text = self.format_prompt(rec)
            inputs = self.tokenizer(input_text, return_tensors="pt")
            inputs = {k: v.to(self.model.device) for k, v in inputs.items()}

            kwargs = {
                "max_new_tokens": self.max_new_tokens,
                "do_sample": self.temperature > 0,
                "temperature": self.temperature if self.temperature > 0 else None,
                "top_p": self.top_p if self.temperature > 0 else None,
                "pad_token_id": self.tokenizer.eos_token_id,
            }
            kwargs = {k: v for k, v in kwargs.items() if v is not None}

            with self.torch.no_grad():
                outputs = self.model.generate(**inputs, **kwargs)

            gen = outputs[0][inputs["input_ids"].shape[1]:]
            raw_text = self.tokenizer.decode(gen, skip_special_tokens=True)

            batch_out.append(
                normalize_output(
                    rec,
                    raw_text,
                    self.model_name,
                    "transformers",
                    self.temperature,
                    self.max_new_tokens,
                )
            )

        return batch_out


class VLLMRunner:
    """Persistent vLLM backend.

    Loads vLLM engine once, then reuses it for all chunks.
    """

    def __init__(
        self,
        model_name: str,
        system_prompt: Optional[str],
        max_new_tokens: int,
        temperature: float,
        top_p: float,
        tensor_parallel_size: int,
        gpu_memory_utilization: float,
        dtype: str,
        trust_remote_code: bool,
        seed: Optional[int],
        max_model_len: Optional[int] = None,
        hf_overrides: Optional[dict] = None,
    ) -> None:
        from vllm import LLM, SamplingParams

        self.model_name = model_name
        self.system_prompt = system_prompt
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature
        self.top_p = top_p
        self.SamplingParams = SamplingParams

        print(f"Loading vLLM engine once: {model_name}")
        self.llm = LLM(
            model=model_name,
            tensor_parallel_size=tensor_parallel_size,
            gpu_memory_utilization=gpu_memory_utilization,
            dtype=dtype,
            trust_remote_code=trust_remote_code,
            seed=seed,
            max_model_len=max_model_len,
            hf_overrides=hf_overrides,
        )
        self.tokenizer = self.llm.get_tokenizer()

    def format_prompt(self, rec: PromptRecord) -> str:
        msgs = build_messages(rec.prompt, self.system_prompt)

        try:
            return self.tokenizer.apply_chat_template(
                msgs,
                tokenize=False,
                add_generation_prompt=True,
            )
        except Exception:
            return (
                (f"System:\n{self.system_prompt}\n\n" if self.system_prompt else "")
                + f"User:\n{rec.prompt}\n\nAssistant:\n"
            )

    def generate_chunk(self, chunk: List[PromptRecord]) -> List[Dict[str, Any]]:
        formatted = [self.format_prompt(rec) for rec in chunk]
        params = self.SamplingParams(
            temperature=self.temperature,
            top_p=self.top_p,
            max_tokens=self.max_new_tokens,
        )

        outs = self.llm.generate(formatted, params)

        return [
            normalize_output(
                rec,
                out.outputs[0].text if out.outputs else "",
                self.model_name,
                "vllm",
                self.temperature,
                self.max_new_tokens,
            )
            for rec, out in zip(chunk, outs)
        ]


def parse_args():
    p = argparse.ArgumentParser()

    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--backend", choices=["vllm", "transformers"], default="vllm")
    p.add_argument("--system-prompt-file", default=None)
    p.add_argument("--chunk-size", type=int, default=32)
    p.add_argument("--max-new-tokens", type=int, default=2048)
    p.add_argument("--temperature", type=float, default=0.0)
    p.add_argument("--top-p", type=float, default=1.0)
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--trust-remote-code", action="store_true")
    p.add_argument("--tensor-parallel-size", type=int, default=1)
    p.add_argument("--gpu-memory-utilization", type=float, default=0.90)
    p.add_argument("--dtype", choices=["auto", "float16", "bfloat16", "float32"], default="auto")
    p.add_argument("--max-model-len", type=int, default=None)
    p.add_argument("--hf-overrides", default=None, help="JSON string passed to vLLM LLM(..., hf_overrides=...).")
    p.add_argument("--hf-overrides-b64", default=None, help="Base64-encoded JSON string passed to vLLM LLM(..., hf_overrides=...).")
    p.add_argument("--device-map", default="auto")

    return p.parse_args()


def build_runner(args, system_prompt: Optional[str]):
    hf_overrides_text = None
    if getattr(args, "hf_overrides_b64", None):
        hf_overrides_text = base64.b64decode(args.hf_overrides_b64).decode("utf-8")
    elif getattr(args, "hf_overrides", None):
        hf_overrides_text = args.hf_overrides

    hf_overrides = json.loads(hf_overrides_text) if hf_overrides_text else None
    if hf_overrides is not None:
        print(f"HF_OVERRIDES={hf_overrides}")
    if args.backend == "vllm":
        return VLLMRunner(
            model_name=args.model,
            system_prompt=system_prompt,
            max_new_tokens=args.max_new_tokens,
            temperature=args.temperature,
            top_p=args.top_p,
            tensor_parallel_size=args.tensor_parallel_size,
            gpu_memory_utilization=args.gpu_memory_utilization,
            dtype=args.dtype,
            trust_remote_code=args.trust_remote_code,
            seed=args.seed,
            max_model_len=args.max_model_len,
        )
    return TransformersRunner(
        model_name=args.model,
        system_prompt=system_prompt,
        max_new_tokens=args.max_new_tokens,
        temperature=args.temperature,
        top_p=args.top_p,
        device_map=args.device_map,
        torch_dtype=args.dtype,
        trust_remote_code=args.trust_remote_code,
        seed=args.seed,
    )


def main() -> None:
    args = parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if args.overwrite and output_path.exists():
        output_path.unlink()

    system_prompt = (
        Path(args.system_prompt_file).read_text(encoding="utf-8").strip()
        if args.system_prompt_file
        else None
    )

    all_rows = load_jsonl(input_path)
    if args.limit is not None:
        all_rows = all_rows[:args.limit]

    completed = read_completed_ids(output_path)
    rows = [r for r in all_rows if r.rec_id not in completed]

    print(f"Input prompts: {len(all_rows)} | completed: {len(completed)} | remaining: {len(rows)}")

    if not rows:
        print("Nothing to do.")
        return

    total_chunks = math.ceil(len(rows) / args.chunk_size)
    start = time.time()

    runner = build_runner(args, system_prompt)

    for idx, chunk in enumerate(chunk_records(rows, args.chunk_size), start=1):
        t0 = time.time()
        records = runner.generate_chunk(chunk)
        write_jsonl(output_path, records)

        print(
            f"[{idx}/{total_chunks}] "
            f"chunk_size={len(chunk)} "
            f"chunk_seconds={time.time() - t0:.1f} "
            f"total_seconds={time.time() - start:.1f}"
        )

    print("Inference complete.")


if __name__ == "__main__":
    main()
