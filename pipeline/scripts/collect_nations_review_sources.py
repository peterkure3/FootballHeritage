"""Freeze official UEFA result articles for independent research review."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from etl.scrapling_transport import ScraplingTransport
from etl.nations_league import selector

SOURCES = {
    '2024': 'https://www.uefa.com/uefanationsleague/news/028a-1a23b4c739a8-07fe752f503f-1000--2024-25-nations-league-all-the-league-phase-fixtures-and-re/',
    '2026': 'https://www.uefa.com/uefanationsleague/news/02a2-1fea18abbcbc-456e846509e7-1000--2026-27-uefa-nations-league-all-the-league-phase-fixtures/',
}


def main() -> None:
    root = Path('data/raw/nations_review')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    root.mkdir(parents=True,exist_ok=False)
    http = ScraplingTransport()
    records = []
    for year,url in SOURCES.items():
        response = http.get(url,timeout=40)
        response.raise_for_status()
        (root/(year+'.html')).write_bytes(response.content)
        page = selector(response.text)
        record = {'year':year,'url':url,'filename':year+'.html','status':response.status_code,
                  'observed_at':datetime.now(timezone.utc).isoformat(),
                  'sha256':hashlib.sha256(response.content).hexdigest()}
        records.append(record)
        print(record,flush=True)
        nodes = [n.get_all_text().strip() for n in page.css('h2,h3,p,a')]
        print([n for n in nodes if 'November' in n or ('England' in n and len(n)<100)][:16],flush=True)
    (root/'manifest.json').write_text(json.dumps({'sources':records},indent=2),encoding='utf-8')
    print(root,flush=True)


if __name__ == '__main__':
    main()
