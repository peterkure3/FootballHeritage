"""Manually update official UEFA Nations League regulation-time results.

From the repository root:\
    pipeline\\.venv\\Scripts\\python.exe pipeline\\etl\\update_unl_results.py
    pipeline\\.venv\\Scripts\\python.exe pipeline\\etl\\update_unl_results.py --dry-run

Uses the isolated Scrapling environment for collection. Does not retrain models.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

PIPELINE = Path(__file__).resolve().parents[1]
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

COMPETITION = 'UEFA Nations League'
ALIASES = {'Turkey':'Türkiye', 'Turkiye':'Türkiye', 'Türki̇ye':'Türkiye',
    'Ireland':'Republic of Ireland', 'Czechia':'Czech Republic',
    'Bosnia & Herzegovina':'Bosnia and Herzegovina'}
FORFEITS = {('2020-11-15','Romania','Norway'), ('2020-11-17','Switzerland','Ukraine'),
    ('2024-11-15','Romania','Kosovo')}


def utc(value):
    date = datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if date.tzinfo is None:
        raise ValueError('Timezone-aware official timestamp required')
    return date.astimezone(timezone.utc)


def name(value):
    value = ' '.join(str(value).split())
    return ALIASES.get(value,value)


def identity(date, home, away):
    # Stored pipeline timestamps are UTC without a timezone.
    from models.data import team_key
    return str(date)[:10],team_key(name(home)),team_key(name(away))


def atomic_json(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary = path.with_name(path.name+'.'+uuid4().hex+'.tmp')
    temporary.write_text(json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    os.replace(temporary,path)


def normalize(raw, edition, observed):
    competition = raw.get('competition') or {}
    if str(competition.get('id'))!='2014' or str(raw.get('seasonYear'))!=str(edition):
        raise ValueError('Official competition or edition mismatch')
    if (competition.get('sex'),competition.get('age'),competition.get('teamCategory'),competition.get('sportsType')) != ('MALE','ADULT','NATIONAL','FOOTBALL'):
        raise ValueError('Unexpected national-team competition scope')
    if raw.get('status')!='FINISHED':
        return None,'not_finished'
    sides = [raw.get(side) or {} for side in ['homeTeam','awayTeam']]
    if any(s.get('teamTypeDetail')!='NATIONAL_MEN_TEAM_A' or s.get('isPlaceHolder') or not s.get('internationalName') for s in sides):
        return None,'unsupported_team'
    kickoff = (raw.get('kickOffTime') or {}).get('dateTime')
    if not kickoff:
        return None,'missing_kickoff'
    date = utc(kickoff)
    if date>=utc(observed) or (raw.get('fullTimeAt') and utc(raw['fullTimeAt'])>utc(observed)):
        return None,'not_yet_completed'
    home,away = [name(s['internationalName']) for s in sides]
    if (date.date().isoformat(),home,away) in FORFEITS:
        return None,'administrative_forfeit'
    score = (raw.get('score') or {}).get('regular') or {}
    goals = [score.get('home'),score.get('away')]
    if any(type(g) is not int or g<0 for g in goals):
        return None,'unknown_regulation_score'
    country = (raw.get('stadium') or {}).get('countryCode')
    home_country = sides[0].get('countryCode')
    neutral = country!=home_country if country and home_country else None
    identifier = str(raw.get('id',''))
    if not identifier.isdecimal() or not 0<int(identifier)<1_000_000_000:
        raise ValueError('Unsupported official match ID')
    return {'provider_match_id':'uefa:'+identifier,'date':date.isoformat(),
        'home_team':home,'away_team':away,'home_score':goals[0],'away_score':goals[1],
        'result':'home_win' if goals[0]>goals[1] else 'away_win' if goals[0]<goals[1] else 'draw',
        'competition':'UNL','official_edition':str(edition),'status':'FINISHED',
        'neutral':neutral,'is_group_phase':(raw.get('round') or {}).get('mode')=='GROUP',
        'data_source':'uefa:official-regulation','observed_at':observed},'accepted'


def collect(edition, output):
    from etl.scrapling_transport import ScraplingTransport
    output.mkdir(parents=True,exist_ok=False)
    http = ScraplingTransport()
    rows,sources,seen,rejected = [],[],set(),Counter()
    offset = 0
    for page in range(20):
        url = f'https://match.uefa.com/v5/matches?competitionId=2014&seasonYear={edition}&limit=500&offset={offset}&order=ASC'
        response = http.get(url,timeout=50)
        response.raise_for_status()
        observed = datetime.now(timezone.utc).isoformat()
        payload = response.json()
        if not isinstance(payload,list):
            raise ValueError('Expected official match list')
        sources.append({'url':url,'observed_at':observed,'matches':len(payload),
            'response_sha256':hashlib.sha256(response.content).hexdigest()})
        for raw in payload:
            identifier = str(raw.get('id'))
            if identifier in seen:
                raise ValueError('Duplicate official match ID: pagination may be ignored')
            seen.add(identifier)
            row,reason = normalize(raw,edition,observed)
            rejected[reason] += 1
            if row:
                rows.append(row)
        if not payload:
            break
        offset += len(payload)
        time.sleep(1)
    else:
        raise ValueError('Official pagination did not complete')
    if not rows:
        raise ValueError('No verified completed results returned')
    atomic_json(output/'results.json',{'results':rows})
    manifest = {'schema_version':1,'status':'complete','edition':edition,'sources':sources,
        'rejected':{k:v for k,v in rejected.items() if k!='accepted'},
        'results_sha256':hashlib.sha256((output/'results.json').read_bytes()).hexdigest()}
    atomic_json(output/'manifest.json',manifest)


def load_capture(capture):
    manifest = json.loads((capture/'manifest.json').read_text(encoding='utf-8'))
    raw = (capture/'results.json').read_bytes()
    if manifest.get('status')!='complete' or hashlib.sha256(raw).hexdigest()!=manifest['results_sha256']:
        raise ValueError('Incomplete or modified results capture')
    rows = json.loads(raw)['results']
    for source in manifest['sources']:
        if not 0<=(datetime.now(timezone.utc)-utc(source['observed_at'])).total_seconds()<=86400:
            raise ValueError('Capture is stale or from the future; collect fresh results')
    if not rows or len({identity(r['date'],r['home_team'],r['away_team']) for r in rows})!=len(rows):
        raise ValueError('Empty or ambiguous official results')
    return rows,manifest


def update_database(rows, dry_run=False):
    from sqlalchemy import create_engine, text
    from config import DATABASE_URI
    engine = create_engine(DATABASE_URI)
    counts,matched = Counter(),[]
    try:
        with engine.begin() as connection:
            connection.execute(text('SELECT pg_advisory_xact_lock(2014,2027)'))
            existing = connection.execute(text('SELECT * FROM matches WHERE competition IN (:name,:code) FOR UPDATE'),
                {'name':COMPETITION,'code':'UNL'}).mappings().all()
            by_key = {}
            for old in existing:
                key = identity(old['date'],old['home_team'],old['away_team'])
                if key in by_key:
                    raise ValueError('Ambiguous stored fixture identity')
                by_key[key] = old
            for row in rows:
                old = by_key.get(identity(row['date'],row['home_team'],row['away_team']))
                identifier = old['match_id'] if old else -1_000_000_000-int(row['provider_match_id'].split(':')[1])
                if not old and connection.execute(text('SELECT 1 FROM matches WHERE match_id=:id'),{'id':identifier}).first():
                    raise ValueError('Namespaced fixture ID collision')
                if old and old['result'] is not None and (old['home_score'],old['away_score'],old['result'])!=(row['home_score'],row['away_score'],row['result']):
                    raise ValueError(f'Conflicting settled score for match {identifier}; review required')
                unchanged = old and all(old[k]==row[k] for k in ['home_score','away_score','result','status'])
                counts['unchanged' if unchanged else 'updated' if old else 'inserted'] += 1
                params = {**row,'match_id':identifier,'competition':COMPETITION,
                    'date':utc(row['date']).replace(tzinfo=None),'season':f"{int(row['official_edition'])-1}-07-01"}
                if not dry_run and not unchanged:
                    if old:
                        connection.execute(text("""UPDATE matches SET home_score=:home_score,away_score=:away_score,
                            result=:result,status='FINISHED',updated_at=NOW() WHERE match_id=:match_id"""),params)
                    else:
                        connection.execute(text("""INSERT INTO matches(match_id,sport_type,competition,season,date,
                            home_team,away_team,home_score,away_score,result,status,data_source)
                            VALUES(:match_id,'football',:competition,CAST(:season AS DATE),:date,:home_team,
                            :away_team,:home_score,:away_score,:result,'FINISHED',:data_source)"""),params)
                matched.append({**row,'match_id':identifier})
        return matched,dict(counts)
    finally:
        engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--season-year',type=int,default=2027,help='Edition ending year (2027 means 2026/27)')
    parser.add_argument('--dry-run',action='store_true',help='Collect and validate without changing stored results')
    parser.add_argument('--capture',type=Path,help='Use an existing capture from this script (maximum age 24 hours)')
    parser.add_argument('--collect-only',type=Path,help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.season_year<2019 or args.season_year%2!=1:
        parser.error('--season-year must be an odd edition ending year, starting with 2019')
    if args.collect_only:
        collect(args.season_year,args.collect_only)
        return
    from config import PROCESSED_DATA_DIR, RAW_DATA_DIR
    capture = args.capture or RAW_DATA_DIR/'unl_manual_results'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    if not args.capture:
        scraping_python = PIPELINE/'.venv-scrapling/Scripts/python.exe'
        if not scraping_python.exists():
            if importlib.util.find_spec('scrapling') is None:
                raise RuntimeError('Install requirements-scraping.txt in .venv-scrapling or the current environment')
            scraping_python = Path(sys.executable)
        subprocess.run([str(scraping_python),str(Path(__file__).resolve()),'--season-year',str(args.season_year),
            '--collect-only',str(capture.resolve())],check=True,cwd=PIPELINE)
    rows,manifest = load_capture(capture)
    if manifest['edition']!=args.season_year:
        raise ValueError('Capture edition differs from --season-year')
    matched,counts = update_database(rows,args.dry_run)
    report = {'updated_at':datetime.now(timezone.utc).isoformat(),'dry_run':args.dry_run,
        'edition':args.season_year,'capture':str(capture),'completed_results':len(rows),
        'database':counts,'excluded':manifest['rejected'],'forecast_refresh_performed':False}
    if not args.dry_run:
        history = PROCESSED_DATA_DIR/'nations_league_results.json'
        previous = json.loads(history.read_text(encoding='utf-8')) if history.exists() else {'results':[]}
        accumulated = {r['provider_match_id']:r for r in previous['results']}
        for row in matched:
            prior = accumulated.get(row['provider_match_id'],{})
            if row['neutral'] is None:
                row['neutral'] = prior.get('neutral')
            if row['neutral'] is not None:
                accumulated[row['provider_match_id']] = {**prior,**row}
        atomic_json(history,{'schema_version':1,'observed_at':manifest['sources'][0]['observed_at'],
            'capture':str(capture),'results':list(accumulated.values())})
        atomic_json(PROCESSED_DATA_DIR/'nations_league_updates'/('manual_'+uuid4().hex+'.json'),report)
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    main()
