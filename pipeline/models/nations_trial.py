"""Frozen, append-only Nations League accuracy validation; never promotes models."""
from datetime import datetime, timezone
import hashlib
import json
import re
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from etl.nations_league import team
from models.data import canonical_matches, team_key
from models.international_research import InternationalState, USED_FEATURES, prepare_archive, verified_archive
from models.nations_league_data import load_capture
from models.paper_trial import result_key
from models.trial_study import atomic_create, digest
from scripts.audit_nations_research import official_results, wilson

POLICY = {'version':1,'competition':'UNL','market':'REGULATION_TIME_1X2',
    'phase':'league_group_only','confidence_threshold':.7,'target_accuracy':.8,
    'minimum_selected':100,'minimum_selected_days':20,'minimum_coverage':.2,
    'minimum_history_per_team':5,'maximum_history_age_days':14,
    'maximum_capture_age_seconds':900,'maximum_fixture_horizon_days':7,
    'cohort':'first_complete_day_prefix_reaching_sample_and_days',
    'acceptance':'accuracy_and_95pct_wilson_and_day_bootstrap_lower_bounds_at_least_target',
    'bootstrap_samples':2000,'seed':42,'auto_activate':False,'roi_claim':False}
COUNTRIES = {team(n) for n in ['Albania','Andorra','Armenia','Austria','Azerbaijan','Belarus',
    'Belgium','Bosnia and Herzegovina','Bulgaria','Croatia','Cyprus','Czech Republic','Denmark',
    'England','Estonia','Faroe Islands','Finland','France','Georgia','Germany','Gibraltar',
    'Greece','Hungary','Iceland','Israel','Italy','Kazakhstan','Kosovo','Latvia','Liechtenstein',
    'Lithuania','Luxembourg','Malta','Moldova','Montenegro','Netherlands','North Macedonia',
    'Northern Ireland','Norway','Poland','Portugal','Republic of Ireland','Romania','San Marino',
    'Scotland','Serbia','Slovakia','Slovenia','Spain','Sweden','Switzerland','Türkiye','Ukraine','Wales']}


def utc(value) -> pd.Timestamp:
    instant = pd.Timestamp(value)
    if instant.tzinfo is None or pd.isna(instant):
        raise ValueError('Timezone-aware timestamp required')
    return instant.tz_convert('UTC')


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def code_hashes() -> dict:
    root = Path(__file__).resolve().parents[1]
    return {name:file_hash(root/name) for name in ['models/nations_trial.py','models/international_research.py',
        'models/features.py','models/data.py','etl/nations_league.py','models/paper_trial.py',
        'models/football_identity.py','models/trial_study.py','scripts/audit_nations_research.py',
        'scripts/collect_nations_trial_inputs.py']}


def freeze(path: Path, value: dict) -> dict:
    envelope = {'sha256':digest(value),'payload':value}
    atomic_create(path,envelope)
    return read_frozen(path)


def read_frozen(path: Path) -> dict:
    envelope = json.loads(path.read_text(encoding='utf-8'))
    if digest(envelope['payload']) != envelope['sha256']:
        raise ValueError('Trial ledger checksum mismatch')
    return envelope['payload']


def initialize(run: Path, directory: Path) -> dict:
    if directory.exists():
        return load_protocol(directory)
    metrics = json.loads((run/'metrics.json').read_text(encoding='utf-8'))
    for filename,expected in metrics['artifact_hashes'].items():
        if file_hash(run/filename) != expected:
            raise ValueError('Candidate artifact checksum mismatch')
    now = pd.Timestamp.now(tz='UTC')
    if utc(metrics['trained_at']) > now or metrics['active']:
        raise ValueError('Expected an already trained inactive candidate')
    directory.mkdir(parents=True,exist_ok=False)
    frozen = directory/'candidate'
    frozen.mkdir()
    for filename in ['model.pkl','dataset.parquet','metrics.json']:
        (frozen/filename).write_bytes((run/filename).read_bytes())
    for name in ['forecasts','observations','settlements','assessments']:
        (directory/name).mkdir()
    protocol = {'policy':POLICY,'frozen_at':now.isoformat(),'classes':metrics['classes'],
        'candidate_source':str(run.resolve()),'candidate_hashes':{p.name:file_hash(p) for p in frozen.iterdir()},
        'code_hashes':code_hashes(),'active':False,'selection_scope':'selected picks; all eligible forecasts and all observed exclusions retained'}
    protocol['study_id'] = digest(protocol)
    freeze(directory/'protocol.json',protocol)
    return load_protocol(directory)


