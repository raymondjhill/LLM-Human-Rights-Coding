"""Rebuild the extended CIRIGHTS panel from human scores and saved B4 predictions."""

import argparse
from functools import lru_cache
from pathlib import Path
import math

import numpy as np
import pandas as pd

KEY = ['ciri_code', 'year', 'variable']
BRIDGE = {
    'DISAP': 'Disappearances',
    'KILL': 'Extrajudicial Killings',
    'POLPRIS': 'Political Imprisonment',
    'TORT': 'Torture',
    'ASSN': 'Freedom of Assembly and Association',
    'SPEECH': 'Freedom of Speech',
    'FORMOV_H': 'Freedom of Foreign Movement',
    'DOMMOV_H': 'Freedom of Domestic Movement',
    'RELFRE_H': 'Religious Freedom',
    'ELECSD': 'Electoral Self-determination',
    'WECON': "Women's Economic Rights",
    'WOPOL': "Women's Political Rights",
    'INJUD': 'Judicial Independence',
    'WOSOC': "Women's Social Rights",
}
VARIABLES = sorted([*BRIDGE, 'WORKER'])
MAXIMUM = {v: 3 if v in {'WECON', 'WOPOL', 'WOSOC'} else 2 for v in VARIABLES}
DATASET = 'CIRIGHTS_1977_2024.csv'
UNCERTAINTY = 'CIRIGHTS_CP90.csv'
TEMPORAL = 'TEMPORAL_ANCHOR_CP90_FALLBACK_NO_B4_SOURCE'


def legal_scores(frame, column):
    values = frame[column]
    return values.between(0, frame.variable.map(MAXIMUM)) & values.mod(1).eq(0)


def long_scores(frame, mapping, code, year):
    frame = frame.rename(columns={code: 'ciri_code', year: 'year',
                                  **{name: v for v, name in mapping.items()}})
    result = frame.melt(id_vars=KEY[:2], value_vars=list(mapping),
                        var_name='variable', value_name='score')
    result['score'] = pd.to_numeric(result.score, errors='coerce')
    return result[legal_scores(result, 'score')].copy()


def human_scores(ciri, cirights):
    """Prefer valid CIRIGHTS scores for comparable indicators; preserve legacy scales."""
    old = long_scores(pd.read_csv(ciri), {v: v for v in VARIABLES}, 'CIRI', 'YEAR')
    new = long_scores(pd.read_excel(cirights), BRIDGE, 'ciri', 'year')
    old = old[old.year.between(1981, 2011)]
    new = new[new.year.between(1981, 2022) &
              ((new.variable != 'WOSOC') | (new.year >= 2012))]
    # WORKER has no directly comparable post-2011 human series; WOSOC changes source in 2012.
    for source in (old, new):
        if source.duplicated(KEY).any():
            raise ValueError('Duplicate human observation keys')
    return pd.concat([old, new], ignore_index=True).drop_duplicates(KEY, keep='last')


def q90(errors):
    """Finite-sample conformal quantile of ordinal absolute residuals."""
    ordered = np.sort(np.asarray(errors, dtype=int))
    n = len(ordered)
    if not n:
        raise ValueError('Empty calibration group')
    return int(ordered[min(n, math.ceil((n + 1) * .9)) - 1])


def prediction_set(variable, point, radius):
    return '|'.join(str(i) for i in range(MAXIMUM[variable] + 1) if abs(i - point) <= radius)


def assign_anchors(panel, human):
    """Use the latest prior human score, or the earliest future score if none exists."""
    histories = {
        key: (group.year.to_numpy(), group.score.to_numpy())
        for key, group in human.sort_values('year').groupby(['ciri_code', 'variable'])
    }
    rows = []
    for row in panel[panel.human_score.isna()].itertuples(index=False):
        years, scores = histories[(row.ciri_code, row.variable)]
        j = np.searchsorted(years, row.year, side='left') - 1
        if j >= 0:
            anchor, direction, gap = scores[j], 'PRIOR', row.year - years[j]
        else:
            anchor, direction, gap = scores[0], 'FUTURE', years[0] - row.year
        rows.append((row.ciri_code, row.year, row.variable, int(anchor), direction, int(gap)))
    anchors = pd.DataFrame(rows, columns=KEY + ['anchor', 'direction', 'gap'])
    return panel.merge(anchors, on=KEY, how='left', validate='one_to_one')


