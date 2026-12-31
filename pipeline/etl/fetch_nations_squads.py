"""Official UEFA season squad snapshots; never treated as confirmed match XIs."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import urljoin

from etl.nations_league import selector, team, text
from etl.scrapling_transport import ScraplingTransport

INDEX = 'https://www.uefa.com/uefanationsleague/teams/'


def parse_squad(html: str, url: str, observed_at: str) -> dict:
    page = selector(html)
    heading = text(page,'h1')
    match = re.fullmatch(r'(.+?)\s+UEFA Nations League (20\d{2})',heading)
    if not match:
        raise ValueError('Missing official team and season identity')
    players = {}
    for table in page.css('pk-table.table--squadlist'):
        roles = table.xpath('preceding-sibling::h2[1]')
        role = roles[0].get_all_text().strip() if roles else ''
        if role not in {'Goalkeepers','Defenders','Midfielders','Forwards'}:
            continue
        for row in table.css('pk-table-row.row--squadlist'):
            links = row.css('a[title]')
            if len(links) != 1:
                raise ValueError('Unexpected official squad player row')
            link = links[0]
            identifier = re.search(r'/players/(\d+)--',link.attrib.get('href',''))
            if not identifier:
                raise ValueError('Missing UEFA player identity')
            player = {'provider_player_id':identifier[1], 'name':link.attrib['title'], 'position':role,
                      'source_url':urljoin(url,link.attrib['href'])}
            for field in ['age','matches','goals']:
                value = text(row,f'pk-table-cell[column-key="{field}"]')
                player['goals_conceded' if field == 'goals' and role == 'Goalkeepers' else field] = int(value) if value.isdigit() else None
            if identifier[1] in players:
                raise ValueError('Duplicate UEFA squad player ID')
            players[identifier[1]] = player
    if len(players) < 11 or not any(p['position']=='Goalkeepers' for p in players.values()):
        raise ValueError('Official squad inventory incomplete')
    return {'team':team(match[1]),'season_end_year':int(match[2]),'competition':'UNL',
            'observed_at':observed_at,'source_url':url,'status':'official_competition_roster',
            'confirmed_match_lineup':False,'players':list(players.values())}


def collect(output: Path) -> dict:
    output.mkdir(parents=True,exist_ok=False)
    http = ScraplingTransport()
    sources = []

    def capture(url: str, filename: str) -> tuple[str,str] | None:
        row = {'url':url,'filename':filename}
        try:
            response = http.get(url,timeout=35)
            row['http_status'] = response.status_code
            response.raise_for_status()
            (output/filename).write_bytes(response.content)
            row.update(status='captured',sha256=hashlib.sha256(response.content).hexdigest(),
                       observed_at=datetime.now(timezone.utc).isoformat())
            return response.text,row['observed_at']
        except Exception as exc:
            row.update(status='unavailable',error=type(exc).__name__)
            return None
        finally:
            sources.append(row)
            print(json.dumps(row),flush=True)
            time.sleep(1)

    index = capture(INDEX,'teams.html')
    if not index:
        raise ValueError('Official team directory unavailable')
    urls = sorted({urljoin(INDEX,href)+'squad/' for href in selector(index[0]).css('a::attr(href)').getall()
                   if re.fullmatch(r'/uefanationsleague/teams/\d+--[a-z-]+/',href)})
    if not 50 <= len(urls) <= 55:
        raise ValueError('Unexpected official Nations League team inventory')
    squads, failures = [], []
    for url in urls:
        identifier = re.search(r'/teams/(\d+)--',url)[1]
        page = capture(url,identifier+'.html')
        if page:
            try:
                squads.append(parse_squad(page[0],url,page[1]))
            except ValueError as exc:
                failures.append({'url':url,'error':str(exc)})
    raw = json.dumps({'squads':squads},indent=2,ensure_ascii=False).encode('utf-8')
    (output/'squads.json').write_bytes(raw)
    report = {'schema_version':1,'competition':'UNL','status':'complete' if len(squads)==len(urls) else 'partial',
              'sources':sources,'teams_discovered':len(urls),'teams_with_rosters':len(squads),
              'players':sum(len(s['players']) for s in squads),'failures':failures,
              'dataset_sha256':hashlib.sha256(raw).hexdigest(),
              'scope':'Official competition roster observed now; not historical call-ups or a confirmed match XI'}
    (output/'manifest.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir',type=Path,default=Path('data/raw/nations_squads')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    args = parser.parse_args()
    report = collect(args.output_dir)
    print(json.dumps({k:v for k,v in report.items() if k != 'sources'},indent=2))
