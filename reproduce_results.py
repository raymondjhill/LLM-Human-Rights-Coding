'Recalculate manuscript statistics from the accompanying Zenodo release.\nRun: python reproduce_results.py --data PATH_TO_EXTRACTED_ZENODO --out results\n'

import argparse

from pathlib import Path

import numpy as np

import pandas as pd

from sklearn.metrics import f1_score, cohen_kappa_score

from scipy.stats import binomtest, t

import matplotlib

matplotlib.use('Agg')

import matplotlib.pyplot as plt

p = argparse.ArgumentParser()

p.add_argument('--data', type=Path, required=True)

p.add_argument('--out', type=Path, default=Path('results'))

a = p.parse_args()

a.out.mkdir(parents=True, exist_ok=True)

def read(folder, name):
    return pd.read_csv(a.data / folder / (name + '.csv'), low_memory=False)

def save(name, rows):
    pd.DataFrame(rows).to_csv(a.out / (name + '.csv'), index=False)

def metric(d, m):
    valid = d[d[m].notna()]
    f = []
    k = []
    for _, g in valid.groupby('variable'):
        f.append(f1_score(g.gold, g[m], average='macro', zero_division=0))
        k.append(cohen_kappa_score(g.gold, g[m], weights='quadratic'))
    return dict(model=m, N=len(d), correct=int(d[m].eq(d.gold).sum()), accuracy=100 * d[m].eq(d.gold).mean(), MAE=(valid[m] - valid.gold).abs().mean(), macro_F1=np.mean(f), weighted_kappa=np.nanmean(k), prediction_coverage=100 * len(valid) / len(d))

e = '03_Evaluation_Results'

v = read(e, 'validation_predictions')

te = read(e, 'test_predictions')

r = read(e, 'rolling_predictions')

rr = read(e, 'rolling_review_predictions')

save('table2_validation', [metric(v, m) for m in ['B1', 'B2', 'B3', 'B4', 'Full']])

save('table3_test', [metric(te, m) for m in ['B2', 'B4']])

save('B2_model_selection', [metric(v, m) for m in ['B2', 'qwen_b2', 'mixtral_b2', 'majority_llama_tiebreak']])

annual = []

for m in ['B2', 'B4']:
    rows = [dict(year=y, **metric(g[g[m].notna()], m)) for y, g in r.groupby('year')]
    annual.extend(rows)
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.bar([x['year'] for x in rows], [x['accuracy'] for x in rows])
    ax.axhline(metric(v, m)['accuracy'], ls='--', label='Validation')
    ax.axhline(metric(te, m)['accuracy'], ls='-.', label='Test')
    ax.set(xlabel='Year', ylabel='Accuracy (%)', ylim=(0, 100), xticks=list(range(2012, 2023)))
    ax.legend()
    fig.tight_layout()
    fig.savefig(a.out / f'rolling_{m}.png', dpi=300)
    plt.close(fig)

save('rolling_accuracy', annual)

c_all = read('04_Calibration', 'experimental_conformal_sets')

c = c_all[c_all.nominal_coverage.eq(0.9) & (~c_all.phase.eq('rolling') | c_all.year.between(2014, 2022))].copy()

def cp(g):
    single = g.set_size.eq(1)
    return dict(N=len(g), countries=g.country.nunique(), coverage=100 * g.covered.mean(), mean_size=g.set_size.mean(), singleton=100 * single.mean(), singleton_accuracy=100 * g.loc[single, 'covered'].mean(), singleton_error=100 * (1 - g.loc[single, 'covered'].mean()), full_range=100 * g.full_set.mean())

save('table4_CP1', [dict(phase=phase, model=m, **cp(g)) for (phase, m), g in c[c.method.eq('CP1')].groupby(['phase', 'model'])])

roll = c[c.phase.eq('rolling')]

cp1 = roll[roll.method.eq('CP1')].copy()

save('S4_CP0_CP1', [dict(model=m, method=method, **cp(g)) for (m, method), g in roll.groupby(['model', 'method'])])

save('S4_set_sizes', [dict(model=m, legal_labels=k, N=len(g), **{f'size_{j}': 100 * g.set_size.eq(j).mean() for j in range(1, 5)}) for (m, k), g in cp1.groupby(['model', 'legal_label_count'])])

save('S4_calibration_groups', [dict(model=m, N=len(g), fine_group=int(g.source.eq('variable_prediction').sum()), fallback=int(g.source.eq('variable_fallback').sum())) for m, g in cp1.groupby('model')])

s = cp1[cp1.previous_gold.notna()].copy()

s['state'] = np.select([s.gold.eq(s.previous_gold), s.gold.gt(s.previous_gold)], ['Stable', 'Upward change'], default='Downward change')