def load_documentary_points(data, b4_file):
    if b4_file is None:
        # The released B4 rows can be reused as cached inference outputs; no extra data copy is needed.
        b4 = pd.read_csv(data / '01_Dataset' / DATASET)
        b4 = b4[b4.score_origin == 'B4_SOURCE_BACKED'].rename(columns={'final_score': 'b4_point'})
    else:
        b4 = pd.read_csv(b4_file)
    if not legal_scores(b4, 'b4_point').all():
        raise ValueError('Illegal B4 point score')
    return b4[KEY + ['b4_point']]


def build_panel(data, ciri, cirights, b4_file):
    registry = pd.read_csv(data / '06_Provenance' / 'historical_reporting_units.csv')
    units = registry.loc[registry.included, ['ciri_code', 'year', 'country', 'eligibility_status']]
    grid = units.merge(pd.DataFrame({'variable': VARIABLES}), how='cross')
    human = human_scores(ciri, cirights)
    human = human.merge(units[KEY[:2]], on=KEY[:2], validate='many_to_one')
    panel = grid.merge(human.rename(columns={'score': 'human_score'}),
                       on=KEY, how='left', validate='one_to_one')
    panel = panel.merge(load_documentary_points(data, b4_file),
                        on=KEY, how='left', validate='one_to_one')
    panel = assign_anchors(panel, human)
    missing = panel.human_score.isna()
    # The historical eligibility registry marks two reporting units with 13 withheld documentary scores each.
    hold = missing & panel.eligibility_status.eq('retained_partial') & ~panel.variable.isin(['WORKER', 'WOSOC'])
    documentary = missing & ~hold & panel.b4_point.notna()
    temporal = missing & ~hold & ~documentary
    panel['final_score'] = panel.human_score
    panel.loc[documentary, 'final_score'] = panel.loc[documentary, 'b4_point']
    panel.loc[temporal, 'final_score'] = panel.loc[temporal, 'anchor']
    panel['score_origin'] = np.select(
        [hold, documentary, temporal],
        ['WITHHELD_PROVENANCE', 'B4_SOURCE_BACKED', 'TEMPORAL_FALLBACK_NO_B4_SOURCE'],
        default='HUMAN_OBSERVED',
    )
    panel['score_status'] = np.where(hold, 'WITHHELD', 'NUMERICAL')
    return panel


