"""Assemble verified collection, squad, form and research evidence in one report."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import pandas as pd

from etl.fetch_football_form import last_five
from etl.nations_league import team
from models.data import canonical_matches
from models.nations_league_data import load_capture


def report(capture: Path, squads: Path, model: Path, review: Path, output: Path) -> dict:
    data = load_capture(capture)
    squad_manifest = json.loads((squads/'manifest.json').read_text(encoding='utf-8'))
    raw = (squads/'squads.json').read_bytes()
    if squad_manifest['competition'] != 'UNL' or hashlib.sha256(raw).hexdigest() != squad_manifest['dataset_sha256']:
        raise ValueError('Squad capture identity/checksum mismatch')
    for source in squad_manifest['sources']:
        if source['status'] == 'captured' and hashlib.sha256((squads/source['filename']).read_bytes()).hexdigest() != source['sha256']:
            raise ValueError('Official squad source checksum mismatch')
    roster = {team(row['team']):row for row in json.loads(raw)['squads']}
    metrics = json.loads((model/'metrics.json').read_text(encoding='utf-8'))
    model_review = json.loads(review.read_text(encoding='utf-8'))
    if metrics['active'] or model_review['active'] or not model_review['probability_replay_verified']:
        raise ValueError('Expected independently verified inactive research model')
    frames = [pd.read_parquet(model/'dataset.parquet')]
    completed = [row for row in data['events'] if row['status']=='FINISHED']
    if completed:
        frames.append(pd.DataFrame(completed))
    history = canonical_matches(frames)
    now = datetime.now(timezone.utc)
    upcoming = [row for row in data['events'] if row['status']=='SCHEDULED' and datetime.fromisoformat(row['date'])>now]
    fixtures = canonical_matches([pd.DataFrame(upcoming)]) if upcoming else pd.DataFrame()
    forms = []
    for row in fixtures.to_dict('records'):
        entry = {'date':row['date'].isoformat(),'home_team':row['home_team'],'away_team':row['away_team'],
                 'home_form':last_five(history,row['home_team'],now),'away_form':last_five(history,row['away_team'],now)}
        for side in ['home','away']:
            squad = roster.get(team(row[side+'_team']))
            entry[side+'_squad'] = {'status':squad['status'],'players':len(squad['players']),
                                   'source_url':squad['source_url'],'observed_at':squad['observed_at']} if squad else None
        forms.append(entry)
    result = {'generated_at':now.isoformat(),'competition':'UNL','active':False,
        'capture_directory':str(capture),'squad_directory':str(squads),'model_directory':str(model),
        'dataset_sha256':hashlib.sha256((capture/'dataset.json').read_bytes()).hexdigest(),
        'squads_sha256':squad_manifest['dataset_sha256'],
        'model_sha256':hashlib.sha256((model/'model.pkl').read_bytes()).hexdigest(),
        'upcoming_fixtures':len(fixtures),'official_rosters':len(roster),'roster_players':squad_manifest['players'],
        'odds_observations':len(data['odds']),
        'odds_by_kind':pd.Series([r['price_kind'] for r in data['odds']]).value_counts().to_dict(),
        'prematch_observations_at_capture':sum(bool(r['prematch_verified']) for r in data['odds']),
        'research_dataset_rows':metrics['dataset_rows'],'research_nations_league_rows':metrics['nations_league_rows'],
        'model_verification':model_review,'fixtures':forms,
        'form_scope':'Available national-team friendlies since 2000 and Nations League group-phase results; not complete all-competition form',
        'odds_note':'Observed timestamps are retained. Historical prices are research-only; aggregate best prices are not one executable bookmaker offer.',
        'squad_note':'Official current competition rosters, not confirmed match XIs or historical call-ups.',
        'remaining_limitations':['FootyStats HTTP/browser 403; older supplied-site archives disallowed by robots policy',
            'Historical pre-kickoff prices unavailable for a reliable ROI backtest',
            'No production activation; draw recall is poor and held-out windows are limited',
            'No UI deployment, database import or scheduler registration performed']}
    with output.open('x',encoding='utf-8') as stream:
        json.dump(result,stream,indent=2,ensure_ascii=False,allow_nan=False)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ['capture','squads','model','review','output']:
        parser.add_argument('--'+name,type=Path,required=True)
    args = parser.parse_args()
    data = report(args.capture,args.squads,args.model,args.review,args.output)
    print(json.dumps({k:data[k] for k in ['upcoming_fixtures','official_rosters','roster_players','odds_observations','odds_by_kind','prematch_observations_at_capture','research_dataset_rows','research_nations_league_rows']},indent=2))