def load_protocol(directory: Path) -> dict:
    protocol = read_frozen(directory/'protocol.json')
    if protocol['policy'] != POLICY or protocol['code_hashes'] != code_hashes():
        raise ValueError('Frozen policy or prediction code changed; start a separately validated study')
    for name,expected in protocol['candidate_hashes'].items():
        if file_hash(directory/'candidate'/name) != expected:
            raise ValueError('Frozen candidate changed')
    if digest({k:v for k,v in protocol.items() if k!='study_id'}) != protocol['study_id']:
        raise ValueError('Study identity mismatch')
    return protocol


def neutral_flag(home: str, country: str | None) -> bool | None:
    home,country = team(home),team(country or '')
    return home != country if home in COUNTRIES and country in COUNTRIES else None


def event_id(row: dict) -> str:
    if not row.get('provider_match_id'):
        raise ValueError('Missing source fixture ID')
    return digest({'provider':'oddsportal','id':row['provider_match_id']})


def source_checks(capture: Path, now: pd.Timestamp) -> tuple[dict,dict,dict]:
    data = load_capture(capture)
    manifest = json.loads((capture/'manifest.json').read_text(encoding='utf-8'))
    for source in manifest['sources']:
        if source['status'] == 'captured' and file_hash(capture/source['filename']) != source['sha256']:
            raise ValueError('Raw capture checksum mismatch')
        if source['status'] == 'captured' and utc(source['observed_at'])>now:
            raise ValueError('Capture observation is in the future')
    official = official_results(capture/'official') if (capture/'official/manifest.json').exists() else {}
    return data,manifest,official


def history_state(frozen: Path, rows: list[dict], official: dict, cutoff: pd.Timestamp,
                  additional: pd.DataFrame | None = None) -> tuple[InternationalState,pd.DataFrame,set]:
    history = pd.read_parquet(frozen/'dataset.parquet')
    if additional is not None and not additional.empty:
        history = canonical_matches([history,additional])
    known = {(r.date.strftime('%Y-%m-%d'),r.home_team,r.away_team):(r.home_score,r.away_score,bool(r.neutral)) for r in history.itertuples()}
    extra,blocked = [],set()
    for row in rows:
        if not row['data_source'].startswith('oddsportal') or row['status']!='FINISHED' or utc(row['date'])>=cutoff.normalize():
            continue
        if not re.fullmatch(r'\s*-\s*League [ABCD]',row.get('stage') or ''):
            continue
        neutral = neutral_flag(row['home_team'],row.get('venue_country'))
        key = (row['date'][:10],team(row['home_team']),team(row['away_team']))
        if key in known:
            if known[key][:2]!=(row['home_score'],row['away_score']):
                raise ValueError('Provider result conflicts with verified history')
            if neutral is None:
                neutral = known[key][2]
        if neutral is None or key not in official:
            blocked.update([team_key(row['home_team']),team_key(row['away_team'])])
            continue
        if official[key] != (row['home_score'],row['away_score']):
            raise ValueError('Official and provider final scores conflict')
        extra.append({**row,'neutral':neutral})
    if extra:
        history = canonical_matches([history,pd.DataFrame(extra)])
    history = history[history.date.lt(cutoff.normalize())].copy()
    known_finals = {(r.date.strftime('%Y-%m-%d'),r.home_team,r.away_team) for r in history.itertuples() if r.competition=='UNL'}
    for key in official:
        if utc(key[0]+'T00:00:00Z')<cutoff.normalize() and key not in known_finals:
            blocked.update([team_key(key[1]),team_key(key[2])])
    state = InternationalState()
    for row in history.sort_values(['date','home_key','away_key']).to_dict('records'):
        state.update(row)
    return state,history,blocked


