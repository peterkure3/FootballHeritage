"""Fresh bounded Scrapling inputs for the frozen Nations League prediction trial."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import urljoin

from etl.fetch_nations_league import ODDALERTS, ODDSPORTAL
from etl.nations_league import oddalerts, oddsportal, selector
from etl.scrapling_transport import ScraplingTransport
from scripts.collect_nations_review_sources import SOURCES


def collect(output: Path) -> dict:
    output.mkdir(parents=True,exist_ok=False)
    http = ScraplingTransport()
    manifest = {'schema_version':1,'competition':'UNL','status':'incomplete','sources':[]}
    data = {'events':[],'odds':[],'player_context':[]}
    official_url,year = SOURCES['2026'],'2026'
    # Discover future editions from actual public links, not guessed article IDs.
    if datetime.now(timezone.utc).year>=2028:
        response = http.get('https://www.uefa.com/uefanationsleague/',timeout=40)
        response.raise_for_status()
        options = []
        for href in selector(response.text).css('a::attr(href)').getall():
            match = re.search(r'--(20\d{2})-\d{2}-(?:uefa-)?nations-league.*all-the-league-phase-fixtures',href)
            if match and int(match[1])<=datetime.now(timezone.utc).year:
                options.append((match[1],urljoin('https://www.uefa.com',href)))
        if not options:
            raise ValueError('Current official results article not discovered')
        year,official_url = max(options)
    sources = [('oddalerts',ODDALERTS+'/fixtures',oddalerts),('oddsportal',ODDSPORTAL,oddsportal),
               ('oddsportal_results',ODDSPORTAL+'results/',oddsportal),('official',official_url,None)]
    for name,url,parser in sources:
        row = {'url':url,'filename':name+'.html'}
        try:
            response = http.get(url,timeout=40)
            row['http_status'] = response.status_code
            response.raise_for_status()
            row.update(observed_at=datetime.now(timezone.utc).isoformat(),
                       sha256=hashlib.sha256(response.content).hexdigest(),status='captured')
            row['headers'] = {key:response.headers[key] for key in response.headers
                              if key.lower() in {'date','age','last-modified','etag'}}
            (output/row['filename']).write_bytes(response.content)
            if parser:
                parsed = parser(response.text,url,row['observed_at'])
                data['events'].extend(parsed['events'])
                data['odds'].extend(parsed['odds'])
            else:
                official = output/'official'
                official.mkdir()
                (official/(year+'.html')).write_bytes(response.content)
                (official/'manifest.json').write_text(json.dumps({'sources':[{**row,'filename':year+'.html','year':year}]},indent=2),encoding='utf-8')
        except Exception as exc:
            row.update(status='unavailable',error=type(exc).__name__,detail=str(exc)[:200])
        manifest['sources'].append(row)
        (output/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
        print(json.dumps(row),flush=True)
        time.sleep(1)
    raw = json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False).encode('utf-8')
    (output/'dataset.json').write_bytes(raw)
    manifest.update(status='complete',dataset_sha256=hashlib.sha256(raw).hexdigest())
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    from etl.fetch_international_history import collect as international_collect
    international_collect(output/'international')
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir',type=Path,required=True)
    args = parser.parse_args()
    collect(args.output_dir)
