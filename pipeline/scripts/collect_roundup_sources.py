"""Freeze permitted Football Analytics public files through Scrapling."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from etl.scrapling_transport import ScraplingTransport

SOURCES = {
    'all.csv': 'https://footballanalytics.pro/data/all.csv',
    'all.json': 'https://footballanalytics.pro/data/all.json',
    'documentation.html': 'https://footballanalytics.pro/en/data',
}


def capture(output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=False)
    transport = ScraplingTransport()
    report = {'transport': 'scrapling', 'sources': {}, 'license': 'CC BY 4.0',
              'attribution': 'Football Analytics — https://footballanalytics.pro/en/data',
              'timing_evidence': 'Probabilities disclosed after settlement; historical pregame storage is a provider assertion.'}
    for name, url in SOURCES.items():
        response = transport.get(url, timeout=40)
        response.raise_for_status()
        (output / name).write_bytes(response.content)
        report['sources'][name] = {'url': url, 'retrieved_at': datetime.now(timezone.utc).isoformat(),
                                  'sha256': hashlib.sha256(response.content).hexdigest(),
                                  'bytes': len(response.content), 'status': response.status_code}
        (output / 'capture.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(capture(args.output), indent=2))
