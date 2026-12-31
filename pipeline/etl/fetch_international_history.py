"""Capture public international-match archives with Scrapling and checksums."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

from etl.scrapling_transport import ScraplingTransport

BASE = 'https://raw.githubusercontent.com/martj42/international_results/master/'


def collect(output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=False)
    http = ScraplingTransport()
    report = {'schema_version': 1, 'repository': 'https://github.com/martj42/international_results',
              'status': 'incomplete', 'sources': []}
    for filename in ['README.md', 'LICENSE', 'results.csv', 'shootouts.csv']:
        row = {'url': BASE+filename, 'filename': filename}
        try:
            response = http.get(row['url'], timeout=45)
            row['http_status'] = response.status_code
            response.raise_for_status()
            row['observed_at'] = datetime.now(timezone.utc).isoformat()
            (output/filename).write_bytes(response.content)
            row.update(status='collected', sha256=hashlib.sha256(response.content).hexdigest(), bytes=len(response.content))
        except Exception as exc:
            row.update(status='unavailable', error=type(exc).__name__)
        report['sources'].append(row)
        (output/'manifest.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(row), flush=True)
        time.sleep(1)
    if all(row['status'] == 'collected' for row in report['sources']):
        report['status'] = 'complete'
    (output/'manifest.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=Path('data/raw/international_history')/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    args = parser.parse_args()
    print(json.dumps(collect(args.output_dir), indent=2))
