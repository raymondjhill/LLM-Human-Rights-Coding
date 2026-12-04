# LLM inference code

Code only; no third-party labels, guideline texts, reports, prompt archives, or model weights are distributed here. The original inputs must be obtained separately where permitted. The documentary prompt benchmark is not distributed. This code is not a complete verified rerun pipeline.

## Prompt construction

From this directory, with Python and pandas installed:

```
python b1/build_prompts.py --countries INPUT/countries.csv --output b1.jsonl --start-year 2004 --end-year 2007
python b2/build_prompts.py --context-csv INPUT/ciri_final_train.csv --target-csv INPUT/ciri_final_validation.csv --mode validation --output b2.jsonl
python b3/inject_guidance.py --input b2.jsonl --output b3.jsonl --guidelines INPUT/CIRI_B3_CONSOLIDATED_CODING_GUIDELINES.md
python b3/build_variable_guidance.py --help
```

For B2 test use the 1981–2007 refit context and metadata-only 2008–2011 targets with mode test. For rolling use only historical context and prior years' revealed labels; never use the reconstructed database. The rolling orchestration uses the shared B2 prompt builder from this repository. Its expected input layout and workbook audit prerequisites must be supplied.

The shared B4 builder is invoked as `python b4/build_prompts.py --period validation` (or `test` or `rolling`). It uses environment variables CIRI_B4_PROJECT (writable output root), CIRI_B4_INDEX (period-specific index TSV with paths resolved to local source texts), CIRI_B4_GUIDELINES (original text-only guidelines), CIRI_B4_TOKENIZER (local exact Llama tokenizer snapshot). The source text bundles are required separately. The shared builder retains the original period-specific sample sizes, prompt filenames and run identifiers. The report heading reflects the selected period. Full uses full/build_prompts.py --help; requires exact source manifest, guidance, context and original run parameters. Exact match to the archived Full prompts has not been established.

## Inference

Original distinct runner implementations are retained because their arguments and runtime behavior differ. Use --help and the matching original settings. GPU execution is not tested. The optional Transformers backend calls in the refit, variable-guidance and long-context runners now use the declared constructor argument names; the vLLM branches are unchanged. B4 validation used Llama-3.3-70B-Instruct, vLLM, temperature 0, top-p 1, tensor parallel 4, bfloat16, chunk size 1, max-new-tokens 4096, max-model-len 131072, GPU memory utilization 0.90. Do not assume these settings apply to all runs.

## Tests

Python compilation passed for all included scripts. CPU prompt construction exit codes: B1 0, B2 0, B3 0 (0 is success). These are smoke tests, not exact archived-prompt equivalence tests. B4, Full, rolling orchestration and GPU inference remain untested. The exact original software environment and input availability limit independent end-to-end reruns.