def eligibility(row: dict, corroborated: set, history: pd.DataFrame, blocked: set,
                protocol: dict, now: pd.Timestamp) -> str | None:
    kickoff,observed = utc(row['date']),utc(row['observed_at'])
    if not utc(protocol['frozen_at']) <= observed <= now < kickoff:
        return 'not_fresh_pre_kickoff_after_freeze'
    if (now-observed).total_seconds()>POLICY['maximum_capture_age_seconds']:
        return 'stale_capture'
    if kickoff-now>pd.Timedelta(days=POLICY['maximum_fixture_horizon_days']):
        return 'outside_horizon'
    if not re.fullmatch(r'\s*-\s*League [ABCD]',row.get('stage') or ''):
        return 'outside_verified_group_phase'
    if result_key(team(row['home_team']),team(row['away_team']),kickoff) not in corroborated:
        return 'fixture_not_corroborated'
    if neutral_flag(row['home_team'],row.get('venue_country')) is None:
        return 'unknown_venue_country'
    for name in [row['home_team'],row['away_team']]:
        key = team_key(name)
        if key in blocked:
            return 'unverified_recent_result_or_venue'
        past = history[history.home_key.eq(key)|history.away_key.eq(key)]
        if len(past)<POLICY['minimum_history_per_team']:
            return 'insufficient_team_history'
        if now-past.date.max()>pd.Timedelta(days=POLICY['maximum_history_age_days']):
            return 'stale_team_history'
    return None


def record(directory: Path, capture: Path) -> dict:
    protocol = load_protocol(directory)
    now = pd.Timestamp.now(tz='UTC')
    data,manifest,official = source_checks(capture,now)
    base = directory/'candidate'
    fresh = capture/'international'
    verified_archive(fresh)
    archive_rows = prepare_archive(pd.read_csv(fresh/'results.csv'),pd.read_csv(fresh/'shootouts.csv'),now)
    original = pd.read_parquet(base/'dataset.parquet')
    original_scores = {(r.fixture_day,r.home_key,r.away_key):(r.home_score,r.away_score,bool(r.neutral)) for r in original.itertuples()}
    for row in archive_rows.itertuples():
        key = (row.fixture_day,row.home_key,row.away_key)
        if key in original_scores and original_scores[key]!=(row.home_score,row.away_score,bool(row.neutral)):
            raise ValueError('Fresh international archive revised frozen history; review required')
    # State may learn newly observed earlier results; the fitted estimator stays frozen.
    state,history,blocked = history_state(base,data['events'],official,now,archive_rows)
    corroborated = {result_key(team(r['home_team']),team(r['away_team']),r['date']) for r in data['events']
        if r['data_source'].startswith('oddalerts') and r['status']=='SCHEDULED' and
        0<=(now-utc(r['observed_at'])).total_seconds()<=POLICY['maximum_capture_age_seconds'] and utc(r['observed_at'])>=utc(protocol['frozen_at'])}
    model = joblib.load(directory/'candidate/model.pkl')
    decisions,seen = [],set()
    for row in data['events']:
        if not row['data_source'].startswith('oddsportal') or row['status']!='SCHEDULED' or utc(row['date'])<=now:
            continue
        identifier = event_id(row)
        if identifier in seen:
            continue
        seen.add(identifier)
        entry = {'fixture_id':identifier,'provider_match_id':row['provider_match_id'],
            'home':team(row['home_team']),'away':team(row['away_team']),'kickoff':utc(row['date']).isoformat(),
            'observed_at':row['observed_at'],'source_url':row['source_url']}
        existing = directory/'forecasts'/(identifier+'.json')
        if existing.exists():
            previous = read_frozen(existing)
            entry.update(status='already_frozen' if all(previous[k]==entry[k] for k in ['home','away','kickoff']) else 'fixture_changed_after_freeze')
            decisions.append(entry)
            continue
        reason = eligibility(row,corroborated,history,blocked,protocol,now)
        if reason:
            decisions.append({**entry,'status':'excluded','reason':reason})
            continue
        neutral = neutral_flag(row['home_team'],row.get('venue_country'))
        vector = state.vector(entry['home'],entry['away'],neutral)
        from models.training_resources import training_threads
        with training_threads(2):
            p = model.predict_proba(pd.DataFrame([vector],columns=USED_FEATURES))[0]
        generated = pd.Timestamp.now(tz='UTC')
        if generated>=utc(row['date']):
            decisions.append({**entry,'status':'excluded','reason':'completed_after_kickoff'})
            continue
        if not np.isfinite(p).all() or (p<0).any() or not np.isclose(p.sum(),1):
            raise ValueError('Invalid forecast probability distribution')
        winner = protocol['classes'][int(p.argmax())]
        forecast = {**entry,'study_id':protocol['study_id'],'generated_at':generated.isoformat(),
            'feature_cutoff':now.isoformat(),'history_through':history.date.max().isoformat(),
            'candidate_hashes':protocol['candidate_hashes'],'input_capture':str(capture.resolve()),
            'input_dataset_sha256':manifest['dataset_sha256'],'venue':row.get('venue'),
            'input_manifest_sha256':file_hash(capture/'manifest.json'),
            'international_manifest_sha256':file_hash(fresh/'manifest.json'),
            'venue_country':row.get('venue_country'),'neutral':neutral,'features':vector,
            'probabilities':dict(zip(protocol['classes'],p.tolist())),'winner':winner,'confidence':float(p.max()),
            'selected':bool(p.max()>=POLICY['confidence_threshold']),'active':False}
        saved = freeze(existing,forecast)
        decisions.append({**entry,'status':'selected' if saved['selected'] else 'abstained','confidence':saved['confidence'],'winner':saved['winner']})
    batch = {'study_id':protocol['study_id'],'recorded_at':pd.Timestamp.now(tz='UTC').isoformat(),
             'capture':str(capture.resolve()),'dataset_sha256':manifest['dataset_sha256'],'decisions':decisions}
    freeze(directory/'observations'/(digest(batch)+'.json'),batch)
    return batch


