"""Bounded, policy-aware Scrapling collection of UEFA Nations League sources."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time
from urllib.parse import urljoin, urlsplit

from etl.nations_league import oddalerts, oddsportal, player_context, selector
from etl.scrapling_transport import ScraplingTransport

ODDALERTS = 'https://www.oddalerts.com/leagues/europe/uefa-nations-league'
ODDSPORTAL = 'https://www.oddsportal.com/football/europe/uefa-nations-league/'
FOOTYSTATS = 'https://footystats.org/international/uefa-nations-league/odds'


def collect(output: Path, browser: bool = False, max_details: int = 30) -> dict:
    output.mkdir(parents=True, exist_ok=False)
    http = ScraplingTransport()
    report = {'schema_version': 1, 'competition': 'UNL', 'sources': [],
              'events': [], 'odds': [], 'player_context': []}

    def capture(url: str, name: str) -> tuple[str, str] | None:
        row = {'url': url, 'filename': name + '.html',
               'observed_at': datetime.now(timezone.utc).isoformat()}
        try:
            response = http.get(url, timeout=35)
            row['http_status'] = response.status_code
            content = response.content
            if response.status_code == 403 and browser:
                from scrapling.fetchers import StealthyFetcher
                # The HTTP transport checked the same URL's robots policy first.
                page = StealthyFetcher.fetch(url, headless=True, solve_cloudflare=False,
                                            timeout=45000, wait=3000)
                row['browser_status'] = page.status
                if page.status != 200:
                    raise ValueError('Browser fetch did not return HTTP 200')
                content = page.body
            else:
                response.raise_for_status()
            row['observed_at'] = datetime.now(timezone.utc).isoformat()
            (output / row['filename']).write_bytes(content)
            row.update(status='captured', sha256=hashlib.sha256(content).hexdigest())
            return content.decode('utf-8'), row['observed_at']
        except Exception as exc:
            row.update(status='unavailable', error=type(exc).__name__, detail=str(exc)[:400])
            return None
        finally:
            report['sources'].append(row)
            (output / 'manifest.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
            print(json.dumps(row), flush=True)
            time.sleep(1)

    first = capture(ODDALERTS + '/fixtures', 'oddalerts_current')
    seasons = []
    if first:
        parsed = oddalerts(first[0], ODDALERTS+'/fixtures', first[1])
        report['events'].extend(parsed['events'])
        report['odds'].extend(parsed['odds'])
        seasons = [u for u in parsed['seasons'] if u != ODDALERTS+'/fixtures']
    for index, url in enumerate(dict.fromkeys(seasons)):
        result = capture(url, f'oddalerts_season_{index}')
        if result:
            parsed = oddalerts(result[0], url, result[1])
            report['events'].extend(parsed['events'])
            report['odds'].extend(parsed['odds'])

    # Follow actual public season links, with a hard cap and same-origin/path guard.
    queue = [ODDSPORTAL, ODDSPORTAL+'results/']
    visited = set()
    while queue and len(visited) < 12:
        url = queue.pop(0)
        if url in visited:
            continue
        visited.add(url)
        result = capture(url, f'oddsportal_{len(visited)}')
        if not result:
            continue
        parsed = oddsportal(result[0], url, result[1])
        report['events'].extend(parsed['events'])
        report['odds'].extend(parsed['odds'])
        if parsed['pagination']:
            report.setdefault('archive_pagination', []).append({'page_url': url, **parsed['pagination']})
        for link in selector(result[0]).css('a::attr(href)').getall():
            target = urljoin(url, link)
            path = urlsplit(target)
            if path.netloc == 'www.oddsportal.com' and path.path.startswith('/football/europe/uefa-nations-league-') and path.path.endswith('/results/'):
                if target not in visited and target not in queue:
                    queue.append(target)

    footy = capture(FOOTYSTATS, 'footystats')
    report['footystats_status'] = 'captured_requires_verified_parser' if footy else 'unavailable'
    details = sorted({r['source_url'] for r in report['events'] if r['data_source'].startswith('oddalerts')
                      and r['status'] == 'SCHEDULED' and datetime.fromisoformat(r['date']) > datetime.now(timezone.utc)})
    for index, url in enumerate(details[:max_details]):
        result = capture(url, f'player_context_{index}')
        if result:
            report['player_context'].append(player_context(result[0], url, result[1]))
    report['coverage'] = {
        'event_observations': len(report['events']), 'odds_observations': len(report['odds']),
        'detail_pages': len(report['player_context']), 'confirmed_squads': 0,
        'historical_odds_timing': 'archive prices have no verified pre-match timestamp; exclude from ROI and features',
        'archive_scope': 'OddAlerts starting-year group phase; OddsPortal public first archive pages only',
        'squads': 'Partial player context only; verified national call-up lists still required',
    }
    data = json.dumps({k:report[k] for k in ['events','odds','player_context']}, indent=2, ensure_ascii=False).encode('utf-8')
    (output/'dataset.json').write_bytes(data)
    report['dataset_sha256'] = hashlib.sha256(data).hexdigest()
    report['status'] = 'complete'
    for key in ['events','odds','player_context']:
        report.pop(key)
    (output/'manifest.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    return report


def replay(source: Path, output: Path) -> dict:
    """Reparse frozen captures after parser fixes without another network request."""
    report = json.loads((source/'manifest.json').read_text(encoding='utf-8'))
    if report.get('competition') != 'UNL' or report.get('status') != 'complete':
        raise ValueError('Only completed Nations League captures can be replayed')
    output.mkdir(parents=True,exist_ok=False)
    data = {'events':[],'odds':[],'player_context':[]}
    for row in report['sources']:
        if row['status'] != 'captured':
            continue
        raw = (source/row['filename']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != row['sha256']:
            raise ValueError('Frozen source checksum mismatch')
        (output/row['filename']).write_bytes(raw)
        url = row['url']
        if url.startswith(ODDALERTS):
            parsed = oddalerts(raw.decode('utf-8'),url,row['observed_at'])
        elif url.startswith(ODDSPORTAL):
            parsed = oddsportal(raw.decode('utf-8'),url,row['observed_at'])
        elif url.startswith('https://www.oddalerts.com/livescores/'):
            data['player_context'].append(player_context(raw.decode('utf-8'),url,row['observed_at']))
            continue
        else:
            continue
        data['events'].extend(parsed['events'])
        data['odds'].extend(parsed['odds'])
    raw = json.dumps(data,indent=2,ensure_ascii=False).encode('utf-8')
    (output/'dataset.json').write_bytes(raw)
    report.update(derived_from=str(source),dataset_sha256=hashlib.sha256(raw).hexdigest())
    report['coverage'].update(event_observations=len(data['events']),odds_observations=len(data['odds']))
    (output/'manifest.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=Path('data/raw/nations_league')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    parser.add_argument('--browser', action='store_true')
    parser.add_argument('--max-details', type=int, default=30)
    parser.add_argument('--replay', type=Path, help='Reparse a completed frozen capture without network access')
    args = parser.parse_args()
    if not 0 <= args.max_details <= 100:
        parser.error('--max-details must be 0..100')
    result = replay(args.replay,args.output_dir) if args.replay else collect(args.output_dir,args.browser,args.max_details)
    print(json.dumps(result,indent=2))


if __name__ == '__main__':
    main()
