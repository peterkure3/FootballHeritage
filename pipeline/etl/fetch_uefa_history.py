"""Capture public official match histories, retaining match fields rather than player records."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

from etl.scrapling_transport import ScraplingTransport

COLLECTIONS = [('UNL','2014',[2019,2021,2023,2025],'history'),
               ('EURO','3',[2020,2024],'history'),('WC','17',[2018,2022,2026],'history'),
               ('UNL','2014',[2027],'evaluation_only')]


def retained_match(row: dict) -> dict:
    """Drop player events, referee profiles, birth dates, images and unrelated statistics."""
    result = {key:row.get(key) for key in ['id','seasonYear','status','kickOffTime','fullTimeAt','score','type','competitionPhase']}
    competition = row.get('competition') or {}
    result['competition'] = {key:competition.get(key) for key in ['id','code','age','sex','sportsType','teamCategory','metaData']}
    for side in ['homeTeam','awayTeam']:
        source = row.get(side) or {}
        result[side] = {key:source.get(key) for key in ['id','internationalName','countryCode','teamTypeDetail','typeIsNational','isPlaceHolder']}
    stadium = row.get('stadium') or {}
    result['stadium'] = {'id':stadium.get('id'),'countryCode':stadium.get('countryCode')}
    source = row.get('round') or {}
    result['round'] = {key:source.get(key) for key in ['id','mode','modeDetail','phase','metaData']}
    return result


def collect(output: Path, reuse: Path | None = None, collections: list | None = None) -> dict:
    output.mkdir(parents=True,exist_ok=False)
    http = ScraplingTransport()
    report = {'schema_version':1,'provider':'UEFA public match feed','status':'incomplete',
              'requested_annual_seasons':[f'{y}/{y+1}' for y in range(2018,2026)],
              'completed_nations_editions':['2018/19','2020/21','2022/23','2024/25'],
              'sources':[],'collections':[]}
    prior = json.loads((reuse/'manifest.json').read_text(encoding='utf-8')) if reuse else None
    for code,competition,years,purpose in (collections or COLLECTIONS):
        for year in years:
            offset,seen,count,complete = 0,set(),0,False
            collection = {'competition_id':competition,'label':code,'season_year':year,'purpose':purpose}
            existing = next((c for c in prior['collections'] if c['competition_id']==competition and
                             c['season_year']==year and c['purpose']==purpose and c['pagination_complete'] and c['matches']>0),None) if prior else None
            if existing:
                for source in prior['sources']:
                    if source['competition_id']==competition and source['season_year']==year and source['purpose']==purpose:
                        raw = (reuse/source['filename']).read_bytes()
                        if source['status']!='collected' or hashlib.sha256(raw).hexdigest()!=source['sha256']:
                            raise ValueError('Reusable source checksum mismatch')
                        (output/source['filename']).write_bytes(raw)
                        report['sources'].append({**source,'reused_from':str(reuse)})
                report['collections'].append(existing)
                continue
            for page in range(20):
                url = f'https://match.uefa.com/v5/matches?competitionId={competition}&seasonYear={year}&limit=500&offset={offset}&order=ASC'
                source = {**collection,'url':url,'filename':f'{code}_{year}_{page}.json'}
                try:
                    response = http.get(url,timeout=50)
                    source.update(http_status=response.status_code,observed_at=datetime.now(timezone.utc).isoformat())
                    response.raise_for_status()
                    payload = response.json()
                    if not isinstance(payload,list):
                        raise ValueError('Expected a public match list')
                    if any(str(r.get('competition',{}).get('id'))!=competition or str(r.get('seasonYear'))!=str(year) for r in payload):
                        raise ValueError('Competition or edition identity mismatch')
                    ids = [str(r['id']) for r in payload]
                    if len(set(ids))!=len(ids) or seen.intersection(ids):
                        raise ValueError('Duplicate page IDs; pagination may be ignored')
                    selected = [retained_match(r) for r in payload]
                    raw = json.dumps(selected,ensure_ascii=False,indent=2,allow_nan=False).encode('utf-8')
                    (output/source['filename']).write_bytes(raw)
                    source.update(status='collected',matches=len(payload),sha256=hashlib.sha256(raw).hexdigest(),
                        response_sha256=hashlib.sha256(response.content).hexdigest(),retention='match_fields_only')
                    seen.update(ids)
                    count += len(ids)
                    offset += len(ids)
                    complete = not payload
                except Exception as exc:
                    source.update(status='unavailable',error=type(exc).__name__,detail=str(exc)[:150])
                    report['sources'].append(source)
                    break
                report['sources'].append(source)
                print(json.dumps(source),flush=True)
                (output/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
                time.sleep(1)
                if complete:
                    break
            report['collections'].append({**collection,'matches':count,'pagination_complete':complete and count>0})
    report['status'] = 'complete' if all(c['pagination_complete'] for c in report['collections']) else 'partial'
    (output/'manifest.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir',type=Path,default=Path('data/raw/uefa_history')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    parser.add_argument('--reuse-dir',type=Path)
    parser.add_argument('--nations-season',type=int,help='Collect only this Nations League ending-year edition')
    args = parser.parse_args()
    scope = [('UNL','2014',[args.nations_season],'current')] if args.nations_season else None
    report = collect(args.output_dir,args.reuse_dir,scope)
    print(json.dumps({k:v for k,v in report.items() if k!='sources'},indent=2))
    if report['status'] != 'complete':
        raise SystemExit('UEFA collection incomplete; refusing downstream update')
