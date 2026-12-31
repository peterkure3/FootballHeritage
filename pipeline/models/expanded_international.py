"""Eight annual seasons of official regulation-time international research data."""
import argparse
from collections import Counter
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
from models.international_research import AWARDED, USED_FEATURES, build_features, verified_archive
from models.training_resources import training_threads
from models.validation import probability_metrics

START = pd.Timestamp('2018-07-01T00:00:00Z')
END = pd.Timestamp('2026-07-01T00:00:00Z')
FORFEITS = AWARDED | {('2020-11-15','Romania','Norway')}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def key(date,home: str,away: str) -> tuple:
    return pd.Timestamp(date).strftime('%Y-%m-%d'),team(home),team(away)


def annual_season(date) -> str:
    date = pd.Timestamp(date)
    year = date.year-int(date.month<7)
    return f'{year}/{year+1}'


def normalize_official(row: dict, observed: str, secondary: dict) -> tuple[dict | None,str]:
    competition = row.get('competition',{})
    if (competition.get('sex')!='MALE' or competition.get('age')!='ADULT' or
        competition.get('teamCategory')!='NATIONAL' or competition.get('sportsType')!='FOOTBALL'):
        return None,'outside_adult_men_national_scope'
    if row.get('status')!='FINISHED':
        return None,'not_a_completed_match'
    sides = [row.get(side,{}) for side in ['homeTeam','awayTeam']]
    if any(s.get('teamTypeDetail')!='NATIONAL_MEN_TEAM_A' or s.get('isPlaceHolder') or not s.get('internationalName') for s in sides):
        return None,'unsupported_team_identity'
    date = pd.Timestamp(row.get('kickOffTime',{}).get('dateTime'))
    if pd.isna(date) or date.tzinfo is None or date>=pd.Timestamp(observed):
        return None,'missing_or_unplayed_exact_kickoff'
    date = date.tz_convert('UTC')
    home,away = [team(s['internationalName']) for s in sides]
    identity = key(date,home,away)
    if identity in FORFEITS:
        return None,'administrative_forfeit'
    score = row.get('score') or {}
    regular,total = score.get('regular') or {},score.get('total') or {}
    values = [regular.get('home'),regular.get('away')]
    if any(type(v) is not int or v<0 for v in values):
        return None,'unverified_regulation_score'
    if row.get('fullTimeAt') and pd.Timestamp(row['fullTimeAt'])>pd.Timestamp(observed):
        return None,'future_full_time_timestamp'
    archive = secondary.get(identity)
    secondary_agrees = bool(archive and archive['scores']==(total.get('home'),total.get('away')))
    country = row.get('stadium',{}).get('countryCode')
    home_country = sides[0].get('countryCode')
    if secondary_agrees:
        neutral = archive['neutral']
        neutral_source = 'verified_archive_match'
    elif isinstance(country,str) and isinstance(home_country,str) and len(country)==len(home_country)==3:
        neutral = country!=home_country
        neutral_source = 'official_stadium_country_vs_home_association'
    else:
        return None,'unknown_neutral_venue'
    return {'date':date.isoformat(),'home_team':home,'away_team':away,'home_score':values[0],
        'away_score':values[1],'neutral':neutral,'neutral_source':neutral_source,
        'competition':competition['code'],'status':'FINISHED','data_source':'uefa:official-regulation-history',
        'provider_match_id':'uefa:'+str(row['id']),'source_url':f'https://www.uefa.com/match/{row["id"]}/',
        'official_edition':str(row['seasonYear']),'annual_season':annual_season(date),
        'is_group_phase':row.get('round',{}).get('mode')=='GROUP',
        'extra_time_changed_score':values!=[total.get('home'),total.get('away')],
        'secondary_score_agreement':secondary_agrees,'observed_at':observed},'accepted'


