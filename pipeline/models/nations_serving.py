"""Explicit user activation and current forecasts for the international UNL model."""
from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

import joblib
import numpy as np
import pandas as pd

from config import MODEL_DIR, PROCESSED_DATA_DIR
from etl.nations_league import team
from models.data import canonical_matches, team_key
from models.expanded_international import sha
from models.international_research import InternationalState, USED_FEATURES
from models.predict_football_leagues import atomic_json
from models.training_resources import training_threads

REGISTRY = MODEL_DIR/'nations_league/serving.json'
SNAPSHOT = PROCESSED_DATA_DIR/'nations_league_predictions.json'
RESULTS = PROCESSED_DATA_DIR/'nations_league_results.json'


def verified_run(run: Path) -> dict:
    if not run.resolve().is_relative_to(MODEL_DIR.resolve()):
        raise ValueError('Only locally trained model-store artifacts can be served')
    metrics = json.loads((run/'metrics.json').read_text(encoding='utf-8'))
    if metrics['features'] != USED_FEATURES or metrics['classes'] != ['away_win','draw','home_win']:
        raise ValueError('Unsupported Nations League feature or outcome schema')
    for name, digest in metrics['artifact_hashes'].items():
        if Path(name).name != name or sha(run/name) != digest:
            raise ValueError('Nations League artifact checksum mismatch')
    if pd.Timestamp(metrics['trained_at']) > pd.Timestamp.now(tz='UTC'):
        raise ValueError('Future model training timestamp')
    return metrics


def activate(run: Path) -> dict:
    metrics = verified_run(run)
    REGISTRY.parent.mkdir(parents=True,exist_ok=True)
    activation = {'schema_version':1,'active':True,'competition':'UEFA Nations League',
        'run_directory':str(run.resolve().relative_to(MODEL_DIR.resolve())),
        'model_version':'nations-international-'+run.name,'activation_id':uuid4().hex,
        'activated_at':datetime.now(timezone.utc).isoformat(),'authorization':'explicit_user_request',
        'model_sha256':sha(run/'model.pkl'),'metrics_sha256':sha(run/'metrics.json'),
        'target_accuracy':.8,'measured_accuracy':metrics['test']['accuracy'],
        'target_verified':False,'evaluation_role':'retrospective_diagnostic','roi_verified':False}
    if REGISTRY.exists():
        (REGISTRY.parent/('previous_'+activation['activation_id']+'.json')).write_bytes(REGISTRY.read_bytes())
    atomic_json(REGISTRY,activation)
    return activation


def registered() -> tuple[dict,Path,dict]:
    entry = json.loads(REGISTRY.read_text(encoding='utf-8'))
    if not entry.get('active') or entry.get('competition')!='UEFA Nations League':
        raise ValueError('Nations League model is not active')
    run = MODEL_DIR/entry['run_directory']
    metrics = verified_run(run)
    if sha(run/'model.pkl')!=entry['model_sha256'] or sha(run/'metrics.json')!=entry['metrics_sha256']:
        raise ValueError('Active model no longer matches activation receipt')
    return entry,run,metrics


def forecast(fixtures: list[dict], results: list[dict], observed_at: str) -> dict:
    entry,run,metrics = registered()
    now = pd.Timestamp.now(tz='UTC')
    observed = pd.Timestamp(observed_at)
    if observed.tzinfo is None or not 0 <= (now-observed).total_seconds() <= 86400:
        raise ValueError('Current official results capture must be no more than 24 hours old')
    history = pd.read_parquet(run/'dataset.parquet')
    if results:
        history = canonical_matches([history,pd.DataFrame(results)])
    history = history[history.date.lt(now.normalize())]
    state = InternationalState()
    for row in history.to_dict('records'):
        state.update(row)
    model = joblib.load(run/'model.pkl')
    predictions,excluded = [],[]
    for row in fixtures:
        kickoff = pd.Timestamp(row['date'])
        if row['status'] not in {'SCHEDULED','TIMED'} or not now<kickoff<=now+pd.Timedelta(days=7):
            continue
        home,away = team(row['home_team']),team(row['away_team'])
        if row.get('neutral') is None or not row.get('is_group_phase'):
            excluded.append({'match_id':row['match_id'],'reason':'unknown_venue_or_unsupported_phase'})
            continue
        if min(len(state.history[team_key(home)]),len(state.history[team_key(away)]))<5:
            excluded.append({'match_id':row['match_id'],'reason':'insufficient_team_history'})
            continue
        with training_threads(2):
            p = model.predict_proba(pd.DataFrame([state.vector(home,away,row['neutral'])],columns=USED_FEATURES))[0]
        if not np.isfinite(p).all() or (p<0).any() or not np.isclose(p.sum(),1):
            raise ValueError('Invalid Nations League probabilities')
        generated = pd.Timestamp.now(tz='UTC')
        if generated>=kickoff:
            continue
        predictions.append({'match_id':row['match_id'],'competition':'UEFA Nations League',
            'home_team':row['home_team'],'away_team':row['away_team'],'kickoff':kickoff.isoformat(),
            'probabilities':dict(zip(metrics['classes'],p.tolist())),'winner':metrics['classes'][int(p.argmax())],
            'model_version':entry['model_version'],'model_kind':'international_nations_league',
            'activation_id':entry['activation_id'],'active':True,'status':'current',
            'generated_at':generated.isoformat(),'feature_cutoff':now.isoformat(),
            'trained_at':metrics['trained_at'],'history_through':history.date.max().isoformat(),
            'input_quality':'official_uefa_regulation_results','market_features_used':False,
            'target_verified':False,'test_metrics':{k:metrics['test'][k] for k in ['samples','accuracy','log_loss','brier_score']}})
    payload = {'schema_version':1,'generated_at':now.isoformat(),'activation_id':entry['activation_id'],
        'predictions':predictions,'excluded':excluded}
    SNAPSHOT.parent.mkdir(parents=True,exist_ok=True)
    atomic_json(SNAPSHOT,payload)
    return payload
