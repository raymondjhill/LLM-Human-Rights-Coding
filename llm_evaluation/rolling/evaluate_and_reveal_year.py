#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path

import pandas as pd

MODELS=["llama33_70b","qwen25_72b","mixtral8x22b"]
VARS=["DISAP","KILL","POLPRIS","TORT","ASSN","SPEECH","FORMOV_H","DOMMOV_H","RELFRE_H","ELECSD","WECON","WOPOL","WOSOC","INJUD"]
STABLE_VARS=[v for v in VARS if v != "WOSOC"]
ALL_VARS=["DISAP","KILL","POLPRIS","TORT","ASSN","WORKER","SPEECH","FORMOV_H","DOMMOV_H","RELFRE_H","ELECSD","WECON","WOPOL","WOSOC","INJUD"]


def sha256(path: Path)->str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for c in iter(lambda:f.read(1024*1024),b''): h.update(c)
    return h.hexdigest()

def read_jsonl(path):
    with Path(path).open(encoding='utf-8') as f:return [json.loads(x) for x in f if x.strip()]

def pred_scores(rec):
    p=rec['parsed_json']; exists=p.get('country_year_exists',True); preds=p['predictions']
    return {v:(None if exists is False else int(preds[v]['score'])) for v in ALL_VARS}

def exact_mcnemar(b, c):
    # Two-sided exact binomial test for discordant pairs, computed without
    # huge integer-to-float conversion. For p=0.5 the lower tail is summed
    # by a stable downward recurrence from its largest included term.
    n = int(b) + int(c)
    if n == 0:
        return 1.0
    k = min(int(b), int(c))
    if 2 * k >= n:
        return 1.0
    log_pk = (
        math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
        - n * math.log(2.0)
    )
    term = math.exp(log_pk)
    cdf = term
    i = k
    while i > 0:
        term *= i / (n - i + 1)
        cdf += term
        i -= 1
        if term == 0.0:
            break
    return min(1.0, 2.0 * cdf)


