"""Small, bounded, loopback-only HTTP baseline; no production load generation."""
from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: object, fp: object, code: int, msg: str,
                         headers: object, newurl: str) -> None:
        return None


def percentile(values: list[float], percent: float) -> float:
    return sorted(values)[max(0, math.ceil(percent * len(values)) - 1)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', default='http://127.0.0.1:8888')
    parser.add_argument('--path', default='/health')
    parser.add_argument('--requests', type=int, default=20)
    parser.add_argument('--concurrency', type=int, default=1)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    parsed = urlparse(args.base)
    if parsed.hostname not in {'localhost', '127.0.0.1', '::1'} or parsed.scheme != 'http':
        parser.error('Only loopback HTTP servers are allowed')
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {'', '/'}:
        parser.error('Supply only a loopback HTTP origin without credentials')
    if not 1 <= args.requests <= 100 or not 1 <= args.concurrency <= 4:
        parser.error('Use 1–100 requests and 1–4 workers')
    if not args.path.startswith('/') or args.path.startswith('//') or '?' in args.path:
        parser.error('Supply a local absolute path without query values')

    opener = build_opener(NoRedirect)

    def request(_: int) -> dict:
        start = time.perf_counter()
        try:
            try:
                response = opener.open(args.base.rstrip('/') + args.path, timeout=10)
            except HTTPError as error:
                response = error
            with response:
                size = len(response.read())
                return {'ms': (time.perf_counter() - start) * 1000, 'status': response.code,
                        'bytes': size, 'source': response.headers.get('X-Data-Source'),
                        'cache': response.headers.get('Cache-Control')}
        except (URLError, TimeoutError, OSError):
            return {'ms': (time.perf_counter() - start) * 1000, 'status': 0, 'bytes': 0}

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        rows = list(pool.map(request, range(args.requests)))
    elapsed = time.perf_counter() - started
    times = [row['ms'] for row in rows]
    result = {'requests': len(rows), 'concurrency': args.concurrency, 'seconds': elapsed,
              'rps': len(rows) / elapsed, 'p50_ms': statistics.median(times),
              'p95_ms': percentile(times, .95), 'p99_ms': percentile(times, .99),
              'errors': sum(not 200 <= row['status'] < 300 for row in rows),
              'samples': rows, 'cold_start': 'Not measured', 'cpu': 'Not measured',
              'peak_rss': 'Not measured', 'database_connections': 'Not measured'}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in result.items() if key != 'samples'}))
    if result['errors']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
