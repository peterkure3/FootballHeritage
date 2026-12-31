"""Validate a Scrapling UEFA capture, update pipeline fixtures/results and refresh forecasts."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path

import pandas as pd
from sqlalchemy import text

from api.db import get_db_connection
from config import PROCESSED_DATA_DIR
from etl.nations_league import team
from models.expanded_international import key, normalize_official, sha
from models.nations_serving import RESULTS, activate, forecast
from models.predict_football_leagues import atomic_json

COMPETITION = 'UEFA Nations League'


def read_capture(capture: Path) -> tuple[list[dict],str,dict]:
    manifest = json.loads((capture/'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('status')!='complete' or not manifest.get('collections') or any(
        c['competition_id']!='2014' or not c['pagination_complete'] or not c['matches'] for c in manifest['collections']):
        raise ValueError('Expected a complete Nations League only capture')
    rows,seen,rejected,observations = [],set(),Counter(),[]
    for source in manifest['sources']:
        if Path(source['filename']).name!=source['filename'] or source['status']!='collected' or sha(capture/source['filename'])!=source['sha256']:
            raise ValueError('UEFA source checksum mismatch')
        observed = pd.Timestamp(source['observed_at'])
        if observed.tzinfo is None or observed>pd.Timestamp.now(tz='UTC'):
            raise ValueError('Invalid source observation timestamp')
        observations.append(observed)
        payload = json.loads((capture/source['filename']).read_text(encoding='utf-8'))
        if len(payload)!=source['matches']:
            raise ValueError('Source match count mismatch')
        for raw in payload:
            if str(raw['competition']['id'])!='2014' or raw['competition']['code']!='UNL' or str(raw['seasonYear'])!=str(source['season_year']):
                raise ValueError('Wrong competition or season')
            identifier = str(raw['id'])
            if not identifier.isdecimal() or identifier in seen:
                raise ValueError('Invalid or duplicate official match ID')
            seen.add(identifier)
            row,reason = normalize_official(raw,source['observed_at'],{})
            if row is None and reason=='not_a_completed_match' and raw['status'] in {'UPCOMING','SCHEDULED','TIMED','LIVE','CANCELLED','CANCELED','POSTPONED'}:
                sides = [raw['homeTeam'],raw['awayTeam']]
                date = pd.Timestamp((raw.get('kickOffTime') or {}).get('dateTime'))
                if pd.isna(date) or date.tzinfo is None or any(s.get('isPlaceHolder') or s.get('teamTypeDetail')!='NATIONAL_MEN_TEAM_A' for s in sides):
                    rejected['unsupported_future_fixture'] += 1
                    continue
                country,home_country = raw['stadium'].get('countryCode'),sides[0].get('countryCode')
                neutral = country!=home_country if country and home_country else None
                row = {'date':date.isoformat(),'home_team':team(sides[0]['internationalName']),
                    'away_team':team(sides[1]['internationalName']),'home_score':None,'away_score':None,
                    'status':'SCHEDULED' if raw['status']=='UPCOMING' else raw['status'],
                    'neutral':neutral,'is_group_phase':raw['round'].get('mode')=='GROUP',
                    'provider_match_id':'uefa:'+identifier,'competition':'UNL','official_edition':str(raw['seasonYear'])}
            if row is None:
                rejected[reason] += 1
                continue
            row['result'] = None if row['status']!='FINISHED' else (
                'home_win' if row['home_score']>row['away_score'] else 'away_win' if row['home_score']<row['away_score'] else 'draw')
            row['observed_at'] = source['observed_at']
            rows.append(row)
    if len({key(r['date'],r['home_team'],r['away_team']) for r in rows})!=len(rows):
        raise ValueError('Ambiguous official fixture identity')
    if not observations or not rows:
        raise ValueError('No usable official fixtures')
    return rows,min(observations).isoformat(),dict(rejected)


def sync_rows(rows: list[dict], apply: bool) -> tuple[list[dict],dict]:
    counts = Counter()
    matched = []
    with get_db_connection().begin() as connection:
        connection.execute(text('SELECT pg_advisory_xact_lock(2014, 2027)'))
        existing = connection.execute(text("SELECT * FROM matches WHERE competition IN (:name,:code) FOR UPDATE"),
            {'name':COMPETITION,'code':'UNL'}).mappings().all()
        by_key = {}
        for old in existing:
            identity = key(old['date'],old['home_team'],old['away_team'])
            if identity in by_key:
                raise ValueError('Ambiguous stored Nations League fixture')
            by_key[identity] = old
        for row in rows:
            identity = key(row['date'],row['home_team'],row['away_team'])
            old = by_key.get(identity)
            # Namespace official IDs; never assume they share football-data.org's IDs.
            match_id = old['match_id'] if old else -1_000_000_000-int(row['provider_match_id'].split(':')[1])
            collision = connection.execute(text('SELECT competition,home_team,away_team FROM matches WHERE match_id=:id'),{'id':match_id}).mappings().first()
            if old is None and collision:
                raise ValueError('Namespaced match ID collision')
            if old and old['result'] is not None:
                if row['status']!='FINISHED' or (old['home_score'],old['away_score'],old['result'])!=(row['home_score'],row['away_score'],row['result']):
                    raise ValueError('Official score conflicts with stored settled result; review required')
            params = {**row,'match_id':int(match_id),'competition':COMPETITION,
                'date':pd.Timestamp(row['date']).tz_convert('UTC').tz_localize(None).to_pydatetime(),
                'season':f"{int(row['official_edition'])-1}-07-01"}
            changed = not old or any(old[k]!=params[k] for k in ['date','home_score','away_score','result','status','competition'])
            counts['inserted' if not old else 'updated' if changed else 'unchanged'] += 1
            if apply and changed:
                if old:
                    connection.execute(text("""UPDATE matches SET competition=:competition,date=:date,
                        home_score=:home_score,away_score=:away_score,result=:result,status=:status,
                        updated_at=NOW() WHERE match_id=:match_id"""),params)
                else:
                    connection.execute(text("""INSERT INTO matches(match_id,sport_type,competition,season,date,
                        home_team,away_team,home_score,away_score,result,status,data_source)
                        VALUES(:match_id,'football',:competition,CAST(:season AS DATE),:date,:home_team,
                        :away_team,:home_score,:away_score,:result,:status,'uefa:official-regulation')"""),params)
            matched.append({**row,'match_id':int(match_id),
                'home_team':old['home_team'] if old else row['home_team'],
                'away_team':old['away_team'] if old else row['away_team']})
    return matched,dict(counts)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture',type=Path,required=True)
    parser.add_argument('--apply',action='store_true',help='Commit verified fixtures and results')
    parser.add_argument('--publish',action='store_true',help='Refresh the active Nations League snapshot')
    parser.add_argument('--activate-run',type=Path,help='Explicitly activate this local expanded candidate')
    args = parser.parse_args()
    if (args.publish or args.activate_run) and not args.apply:
        parser.error('--publish and --activate-run require --apply')
    rows,observed,rejected = read_capture(args.capture)
    if (pd.Timestamp.now(tz='UTC')-pd.Timestamp(observed)).total_seconds()>86400:
        raise ValueError('Fetch a current capture before updating results')
    matched,counts = sync_rows(rows,args.apply)
    report = {'applied':args.apply,'capture':str(args.capture),'capture_manifest_sha256':sha(args.capture/'manifest.json'),
        'observed_at':observed,'database':counts,'rejected':rejected,
        'completed_results':sum(r['status']=='FINISHED' for r in matched)}
    if args.apply:
        previous = json.loads(RESULTS.read_text(encoding='utf-8'))['results'] if RESULTS.exists() else []
        results_by_id = {r['provider_match_id']:r for r in previous}
        results_by_id.update({r['provider_match_id']:r for r in matched if r['status']=='FINISHED'})
        results = list(results_by_id.values())
        atomic_json(RESULTS,{'schema_version':1,'observed_at':observed,'capture':str(args.capture),'results':results})
        if args.activate_run:
            report['activation'] = activate(args.activate_run)
        if args.publish:
            predictions = forecast(matched,results,observed)
            report['forecasts'] = len(predictions['predictions'])
            report['forecast_exclusions'] = predictions['excluded']
        audit = PROCESSED_DATA_DIR/'nations_league_updates'
        audit.mkdir(parents=True,exist_ok=True)
        atomic_json(audit/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json'),report)
    print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()