def holm_adjust(pvalues):
    m = len(pvalues)
    order = sorted(range(m), key=lambda i: pvalues[i])
    adjusted = [1.0] * m
    running = 0.0
    for rank, idx in enumerate(order):
        value = min(1.0, (m - rank) * float(pvalues[idx]))
        running = max(running, value)
        adjusted[idx] = running
    return adjusted

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--root',required=True); ap.add_argument('--year',type=int,required=True); args=ap.parse_args()
    root=Path(args.root).resolve(); y=args.year; yr=root/'outputs'/f'year_{y}'; comb=yr/'combined'; evald=yr/'evaluation'
    frozen_path=comb/'PREDICTIONS_FROZEN_PASS.json'
    if not frozen_path.exists(): raise FileNotFoundError('Predictions must be frozen before gold access')
    frozen=json.loads(frozen_path.read_text())
    if frozen.get('status')!='PASS' or frozen.get('gold_accessed') is not False: raise ValueError('Invalid freeze marker')
    gold_path=root/'data'/'gold_escrow'/f'gold_{y}.csv'
    gold=pd.read_csv(gold_path)
    if len(gold)!=195: raise ValueError('Gold row count mismatch')
    key=list(zip(gold['CTRY'].astype(str),gold['YEAR'].astype(int)))
    model_cells={}; overall=[]; byvar=[]
    for model in MODELS:
        pth=comb/f'{model}_b2_rolling_{y}_combined.jsonl'
        expected_hash=frozen['models'][model]['sha256']
        if sha256(pth)!=expected_hash: raise ValueError(f'{model} combined hash changed')
        recs=read_jsonl(pth); pred={(r['country'],int(r['year'])):pred_scores(r) for r in recs}
        if set(pred)!=set(key): raise ValueError(f'{model} keys differ from gold')
        cells=[]
        for row in gold.itertuples(index=False):
            k=(str(row.CTRY),int(row.YEAR)); ps=pred[k]
            for v in VARS:
                gv=getattr(row,v)
                if pd.isna(gv): continue
                pv=ps[v]; correct=(pv is not None and int(pv)==int(gv))
                cells.append({'model':model,'CTRY':k[0],'YEAR':k[1],'variable':v,'gold':int(gv),'prediction':pv,'correct':correct,'error':None if pv is None else int(pv)-int(gv)})
        cdf=pd.DataFrame(cells); model_cells[model]=cdf
        overall.append({'model':model,'year':y,'correct':int(cdf.correct.sum()),'n':len(cdf),'accuracy':float(cdf.correct.mean()),'mae':float(cdf.error.abs().mean())})
        for v,g in cdf.groupby('variable',sort=False):
            byvar.append({'model':model,'year':y,'variable':v,'correct':int(g.correct.sum()),'n':len(g),'accuracy':float(g.correct.mean()),'mae':float(g.error.abs().mean()),'mean_error':float(g.error.mean())})
    cell=pd.concat(model_cells.values(),ignore_index=True)
    cell.to_csv(evald/'cell_level_14vars.csv',index=False)
    pd.DataFrame(overall).to_csv(evald/'overall_14vars.csv',index=False)
    stable = cell[cell['variable'].isin(STABLE_VARS)].copy()
    stable_overall = stable.groupby('model').agg(correct=('correct','sum'), n=('correct','size'), mae=('error',lambda x:x.abs().mean())).reset_index()
    stable_overall['year'] = y
    stable_overall['accuracy'] = stable_overall['correct'] / stable_overall['n']
    stable_overall[['model','year','correct','n','accuracy','mae']].to_csv(evald/'overall_13_stable_vars.csv',index=False)
    pd.DataFrame(byvar).to_csv(evald/'by_variable_14vars.csv',index=False)
    pairs=[]
    pair_vars=[]
    for i,a in enumerate(MODELS):
        for b in MODELS[i+1:]:
            aa=model_cells[a].set_index(['CTRY','YEAR','variable']).correct
            bb=model_cells[b].set_index(['CTRY','YEAR','variable']).correct
            joined=pd.concat([aa.rename('a'),bb.rename('b')],axis=1)
            a_only=int((joined.a & ~joined.b).sum()); b_only=int((~joined.a & joined.b).sum())
            pairs.append({'year':y,'model_a':a,'model_b':b,'a_only_correct':a_only,'b_only_correct':b_only,'discordant':a_only+b_only,'exact_mcnemar_p':exact_mcnemar(a_only,b_only)})
            local=[]
            for var, g in joined.reset_index().groupby('variable', sort=False):
                ao=int((g.a & ~g.b).sum()); bo=int((~g.a & g.b).sum())
                local.append({'year':y,'model_a':a,'model_b':b,'variable':var,'a_only_correct':ao,'b_only_correct':bo,'discordant':ao+bo,'exact_mcnemar_p':exact_mcnemar(ao,bo)})
            adj=holm_adjust([r['exact_mcnemar_p'] for r in local])
            for r,padj in zip(local,adj):
                r['holm_p_14_variables']=padj
            pair_vars.extend(local)
    pd.DataFrame(pairs).to_csv(evald/'pairwise_mcnemar_overall.csv',index=False)
    pd.DataFrame(pair_vars).to_csv(evald/'pairwise_mcnemar_by_variable.csv',index=False)

    # Reveal only this year's direct gold for use in the next prompt context. WORKER remains missing.
    context_cols=['CTRY','YEAR','CIRI','COW','POLITY','UNCTRY','UNREG','UNSUBREG']+ALL_VARS
    revealed=gold[context_cols].copy(); revealed['split']=f'rolling_revealed_{y}'
    out_dir=root/'data'/'revealed_context_additions'; out_dir.mkdir(parents=True,exist_ok=True)
    add_path=out_dir/f'revealed_{y}_context.csv'
    if add_path.exists(): raise FileExistsError(add_path)
    revealed.to_csv(add_path,index=False)
    report={'status':'PASS','year':y,'gold_accessed':True,'gold_sha256':sha256(gold_path),'revealed_context_sha256':sha256(add_path),'scored_variables':VARS,'stable_bridge_sensitivity_variables':STABLE_VARS,'prediction_only_not_scored':['WORKER'],'overall':overall,'overall_13_stable':stable_overall[['model','year','correct','n','accuracy','mae']].to_dict('records'),'next_year_context_eligible':y<2022}
    pass_path=out_dir/f'REVEAL_{y}_PASS.json'; pass_path.write_text(json.dumps(report,indent=2)+'\n')
    for p in evald.iterdir():
        if p.is_file(): os.chmod(p,0o440)
    os.chmod(add_path,0o440); os.chmod(pass_path,0o440)
    print(json.dumps(report,indent=2))
if __name__=='__main__': main()