def build_uncertainty(data, panel):
    calibration = data / '04_Calibration'
    thresholds = pd.read_csv(calibration / 'temporal_calibration_thresholds.csv')
    threshold_keys = ['variable', 'direction', 'gap_years', 'anchor_score']
    if thresholds.duplicated(threshold_keys).any():
        raise ValueError('Duplicate temporal threshold keys')
    lookup = thresholds.set_index(threshold_keys).q90.to_dict()
    residuals = pd.read_csv(calibration / 'B4_calibration_residuals.csv')
    if not (residuals.b4_point.sub(residuals.gold).abs() == residuals.residual).all():
        raise ValueError('Invalid documentary calibration residual')

    @lru_cache(None)
    def documentary(year, variable, point):
        history = residuals[residuals.variable.eq(variable)]
        # Select ten nearest available calibration years, excluding the target; break ties toward earlier years.
        years = sorted((int(y) for y in history.year.unique() if y != year),
                       key=lambda y: (abs(y - year), y))[:10]
        history = history[history.year.isin(years)]
        fine = history[history.b4_point.eq(point)]
        used = fine if len(fine) >= 50 else history
        source = 'VARIABLE_POINT' if len(fine) >= 50 else 'VARIABLE_FALLBACK'
        return (q90(used.residual), len(used), len(fine), len(history),
                len(years), '|'.join(map(str, sorted(years))), len(years) < 10, source)

    rows = []
    reconstructed = panel.score_origin.isin(['B4_SOURCE_BACKED', 'TEMPORAL_FALLBACK_NO_B4_SOURCE'])
    for row in panel[reconstructed].itertuples(index=False):
        tq = lookup[(row.variable, row.direction, int(row.gap), int(row.anchor))]
        priority = False
        if row.score_origin == 'B4_SOURCE_BACKED':
            q, n, fine, support, ny, years, reduced, source = documentary(
                row.year, row.variable, row.final_score)
            origin = 'B4_CP90'
            # A singleton temporal set disagreeing with B4 triggers the higher-priority review flag.
            anchor_set = prediction_set(row.variable, row.anchor, tq)
            priority = '|' not in anchor_set and row.anchor != row.final_score
        else:
            q = tq
            n = fine = support = ny = years = reduced = None
            origin = source = TEMPORAL
        labels = prediction_set(row.variable, row.final_score, q)
        rows.append((row.ciri_code, row.year, row.variable, labels, len(labels.split('|')),
                     q, MAXIMUM[row.variable] + 1, origin, source, n, fine, support,
                     ny, years, reduced, priority))
    return pd.DataFrame(rows, columns=KEY + [
        'cp90_set', 'cp90_set_size', 'q90', 'n_legal_labels', 'cp90_origin',
        'calibration_source', 'n_calibration', 'fine_support', 'variable_support',
        'n_calibration_years', 'calibration_years', 'reduced_year_window', 'higher_priority_review',
    ])


def verify_release(data, out):
    """Compare reconstructed values with the release; normalize equivalent metadata conventions."""
    aliases = {'POINT_CONDITIONAL': 'VARIABLE_POINT',
               'VARIABLE_LOCAL_FALLBACK': 'VARIABLE_FALLBACK'}
    for filename in (DATASET, UNCERTAINTY):
        reference = pd.read_csv(data / '01_Dataset' / filename).sort_values(KEY).reset_index(drop=True)
        rebuilt = pd.read_csv(out / filename).sort_values(KEY).reset_index(drop=True)
        if filename == UNCERTAINTY:
            for frame in (reference, rebuilt):
                frame['calibration_source'] = frame.calibration_source.replace(aliases)
                frame['calibration_years'] = frame.calibration_years.map(
                    lambda value: '|'.join(sorted(value.split('|'))) if isinstance(value, str) else value)
        pd.testing.assert_frame_equal(reference, rebuilt, check_dtype=False)
        print(f'{filename}: {len(rebuilt):,} rows match')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ['data', 'ciri', 'cirights', 'out']:
        parser.add_argument('--' + arg, required=True, type=Path)
    parser.add_argument('--b4', type=Path, help='Optional CSV with ciri_code, year, variable, b4_point; otherwise use released B4 scores')
    parser.add_argument('--verify', action='store_true', help='Compare the rebuilt files with the released files')
    args = parser.parse_args()
    if args.out.resolve() == (args.data / '01_Dataset').resolve():
        parser.error('Choose an output directory separate from the release dataset')
    panel = build_panel(args.data, args.ciri, args.cirights, args.b4)
    cp = build_uncertainty(args.data, panel)
    numerical = panel.score_status.eq('NUMERICAL')
    if not legal_scores(panel.loc[numerical], 'final_score').all():
        raise ValueError('Illegal reconstructed score')
    args.out.mkdir(parents=True, exist_ok=True)
    panel[KEY + ['country', 'final_score', 'score_origin', 'score_status']].sort_values(KEY).to_csv(
        args.out / DATASET, index=False)
    cp.sort_values(KEY).to_csv(args.out / UNCERTAINTY, index=False)
    print(panel.score_origin.value_counts().to_string())
    print(f'Uncertainty sets: {len(cp):,}; higher-priority flags: {cp.higher_priority_review.sum():,}')
    if args.verify:
        verify_release(args.data, args.out)


if __name__ == '__main__':
    main()