save('S1_transitions', [dict(model=m, state=state, accuracy=100 * g.point_prediction.eq(g.gold).mean(), **cp(g)) for (m, state), g in s.groupby(['model', 'state'])])

rows = []

for m, g in cp1.groupby('model'):
    for start, end in [(2014, 2016), (2017, 2019), (2020, 2022), (2014, 2022)]:
        rows.append(dict(model=m, period=f'{start}-{end}', **cp(g[g.year.between(start, end)])))

save('S3_temporal', rows)

# The region lookup uses provider names. Explicit aliases resolve differences in the evaluation labels.

reg = pd.read_csv(Path(__file__).with_name('region_lookup.csv'))

aliases = {'Bosnia Herzegovenia': 'Bosnia and Herzegovina', 'Burma': 'Myanmar', 'Cape Verde': 'Cabo Verde', 'Congo, Democratic Republic of': 'Democratic Republic of the Congo', 'Congo, Republic of': 'Republic of the Congo', 'East Timor': 'Timor-Leste', 'Gambia, The': 'Gambia', "Korea, Democratic People's Republic of": 'North Korea', 'Korea, Republic of': 'South Korea', 'Kyrgyz Republic': 'Kyrgyzstan', 'Macedonia': 'North Macedonia', 'Slovak Republic': 'Slovakia', 'Swaziland': 'Eswatini', 'Yemen Arab Republic': 'Yemen', 'Serbia and Montenegro': 'Serbia'}

cp1['region_name'] = cp1.country.replace(aliases)

cr = cp1.merge(reg[['Country', 'RegionID']], left_on='region_name', right_on='Country', how='left', validate='many_to_one')

missing = cr.loc[cr.RegionID.isna(), 'country'].unique()

if len(missing):
    raise ValueError(f'Region lookup unresolved: {missing}')

save('S3_regions', [dict(model=m, region=k, **cp(g)) for (m, k), g in cr.groupby(['model', 'RegionID'], dropna=False)])

rows = []

for label, g in rr[rr.b2_set_size.eq(1)].groupby(rr.b2_prediction.eq(rr.b4_prediction)):
    rows.append(dict(agreement=label, N=len(g), share=100 * len(g) / len(rr), error=100 * g.b2_prediction.ne(g.gold).mean()))

save('table5_review', rows)

save('table6_examples', rr[rr.set_index(['country', 'year', 'variable']).index.isin([('Algeria', 2015, 'DISAP'), ('Afghanistan', 2015, 'TORT'), ('Argentina', 2017, 'WECON')])])

save('persistence', [dict(N=len(rr), B2_accuracy=100 * rr.b2_prediction.eq(rr.gold).mean(), anchor_accuracy=100 * rr.previous_gold.eq(rr.gold).mean(), agreement=100 * rr.previous_gold.eq(rr.b2_prediction).mean())])

# Paired inference, country resampling and finite-cluster two-way variance.

def paired(name, d, left, right, reps=10000, gold='gold'):
    x = d.assign(diff=d[left].eq(d[gold]).astype(int) - d[right].eq(d[gold]).astype(int))
    g = x.groupby('country')['diff'].agg(['sum', 'size'])
    rng = np.random.default_rng(20261123)
    ix = rng.integers(0, len(g), (reps, len(g)))
    boot = 100 * g['sum'].to_numpy()[ix].sum(1) / g['size'].to_numpy()[ix].sum(1)
    mu = x['diff'].mean()
    x['res'] = x['diff'] - mu

    def var(k):
        z = x.groupby(k).res.sum()
        return len(z) / (len(z) - 1) * (z * z).sum() / len(x) ** 2
    se = np.sqrt(max(0, var('country') + var('year') - var(['country', 'year'])))
    crit = t.ppf(0.975, min(len(g), x.year.nunique()) - 1)
    pos = x['diff'].eq(1).sum()
    neg = x['diff'].eq(-1).sum()
    return dict(comparison=name, N=len(x), difference_pp=100 * mu, bootstrap_low=np.quantile(boot, 0.025), bootstrap_high=np.quantile(boot, 0.975), two_way_low=100 * (mu - crit * se), two_way_high=100 * (mu + crit * se), McNemar_p=binomtest(int(pos), int(pos + neg), 0.5).pvalue if pos + neg else 1)

rows = [paired(f'{l}-{r0} validation', v, l, r0) for l, r0 in [('B2', 'B1'), ('B3', 'B2'), ('B4', 'B2'), ('Full', 'B2')]]

rows.append(paired('B4-B2 test', te, 'B4', 'B2'))

rows.append(paired('B4-B2 rolling 2014-2022', rr, 'b4_prediction', 'b2_prediction'))