def settle(directory: Path, capture: Path) -> dict:
    protocol = load_protocol(directory)
    now = pd.Timestamp.now(tz='UTC')
    data,manifest,official = source_checks(capture,now)
    results = {}
    for row in data['events']:
        if row['data_source'].startswith('oddsportal') and row['status']=='FINISHED':
            results.setdefault(event_id(row),[]).append(row)
    settled = 0
    for path in sorted((directory/'forecasts').glob('*.json')):
        forecast = read_frozen(path)
        destination = directory/'settlements'/path.name
        if destination.exists():
            read_frozen(destination)
            continue
        matches = results.get(forecast['fixture_id'],[])
        if not matches:
            continue
        scores = {(r['home_score'],r['away_score'],r['date'],r['home_team'],r['away_team']) for r in matches}
        if len(scores)!=1:
            raise ValueError('Conflicting exact fixture results')
        row = matches[0]
        if result_key(forecast['home'],forecast['away'],forecast['kickoff']) != result_key(row['home_team'],row['away_team'],row['date']):
            continue
        if not utc(forecast['generated_at'])<utc(forecast['kickoff'])<utc(row['observed_at'])<=now:
            raise ValueError('Invalid prospective settlement timestamps')
        key = (row['date'][:10],team(row['home_team']),team(row['away_team']))
        if key not in official or official[key]!=(row['home_score'],row['away_score']):
            continue
        winner = 'home_win' if row['home_score']>row['away_score'] else 'away_win' if row['away_score']>row['home_score'] else 'draw'
        freeze(destination,{'study_id':protocol['study_id'],'fixture_id':forecast['fixture_id'],
            'forecast_sha256':digest(forecast),'settled_at':now.isoformat(),'result':winner,
            'correct':winner==forecast['winner'],'home_score':row['home_score'],'away_score':row['away_score'],
            'capture':str(capture.resolve()),'dataset_sha256':manifest['dataset_sha256'],'result_source_url':row['source_url']})
        settled += 1
    return {'newly_settled':settled,'active':False}