def build_dataset(official: Path, archive: Path, baseline: Path) -> tuple[pd.DataFrame,dict]:
    verified_archive(archive)
    csv = pd.read_csv(archive/'results.csv')
    secondary = {}
    for r in csv.itertuples():
        if pd.isna(r.home_score) or pd.isna(r.away_score):
            continue
        neutral = str(r.neutral).casefold()
        if neutral not in {'true','false'}:
            continue
        secondary[key(r.date,r.home_team,r.away_team)] = {'scores':(int(r.home_score),int(r.away_score)),
                                                       'neutral':neutral=='true'}
    manifest = json.loads((official/'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('status')!='complete' or not all(c['pagination_complete'] and c['matches']>0 for c in manifest['collections']):
        raise ValueError('Official archive pagination is incomplete')
    rows,rejections,seen = [],Counter(),set()
    for source in manifest['sources']:
        if source['status']!='collected' or sha(official/source['filename'])!=source['sha256']:
            raise ValueError('Official source checksum mismatch')
        payload = json.loads((official/source['filename']).read_text(encoding='utf-8'))
        for raw in payload:
            if str(raw['competition']['id'])!=source['competition_id'] or str(raw['seasonYear'])!=str(source['season_year']):
                raise ValueError('Official competition/edition mismatch')
            row,reason = normalize_official(raw,source['observed_at'],secondary)
            if row is None:
                rejections[reason] += 1
                continue
            date = pd.Timestamp(row['date'])
            permitted = START<=date<END if source['purpose']=='history' else date>=END and row['competition']=='UNL' and row['is_group_phase']
            if not permitted:
                rejections['outside_requested_history_or_evaluation_scope'] += 1
                continue
            identity = key(row['date'],row['home_team'],row['away_team'])
            if identity in seen:
                raise ValueError('Duplicate official fixture across archive collections')
            seen.add(identity)
            row['purpose'] = source['purpose']
            rows.append(row)
    old = pd.read_parquet(baseline/'dataset.parquet')
    # Keep older friendlies only to initialize causal form/Elo. Their labels are not fitted.
    friendlies = old[old.competition.eq('INT_FRIENDLY') & old.date.lt(END)].copy()
    friendlies = friendlies[[key(r.date,r.home_team,r.away_team) not in seen for r in friendlies.itertuples()]]
    friendlies['annual_season'] = friendlies.date.map(annual_season)
    friendlies['purpose'] = np.where(friendlies.date.lt(START),'warmup_only','history')
    friendlies['is_group_phase'] = False
    frame = canonical_matches([friendlies,pd.DataFrame(rows)])
    old_keys = {key(r.date,r.home_team,r.away_team) for r in old.itertuples()}
    additions = [r for r in rows if r['purpose']=='history' and key(r['date'],r['home_team'],r['away_team']) not in old_keys]
    history = frame[frame.date.ge(START) & frame.date.lt(END)]
    annual = {f'{y}/{y+1}':int(history.annual_season.eq(f'{y}/{y+1}').sum()) for y in range(2018,2026)}
    if any(n==0 for n in annual.values()):
        raise ValueError('One or more requested annual seasons has no historical coverage')
    report = {'requested_annual_seasons':annual,'completed_nations_editions':manifest['completed_nations_editions'],
        'prior_nations_games':int((history.competition.eq('UNL')).sum()),
        'prior_nations_by_edition':{str(k):int(v) for k,v in history[history.competition.eq('UNL')].groupby('official_edition').size().items()},
        'annual_history_by_competition':{season:{str(k):int(v) for k,v in group.groupby('competition').size().items()}
                                       for season,group in history.groupby('annual_season')},
        'new_unique_historical_matches':len(additions),
        'new_historical_matches_by_competition':dict(Counter(r['competition'] for r in additions)),
        'official_historical_matches':sum(r['purpose']=='history' for r in rows),
        'official_current_evaluation_matches':sum(r['purpose']=='evaluation_only' for r in rows),
        'regulation_scores_differing_from_extra_time_totals':sum(r['extra_time_changed_score'] for r in rows),
        'secondary_total_score_agreements':sum(r['secondary_score_agreement'] for r in rows),
        'rejections':dict(rejections),'warmup_only_games':int(frame.purpose.eq('warmup_only').sum()),
        'old_dataset_forfeits':sorted([list(k) for k in old_keys & FORFEITS]),
        'manifest_sha256':sha(official/'manifest.json'),'archive_manifest_sha256':sha(archive/'manifest.json')}
    return frame,report


def expanded_splits(fixtures: pd.DataFrame) -> dict:
    date = fixtures.date
    return {'train':np.flatnonzero(date.ge(START) & date.lt('2025-01-01')),
        'tune':np.flatnonzero(date.ge('2025-01-01') & date.lt('2025-10-01')),
        'development':np.flatnonzero(date.ge(START) & date.lt('2025-10-01')),
        'calibration':np.flatnonzero(date.ge('2025-10-01') & date.lt(END)),
        'test':np.flatnonzero(date.ge(END) & fixtures.competition.eq('UNL') & fixtures.is_group_phase.eq(True))}


def train(official: Path, archive: Path, baseline: Path, output: Path) -> dict:
    output.mkdir(parents=True,exist_ok=False)
    protocol = {'created_at':datetime.now(timezone.utc).isoformat(),'features':USED_FEATURES,
        'train_before':'2025-01-01','tune_until':'2025-10-01','development_before':'2025-10-01',
        'calibration_until':'2026-07-01','evaluation':'2026/27 Nations League league groups only',
        'candidate_parameters':{'logistic':{'C':1},'balanced_logistic':{'C':1,'class_weight':'balanced'},
            'boosting':{'max_iter':150,'max_leaf_nodes':7,'l2_regularization':5}},
        'selection':'minimum tuning-period log loss','evaluation_role':'retrospective diagnostic; not a new untouched or prospective success test',
        'active':False,'frozen_trial_changed':False}
    (output/'experiment.json').write_text(json.dumps(protocol,indent=2),encoding='utf-8')
    history,coverage = build_dataset(official,archive,baseline)
    X,fixtures = build_features(history)
    encoder = LabelEncoder().fit(['away_win','draw','home_win'])
    y = encoder.transform(fixtures.result)
    splits = expanded_splits(fixtures)
    for name,minimum in [('train',1000),('tune',100),('calibration',100),('test',60)]:
        idx = splits[name]
        if len(idx)<minimum or len(np.unique(y[idx]))!=3:
            raise ValueError(f'{name}: insufficient sample or outcome classes ({len(idx)})')
    for left,right in [('train','tune'),('development','calibration'),('calibration','test')]:
        if fixtures.iloc[splits[left]].date.max()>=fixtures.iloc[splits[right]].date.min():
            raise ValueError('Expanded chronological periods overlap')
    candidates = {'logistic':make_pipeline(StandardScaler(),LogisticRegression(C=1,max_iter=1500,random_state=42)),
        'balanced_logistic':make_pipeline(StandardScaler(),LogisticRegression(C=1,class_weight='balanced',max_iter=1500,random_state=42)),
        'boosting':HistGradientBoostingClassifier(max_iter=150,max_leaf_nodes=7,l2_regularization=5,random_state=42)}
    tuning = {}
    with training_threads(2):
        for name,candidate in candidates.items():
            candidate.fit(X.iloc[splits['train']],y[splits['train']])
            tuning[name] = probability_metrics(y[splits['tune']],candidate.predict_proba(X.iloc[splits['tune']]),list(encoder.classes_))
            joblib.dump(candidate,output/('candidate_'+name+'.pkl'))
        selected = min(tuning,key=lambda name:tuning[name]['log_loss'])
        estimator = clone(candidates[selected]).fit(X.iloc[splits['development']],y[splits['development']])
        model = CalibratedClassifierCV(FrozenEstimator(estimator),method='sigmoid',cv=2)
        model.fit(X.iloc[splits['calibration']],y[splits['calibration']])
        p = model.predict_proba(X.iloc[splits['test']])
        joblib.dump(model,output/'model.pkl')
        np.testing.assert_allclose(joblib.load(output/'model.pkl').predict_proba(X.iloc[splits['test']]),p,rtol=0,atol=1e-12)
    test = fixtures.iloc[splits['test']]
    priors = np.bincount(y[splits['development']],minlength=3)+1
    prior = np.tile(priors/priors.sum(),(len(test),1))
    replay = test[['date','home_team','away_team','home_score','away_score','result','neutral','competition','provider_match_id']].copy()
    for i,name in enumerate(encoder.classes_):
        replay[name] = p[:,i]
    replay.to_csv(output/'diagnostic_predictions.csv',index=False)
    fixtures.to_parquet(output/'dataset.parquet',index=False)
    report = {'status':'expanded_international_research_diagnostic','active':False,'selected':selected,
        'trained_at':datetime.now(timezone.utc).isoformat(),'classes':list(encoder.classes_),'features':USED_FEATURES,
        'coverage':coverage,'tuning':tuning,'test':probability_metrics(y[splits['test']],p,list(encoder.classes_)),
        'test_development_prior':probability_metrics(y[splits['test']],prior,list(encoder.classes_)),
        'splits':{name:{'games':len(idx),'start':fixtures.iloc[idx].date.min().isoformat(),'end':fixtures.iloc[idx].date.max().isoformat()} for name,idx in splits.items()},
        'threshold_70pct_diagnostic':{'selections':int((p.max(axis=1)>=.7).sum()),
            'correct':int(((p.argmax(axis=1)==y[splits['test']]) & (p.max(axis=1)>=.7)).sum()),
            'coverage':float((p.max(axis=1)>=.7).mean())},
        'artifact_replay_verified':True,'market_features_used':False,'historical_squad_features_used':False,
        'roi_verified':False,'experiment':protocol,'limitations':[
            'Only four past Nations League editions exist; eight annual seasons include supplementary international competitions',
            'Current-season outcomes are retrospective diagnostics, not independent prospective validation',
            'Older friendlies initialize features but are outside the fitted eight-season label window',
            'Friendly duration metadata remains incomplete; historical source revisions are not point-in-time archives',
            'No production model or existing frozen trial was replaced'],
        'artifact_hashes':{p.name:sha(p) for p in output.iterdir() if p.is_file()}}
    (output/'metrics.json').write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ['official','archive','baseline','output-dir']:
        parser.add_argument('--'+name,type=Path,required=True)
    args = parser.parse_args()
    result = train(args.official,args.archive,args.baseline,args.output_dir)
    print(json.dumps({k:result[k] for k in ['selected','coverage','splits','test','threshold_70pct_diagnostic','active']},indent=2))
