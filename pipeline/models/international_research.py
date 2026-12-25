"""Retrospective international research models with Nations League-only holdouts."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.frozen import FrozenEstimator
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import LabelEncoder, StandardScaler

from etl.nations_league import team
from models.data import canonical_matches
from models.features import FEATURE_NAMES, FeatureState
from models.nations_league_data import load_capture
from models.training_resources import training_threads
from models.validation import probability_metrics

# Administrative awards are not played regulation-time results.
# UEFA: /news-media/news/0263-10f07669c421-a1b7e2cc6859-1000--ab-switzerland-v-ukraine/
# UEFA: /uefanationsleague/news/028a-1a23b4c739a8-07fe752f503f-1000/
AWARDED = {('2020-11-17','Switzerland','Ukraine'), ('2024-11-15','Romania','Kosovo')}
USED_FEATURES = [c for c in FEATURE_NAMES[11:-1] if '_team_home_' not in c and '_team_away_' not in c] + ['neutral_venue']


def verified_archive(path: Path) -> dict:
    manifest = json.loads((path/'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('status') != 'complete' or manifest.get('schema_version') != 1:
        raise ValueError('International archive incomplete')
    expected = {'README.md','LICENSE','results.csv','shootouts.csv'}
    if {s['filename'] for s in manifest['sources']} != expected:
        raise ValueError('International archive inventory mismatch')
    for source in manifest['sources']:
        if source['status'] != 'collected' or hashlib.sha256((path/source['filename']).read_bytes()).hexdigest() != source['sha256']:
            raise ValueError('International source checksum mismatch')
    if 'CC0 1.0 Universal' not in (path/'LICENSE').read_text(encoding='utf-8'):
        raise ValueError('Expected public-domain international archive')
    return manifest


def prepare_archive(raw: pd.DataFrame, shootouts: pd.DataFrame, cutoff: pd.Timestamp) -> pd.DataFrame:
    raw = raw.copy()
    required = {'date','home_team','away_team','home_score','away_score','tournament','neutral'}
    if not required <= set(raw):
        raise ValueError('International result schema mismatch')
    raw['date'] = pd.to_datetime(raw.date, utc=True, errors='raise')
    for side in ['home','away']:
        raw[side+'_team'] = raw[side+'_team'].map(team)
    groups = raw.tournament.eq('UEFA Nations League') & raw.date.dt.year.mod(2).eq(0) & raw.date.dt.month.isin([6,9,10,11])
    friendlies = raw.tournament.eq('Friendly')
    raw = raw[(groups | friendlies) & raw.date.ge(pd.Timestamp('2000-01-01',tz='UTC')) & raw.date.lt(cutoff.normalize())].copy()
    excluded = {(str(r.date)[:10],team(r.home_team),team(r.away_team)) for r in shootouts.itertuples()}
    keys = [(d.strftime('%Y-%m-%d'),h,a) for d,h,a in zip(raw.date,raw.home_team,raw.away_team)]
    raw = raw[[key not in excluded | AWARDED for key in keys]].copy()
    for column in ['home_score','away_score']:
        values = pd.to_numeric(raw[column], errors='raise')
        if values.isna().any() or (values < 0).any() or (values % 1 != 0).any():
            raise ValueError('International scores must be complete nonnegative integers')
        raw[column] = values.astype(int)
    neutral = raw.neutral.astype(str).str.casefold().map({'true':True,'false':False})
    if neutral.isna().any():
        raise ValueError('Unknown neutral-venue flag')
    raw['neutral'] = neutral.astype(bool)
    raw['competition'] = np.where(raw.tournament.eq('UEFA Nations League'),'UNL','INT_FRIENDLY')
    raw['status'] = 'FINISHED'
    raw['data_source'] = 'martj42:international_results:date-only'
    return canonical_matches([raw])


class InternationalState(FeatureState):
    def vector(self, home: str, away: str, neutral: bool = False) -> dict:
        result = super().vector(home, away)
        result['neutral_venue'] = float(neutral)
        if neutral:
            result['elo_diff'] -= 100
            result['home_expected'] = 1/(1+10**(-result['elo_diff']/400))
        return {key:result[key] for key in USED_FEATURES}

    def update(self, match: dict) -> None:
        home, away = match['home_key'], match['away_key']
        h_elo, a_elo = self.elo[home], self.elo[away]
        super().update(match)
        if match.get('neutral', False):
            actual = 1 if match['home_score'] > match['away_score'] else .5 if match['home_score'] == match['away_score'] else 0
            expected = 1/(1+10**((a_elo-h_elo)/400))
            delta = 32*(actual-expected)
            self.elo[home], self.elo[away] = h_elo+delta, a_elo-delta


def build_features(history: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    fixtures = canonical_matches([history])
    if fixtures.neutral.isna().any():
        raise ValueError('International features require a known venue flag')
    state = InternationalState()
    records = []
    for _, day in fixtures.groupby('fixture_day', sort=True):
        rows = day.to_dict('records')
        records.extend(state.vector(r['home_team'],r['away_team'],bool(r['neutral'])) for r in rows)
        for row in rows:
            state.update(row)
    return pd.DataFrame(records, columns=USED_FEATURES), fixtures


def research_splits(fixtures: pd.DataFrame) -> dict:
    dates = fixtures.date
    target = fixtures.competition.eq('UNL')
    return {
        'train': np.flatnonzero(dates.lt('2022-01-01')),
        'tune': np.flatnonzero(target & dates.ge('2022-01-01') & dates.lt('2024-01-01')),
        'development': np.flatnonzero(dates.lt('2024-09-01')),
        'calibration': np.flatnonzero(target & dates.ge('2024-09-01') & dates.lt('2024-11-01')),
        'test': np.flatnonzero(target & dates.ge('2024-11-01')),
    }


def train(archive: Path, capture: Path, output: Path) -> dict:
    archive_manifest = verified_archive(archive)
    history = prepare_archive(pd.read_csv(archive/'results.csv'),pd.read_csv(archive/'shootouts.csv'),pd.Timestamp.now(tz='UTC'))
    # Cross-check every overlapping scraped full-time result. Keep verified archive venue flags.
    live = load_capture(capture)
    scores = {(r.date.strftime('%Y-%m-%d'),r.home_team,r.away_team):(r.home_score,r.away_score) for r in history.itertuples()}
    crosschecked = 0
    new_rows = []
    for row in live['events']:
        if row['status'] != 'FINISHED':
            continue
        key = (row['date'][:10],row['home_team'],row['away_team'])
        if key in scores:
            if scores[key] != (row['home_score'],row['away_score']):
                raise ValueError('Archive and scraped regulation scores conflict')
            crosschecked += 1
        # Unknown venue status is not silently imputed for new scraped results.
        elif row.get('neutral') in [True, False]:
            new_rows.append(row)
    if new_rows:
        history = canonical_matches([history,pd.DataFrame(new_rows)])
    X, fixtures = build_features(history)
    encoder = LabelEncoder().fit(['away_win','draw','home_win'])
    y = encoder.transform(fixtures.result)
    splits = research_splits(fixtures)
    for name, minimum in [('train',1000),('tune',100),('calibration',60),('test',60)]:
        idx = splits[name]
        if len(idx) < minimum or len(np.unique(y[idx])) != 3:
            raise ValueError(f'{name} needs {minimum} games and all outcome classes; found {len(idx)}')
    candidates = {'logistic': make_pipeline(StandardScaler(),LogisticRegression(C=1,max_iter=1500,random_state=42)),
                  'boosting': HistGradientBoostingClassifier(max_iter=150,max_leaf_nodes=7,l2_regularization=5,random_state=42)}
    output.mkdir(parents=True, exist_ok=False)
    tuning = {}
    with training_threads(2):
        for name, model in candidates.items():
            model.fit(X.iloc[splits['train']],y[splits['train']])
            tuning[name] = probability_metrics(y[splits['tune']],model.predict_proba(X.iloc[splits['tune']]),list(encoder.classes_))
            joblib.dump(model,output/('candidate_'+name+'.pkl'))
        selected = min(tuning,key=lambda name:tuning[name]['log_loss'])
        estimator = clone(candidates[selected]).fit(X.iloc[splits['development']],y[splits['development']])
        final = CalibratedClassifierCV(FrozenEstimator(estimator),method='sigmoid',cv=2)
        final.fit(X.iloc[splits['calibration']],y[splits['calibration']])
        p = final.predict_proba(X.iloc[splits['test']])
        joblib.dump(final,output/'model.pkl')
        np.testing.assert_allclose(joblib.load(output/'model.pkl').predict_proba(X.iloc[splits['test']]),p,atol=1e-12)
    development_target = splits['development'][fixtures.iloc[splits['development']].competition.eq('UNL').to_numpy()]
    counts = np.bincount(y[development_target],minlength=3)+1
    prior = np.tile(counts/counts.sum(),(len(splits['test']),1))
    home = X.iloc[splits['test']].home_expected.to_numpy()
    draw = counts[1]/counts.sum()
    elo = np.column_stack([(1-draw)*(1-home),np.full(len(home),draw),(1-draw)*home])
    replay = fixtures.iloc[splits['test']][['date','home_team','away_team','home_score','away_score','result','neutral','data_source']].copy()
    for i,name in enumerate(encoder.classes_):
        replay[name] = p[:,i]
    replay.to_csv(output/'holdout_predictions.csv',index=False)
    fixtures.to_parquet(output/'dataset.parquet',index=False)
    report = {'status':'evaluated_international_research_candidate','active':False,
        'trained_at':datetime.now(timezone.utc).isoformat(),'classes':list(encoder.classes_),
        'features':USED_FEATURES,'market_features_used':False,'squad_features_used':False,
        'selected':selected,'tuning':tuning,'test':probability_metrics(y[splits['test']],p,list(encoder.classes_)),
        'test_nations_prior':probability_metrics(y[splits['test']],prior,list(encoder.classes_)),
        'test_elo':probability_metrics(y[splits['test']],elo,list(encoder.classes_)),
        'splits':{name:{'games':len(idx),'start':fixtures.iloc[idx].date.min().isoformat(),'end':fixtures.iloc[idx].date.max().isoformat()} for name,idx in splits.items()},
        'source_manifest':archive_manifest,'scraped_result_observations_crosschecked':crosschecked,
        'scraped_capture':str(capture),'scraped_dataset_sha256':hashlib.sha256((capture/'dataset.json').read_bytes()).hexdigest(),
        'scraped_results_not_added_without_venue_flag':sum(r['status']=='FINISHED' for r in live['events'])-crosschecked-len(new_rows),
        'dataset_rows':len(fixtures),'nations_league_rows':int(fixtures.competition.eq('UNL').sum()),
        'artifact_replay_verified':True,
        'scope':'National-team friendlies since 2000 and starting-year Nations League group phases; shootouts and known administrative awards excluded',
        'limitations':['Retrospective source revisions are not point-in-time archives',
            'Friendly records lack explicit duration; unusual nonstandard friendlies may remain',
            'Group-phase evaluation does not validate knockout fixtures',
            'No historical squad features or verified pre-match odds; no ROI claim',
            'No serving registry or production prediction snapshot changed'],
        'roi_backtest':{'status':'blocked','reason':'Historical price observation times unavailable'},
        'artifact_hashes':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in output.iterdir() if p.is_file()}}
    (output/'metrics.json').write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive',type=Path,required=True)
    parser.add_argument('--capture',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    args = parser.parse_args()
    result = train(args.archive,args.capture,args.output_dir)
    print(json.dumps({k:result[k] for k in ['selected','dataset_rows','nations_league_rows','splits','test','test_nations_prior','test_elo','artifact_replay_verified','active']},indent=2))