allroll = c_all[c_all.phase.eq('rolling') & c_all.method.eq('CP1') & c_all.nominal_coverage.eq(0.9)]

keys = ['country', 'year', 'variable', 'gold']

common = allroll[allroll.model.eq('B2')][keys + ['point_prediction']].rename(columns={'point_prediction': 'b2'}).merge(allroll[allroll.model.eq('B4')][keys + ['point_prediction']].rename(columns={'point_prediction': 'b4'}), on=keys, validate='one_to_one')

rows.append(paired('B4-B2 rolling 2012-2022', common, 'b4', 'b2'))

for left, right in [('mixtral_b2', 'mixtral_b1'), ('mixtral_b3', 'mixtral_b2'), ('qwen_b3', 'qwen_b2')]:
    rows.append(paired(f'{left}-{right} validation', v, left, right))

save('S5_paired_comparisons', rows)

for name, cols in [('masking_pilot', ('hybrid_correct', 'temporal_correct', 'hybrid_error', 'temporal_error')), ('masking_expanded', ('b4_correct', 'temporal_correct', 'b4_error', 'temporal_error'))]:
    d = read(e, name)
    rows = []
    for label, g in list(d.groupby('scenario')) + [('overall', d)]:
        row = dict(scenario=label, N=len(g), model_accuracy=100 * g[cols[0]].mean(), anchor_accuracy=100 * g[cols[1]].mean(), delta_pp=100 * (g[cols[0]].mean() - g[cols[1]].mean()), model_MAE=g[cols[2]].mean(), anchor_MAE=g[cols[3]].mean())
        if 'covered' in g:
            row.update(coverage=100 * g.covered.mean(), mean_size=g.cp90_set_size.mean(), full_range=100 * g.cp90_full_set.mean())
        rows.append(row)
    save(name, rows)

d = read('01_Dataset', 'CIRIGHTS_1977_2024')

u = read('01_Dataset', 'CIRIGHTS_CP90')

assert not d.duplicated(['ciri_code', 'year', 'variable']).any()

assert not u.duplicated(['ciri_code', 'year', 'variable']).any()

save('table7_database', [dict(structural=len(d), numerical=d.final_score.notna().sum(), country_years=d[['ciri_code', 'year']].drop_duplicates().shape[0], withheld=d.final_score.isna().sum(), singleton=u.cp90_set_size.eq(1).sum(), full_range=u.cp90_set_size.eq(u.n_legal_labels).sum(), review=u.higher_priority_review.sum(), **d.score_origin.value_counts().to_dict())])

d['period'] = pd.cut(d.year, [1976, 1980, 2022, 2024], labels=['1977-1980', '1981-2022', '2023-2024'])

save('table7_period_counts', d.groupby(['period', 'score_origin'], observed=True).size().rename('N').reset_index())

reg = read('06_Provenance', 'historical_reporting_units')

src = read('06_Provenance', 'documentary_source_references')

reg = reg[reg.included].copy()

keys = ['ciri_code', 'year']

flags = src.assign(present=True).pivot_table(index=keys, columns='source', values='present', aggfunc='any', fill_value=False).reset_index()

reg = reg.merge(flags, on=keys, how='left')

reg[['HRR', 'AIAR']] = reg[['HRR', 'AIAR']].eq(True)

reg['any'] = reg.HRR | reg.AIAR

reg['both'] = reg.HRR & reg.AIAR

reg['period'] = pd.cut(reg.year, [1976, 1980, 2011, 2024], labels=['1977-1980', '1981-2011', '2012-2024'])

save('S2_source_coverage', [dict(period=str(k), N=len(g), **{col: int(g[col].sum()) for col in ['any', 'HRR', 'AIAR', 'both']}) for k, g in list(reg.groupby('period', observed=True)) + [('total', reg)]])

w = '05_WorldBank_Analysis'

overall = read(w, 'overall_predictor_temporal_consistency')

rank = read(w, 'panel_lasso_temporal_importance_rankings')

diag = read(w, 'panel_lasso_model_diagnostics')

save('table8_overall_predictors', overall[overall.OverallImportanceRank.le(5)][['Variant', 'OverallImportanceRank', 'SeriesName']])

save('table9_leading_predictors', rank[rank.ImportanceRank.eq(1)][['Variant', 'Outcome', 'SeriesName', 'MedianStandalonePartialR2']])

g = diag.groupby(['StartYear', 'EndYear', 'Variant'])[['LassoPathTop10PartialR2', 'LassoPathTop10RMSEImprovementPct']].median().reset_index()

g.LassoPathTop10PartialR2 *= 100

save('table10_performance', g)

print('Finished:', a.out)