def summarize_entries(entries: list[dict], observed: dict) -> dict:
    ordered = sorted(entries,key=lambda e:(e['forecast']['kickoff'],e['forecast']['fixture_id']))
    by_day = {}
    for entry in ordered:
        by_day.setdefault(entry['forecast']['kickoff'][:10],[]).append(entry)
    cohort,selected_days,end = [],set(),None
    for day,rows in sorted(by_day.items()):
        cohort.extend(rows)
        selected = [e for e in cohort if e['forecast']['selected']]
        if any(e['forecast']['selected'] for e in rows):
            selected_days.add(day)
        if len(selected)>=POLICY['minimum_selected'] and len(selected_days)>=POLICY['minimum_selected_days']:
            end = day
            break
    target = [e for e in cohort if e['forecast']['selected']]
    finished = [e for e in target if e.get('settlement')]
    all_finished = [e for e in ordered if e.get('settlement')]
    all_selected = [e for e in ordered if e['forecast']['selected']]
    pending = [e for e in cohort if not e.get('settlement')]
    correct = sum(e['settlement']['correct'] for e in finished)
    all_correct = sum(e['settlement']['correct'] for e in all_finished)
    selected_settled = [e for e in ordered if e['forecast']['selected'] and e.get('settlement')]
    denominator = sum(kickoff[:10]<=end for kickoff in observed.values()) if end else len(observed)
    coverage = len(target)/denominator if denominator else 0
    result = {'status':'collecting','active':False,'recorded_forecasts':len(ordered),
        'observed_fixtures':len(observed),'selected_forecasts':len(all_selected),
        'abstained_forecasts':len(ordered)-len(all_selected),'settled_forecasts':len(all_finished),
        'selected_settled':len(selected_settled),'pending_selected':len(all_selected)-len(selected_settled),
        'selected_accuracy_so_far':sum(e['settlement']['correct'] for e in selected_settled)/len(selected_settled) if selected_settled else None,
        'all_eligible_accuracy_so_far':all_correct/len(all_finished) if all_finished else None,
        'selected_coverage_all_observed':len(all_selected)/len(observed) if observed else 0,
        'cohort_end_day':end,'cohort_selected':len(target),'cohort_selected_days':len(selected_days),
        'cohort_coverage':coverage,'cohort_pending_forecasts':len(pending),
        'selections_remaining':max(0,POLICY['minimum_selected']-len(finished)),
        'days_remaining':max(0,POLICY['minimum_selected_days']-len(selected_days)),
        'roi_verified':False,'activation_performed':False}
    if end is None or pending:
        return result
    rate = correct/len(finished)
    intervals = wilson(correct,len(finished))
    blocks = [[e['settlement']['correct'] for e in finished if e['forecast']['kickoff'][:10]==day] for day in sorted(selected_days)]
    rng = np.random.default_rng(POLICY['seed'])
    bootstrap = []
    for _ in range(POLICY['bootstrap_samples']):
        sample = [blocks[i] for i in rng.integers(0,len(blocks),len(blocks))]
        bootstrap.append(sum(sum(b) for b in sample)/sum(len(b) for b in sample))
    clustered = np.quantile(bootstrap,[.025,.975]).tolist()
    passed = bool(rate>=POLICY['target_accuracy'] and intervals[0]>=POLICY['target_accuracy']
                  and clustered[0]>=POLICY['target_accuracy'] and coverage>=POLICY['minimum_coverage'])
    result.update(status='paper_accuracy_evidence_passed' if passed else 'paper_accuracy_target_not_established',
                  cohort_accuracy=rate,accuracy_wilson_95pct=intervals,accuracy_day_bootstrap_95pct=clustered,
                  cohort_correct=correct,cohort_sha256=digest(cohort))
    return result


def summary(directory: Path) -> dict:
    protocol = load_protocol(directory)
    entries = []
    observed = {}
    for path in (directory/'observations').glob('*.json'):
        batch = read_frozen(path)
        if batch['study_id']!=protocol['study_id']:
            raise ValueError('Observation belongs to a different study')
        for row in batch['decisions']:
            observed[row['fixture_id']] = row['kickoff']
    for path in (directory/'forecasts').glob('*.json'):
        forecast = read_frozen(path)
        if forecast['study_id']!=protocol['study_id'] or forecast['candidate_hashes']!=protocol['candidate_hashes']:
            raise ValueError('Forecast belongs to a different model or policy')
        if not utc(protocol['frozen_at'])<=utc(forecast['observed_at'])<=utc(forecast['feature_cutoff'])<=utc(forecast['generated_at'])<utc(forecast['kickoff']):
            raise ValueError('Forecast was not recorded prospectively')
        receipt_path = directory/'settlements'/path.name
        receipt = read_frozen(receipt_path) if receipt_path.exists() else None
        if receipt and (receipt['forecast_sha256']!=digest(forecast) or receipt['study_id']!=protocol['study_id']
                        or receipt['correct']!=(receipt['result']==forecast['winner'])):
            raise ValueError('Settlement and frozen forecast disagree')
        entries.append({'forecast':forecast,'settlement':receipt})
        observed[forecast['fixture_id']] = forecast['kickoff']
    result = summarize_entries(entries,observed) | {'study_id':protocol['study_id'],'policy':POLICY,'frozen_at':protocol['frozen_at']}
    assessment = directory/'assessments/assessment.json'
    if assessment.exists():
        frozen = read_frozen(assessment)
        if frozen['study_id']!=protocol['study_id']:
            raise ValueError('Assessment study mismatch')
        return frozen
    if result['status']!='collecting':
        return freeze(assessment,result)
    return result
