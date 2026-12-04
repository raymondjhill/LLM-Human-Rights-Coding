#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

import pandas as pd

MODELS = ["llama33_70b", "qwen25_72b", "mixtral8x22b"]
VARS = ["DISAP", "KILL", "POLPRIS", "TORT", "ASSN", "WORKER", "SPEECH", "FORMOV_H", "DOMMOV_H", "RELFRE_H", "ELECSD", "WECON", "WOPOL", "WOSOC", "INJUD"]
MAX_SCORE = {v: 2 for v in VARS}
MAX_SCORE.update({"WECON": 3, "WOPOL": 3, "WOSOC": 3})


def sha256(path: Path) -> str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for c in iter(lambda:f.read(1024*1024),b''): h.update(c)
    return h.hexdigest()


def rows(path: Path):
    with path.open(encoding='utf-8') as f: return [json.loads(x) for x in f if x.strip()]


def score_map(rec):
    parsed=rec.get('parsed_json')
    if not isinstance(parsed,dict): raise ValueError(f"Parse failure for {rec.get('id')}")
    exists=parsed.get('country_year_exists',True)
    preds=parsed.get('predictions')
    if not isinstance(preds,dict): raise ValueError(f"Missing predictions for {rec.get('id')}")
    out={}
    for v in VARS:
        item=preds.get(v)
        score=item.get('score') if isinstance(item,dict) else None
        if exists is False:
            if score is not None: raise ValueError(f"DNE row has non-null {v}: {rec.get('id')}")
            out[v]=None; continue
        if isinstance(score,bool) or not isinstance(score,(int,float)) or int(score)!=score or not 0<=int(score)<=MAX_SCORE[v]:
            raise ValueError(f"Invalid {v} score for {rec.get('id')}: {score}")
        out[v]=int(score)
    return out


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--root',required=True); ap.add_argument('--year',type=int,required=True); args=ap.parse_args()
    root=Path(args.root).resolve(); y=args.year; yr=root/'outputs'/f'year_{y}'; pre=yr/'preflight'; pred=yr/'predictions'; comb=yr/'combined'
    pass_path=pre/'PREFLIGHT_PASS.json'
    if not pass_path.exists(): raise FileNotFoundError('Missing preflight PASS')
    preflight=json.loads(pass_path.read_text())
    prompt_path=pre/f'b2_rolling_{y}.jsonl'
    if sha256(prompt_path)!=preflight['prompt_sha256']: raise ValueError('Prompt hash changed after preflight')
    expected=rows(prompt_path); expected_ids=[r['id'] for r in expected]; shard_manifest=pd.read_csv(pre/'shard_manifest.csv')
    summary={}
    for model in MODELS:
        all_rows=[]
        for s in shard_manifest.itertuples(index=False):
            p=pred/f'{model}_b2_rolling_{y}_shard_{int(s.shard_id):03d}.jsonl'
            if not p.exists(): raise FileNotFoundError(p)
            rr=rows(p)
            if len(rr)!=int(s.rows): raise ValueError(f'{p} row count {len(rr)} != {s.rows}')
            all_rows.extend(rr)
        ids=[str(r.get('id')) for r in all_rows]
        if ids!=expected_ids: raise ValueError(f'{model} prediction IDs/order do not match prompts')
        valid=0
        for rec, exp in zip(all_rows, expected):
            if rec.get('country')!=exp['country'] or int(rec.get('year'))!=y: raise ValueError(f'{model} metadata mismatch {rec.get("id")}')
            if rec.get('prompt')!=exp['prompt']: raise ValueError(f'{model} prompt text mismatch {rec.get("id")}')
            score_map(rec); valid+=1
        out=comb/f'{model}_b2_rolling_{y}_combined.jsonl'
        if out.exists(): raise FileExistsError(out)
        with out.open('w',encoding='utf-8') as f:
            for r in all_rows: f.write(json.dumps(r,ensure_ascii=False)+'\n')
        os.chmod(out,0o440)
        summary[model]={'rows':len(all_rows),'valid_rows':valid,'sha256':sha256(out),'path':str(out.relative_to(root))}
    frozen={'status':'PASS','year':y,'models':summary,'prompt_sha256':preflight['prompt_sha256'],'gold_accessed':False,'direct_scoring_variables':14,'WORKER':'prediction_only_no_direct_CIRIGHTS_gold'}
    out=comb/'PREDICTIONS_FROZEN_PASS.json'; out.write_text(json.dumps(frozen,indent=2)+'\n'); os.chmod(out,0o440)
    print(json.dumps(frozen,indent=2))
if __name__=='__main__': main()
