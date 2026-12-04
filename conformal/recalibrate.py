"""Recompute ordinal conformal thresholds from the staged Zenodo data."""
import argparse, math
from pathlib import Path
from functools import lru_cache
import numpy as np
import pandas as pd

def quantile(x, coverage):
    x = np.sort(np.asarray(x, dtype=int))
    if not len(x): raise ValueError('Empty calibration group')
    return int(x[min(len(x), math.ceil((len(x)+1)*coverage))-1])

def labels(v, p, q):
    return '|'.join(str(i) for i in range(4 if v in {'WECON','WOPOL','WOSOC'} else 3) if abs(i-p)<=q)

def run(root, out):
    out.mkdir(parents=True, exist_ok=True)
    cal = root/'04_Calibration'
    x = pd.read_csv(cal/'experimental_conformal_sets.csv', low_memory=False)
    t = pd.read_csv(cal/'experimental_thresholds.csv')
    hist = x[(x.method=='CP1') & (x.nominal_coverage==.9)].copy()
    hist['err'] = abs(hist.gold-hist.point_prediction)
    histories = dict(tuple(hist.groupby(['model','variable'])))
    @lru_cache(None)
    def exp(model, phase, year, v, point, method, cov):
        h = histories[(model,v)]
        if phase=='validation': h=h[(h.phase=='validation')&(h.year!=year)]
        elif phase=='test': h=h[h.phase=='validation']
        else: h=h[h.year.between(year-10,year-1)]
        fine=h[h.point_prediction==point]
        used=fine if method=='CP1' and len(fine)>=50 else h
        return quantile(used.err,cov),len(used)
    rows=[]
    for r in t.itertuples(index=False):
        year=int(r.target_year) if pd.notna(r.target_year) else 0
        point=int(r.point_prediction) if pd.notna(r.point_prediction) else -1
        rows.append(exp(r.model,r.phase,year,r.variable,point,r.method,r.nominal_coverage))
    t[['recomputed_q','recomputed_n']]=rows
    t['match']=(t.q==t.recomputed_q)&(t.calibration_n==t.recomputed_n)
    t.to_csv(out/'experimental_threshold_checks.csv',index=False)
    # Recompute target prediction sets from the independently calculated thresholds.
    groups=x.groupby(['model','phase','year','variable','point_prediction','method','nominal_coverage'],sort=False)
    checks=[]
    for key,g in groups:
        model,phase,year,v,p,method,cov=key
        q,n=exp(model,phase,0 if phase=='test' else year,v,p,method,cov)
        s=labels(v,p,q)
        checks.append((phase,model,method,len(g),int(((g.q==q)&(g.prediction_set==s)&(g.calibration_n==n)).sum())))
    a=pd.DataFrame(checks,columns=['phase','model','method','n','matched']).groupby(['phase','model','method'],as_index=False).sum()
    a.to_csv(out/'experimental_set_checks.csv',index=False)
    # Orient each historical endpoint pair in both directions.
    p=pd.read_csv(cal/'temporal_calibration_residuals.csv',dtype={'distance_bucket':str})
    z=pd.concat([p.assign(direction='PRIOR',anchor_score=p.earlier_score),p.assign(direction='FUTURE',anchor_score=p.later_score)],ignore_index=True)
    cols=[['variable','direction','gap_years','anchor_score'],['variable','direction','gap_years'],['variable','direction','distance_bucket','anchor_score'],['variable','direction','distance_bucket'],['variable','direction']]
    names=['VARIABLE_DIRECTION_EXACT_GAP_ANCHOR_SCORE','VARIABLE_DIRECTION_EXACT_GAP','VARIABLE_DIRECTION_BUCKET_ANCHOR_SCORE','VARIABLE_DIRECTION_BUCKET','VARIABLE_DIRECTION_FALLBACK']
    maps=[z.groupby(c+['abs_error']).size().unstack(fill_value=0) for c in cols]
    def temporal(v,d,g,s,b):
        keys=[(v,d,g,s),(v,d,g),(v,d,b,s),(v,d)]
        keys.insert(3,(v,d,b))
        for i,(m,k) in enumerate(zip(maps,keys)):
            if k not in m.index: continue
            counts=m.loc[k]; n=int(counts.sum())
            if n>=50 or (i==4 and n):
                q=int(counts.index[np.searchsorted(counts.cumsum().values,min(n,math.ceil((n+1)*.9)))])
                return names[i],n,q
        raise ValueError(keys)
    tt=pd.read_csv(cal/'temporal_calibration_thresholds.csv',dtype={'anchor_distance_bucket':str})
    tt[['recomputed_source','recomputed_n','recomputed_q']]=[temporal(r.variable,r.direction,r.gap_years,r.anchor_score,r.anchor_distance_bucket) for r in tt.itertuples()]
    tt['match']=(tt.calibration_source==tt.recomputed_source)&(tt.calibration_n==tt.recomputed_n)&(tt.q90==tt.recomputed_q)
    tt.to_csv(out/'temporal_threshold_checks.csv',index=False)
    # Documentary reconstruction: nearest ten available calibration years; earlier ties first.
    b=pd.read_csv(cal/'B4_calibration_residuals.csv'); assert (abs(b.b4_point-b.gold)==b.residual).all()
    ds=pd.read_csv(root/'01_Dataset'/'CIRIGHTS_1977_2024.csv'); cp=pd.read_csv(root/'01_Dataset'/'CIRIGHTS_CP90.csv')
    j=cp.merge(ds,on=['ciri_code','year','variable'],validate='one_to_one'); assert len(j)==len(cp)
    @lru_cache(None)
    def doc(y,v,p):
        h=b[b.variable==v]; years=sorted((int(k) for k in h.year.unique() if k!=y),key=lambda k:(abs(k-y),k))[:10]
        h=h[h.year.isin(years)]; f=h[h.b4_point==p]; u=f if len(f)>=50 else h
        return quantile(u.residual,.9),len(u),len(f),len(h)
    d=j[j.cp90_origin=='B4_CP90'].copy()
    d[['recomputed_q','recomputed_n','recomputed_fine','recomputed_variable']]=[doc(r.year,r.variable,r.final_score) for r in d.itertuples()]
    d['match']=(d.q90==d.recomputed_q)&(d.n_calibration==d.recomputed_n)&(d.fine_support==d.recomputed_fine)&(d.variable_support==d.recomputed_variable)
    d[['ciri_code','year','variable','q90','recomputed_q','n_calibration','recomputed_n','match']].to_csv(out/'documentary_threshold_checks.csv',index=False)
    j['set_match']=[labels(r.variable,r.final_score,r.q90)==r.cp90_set for r in j.itertuples()]
    summary=pd.DataFrame([('experimental_thresholds',len(t),int(t.match.sum())),('experimental_sets',int(a.n.sum()),int(a.matched.sum())),('temporal_thresholds',len(tt),int(tt.match.sum())),('documentary_thresholds',len(d),int(d.match.sum())),('reconstruction_set_geometry',len(j),int(j.set_match.sum()))],columns=['check','n','matched'])
    summary.to_csv(out/'summary.csv',index=False); print(summary.to_string(index=False))
    return bool((summary.n==summary.matched).all())

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--data',required=True,type=Path);p.add_argument('--out',required=True,type=Path);a=p.parse_args(); raise SystemExit(0 if run(a.data,a.out) else 1)
