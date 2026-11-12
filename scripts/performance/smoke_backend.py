"""Isolated local backend lifecycle smoke; never migrates or connects to remote DBs."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

from dotenv import dotenv_values
from psycopg2.extensions import parse_dsn

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    settings = {key: value for key, value in dotenv_values(ROOT / 'backend/.env').items() if value is not None}
    if parse_dsn(settings.get('DATABASE_URL', '')).get('host') not in {'localhost', '127.0.0.1', '::1'}:
        raise SystemExit('Backend smoke requires existing loopback DATABASE_URL')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    environment = {**os.environ, **settings, 'PORT': str(port), 'HOST': '127.0.0.1',
                   'APP_ENV': 'development', 'HTTPS_ENABLED': 'false', 'RUN_MIGRATIONS': 'false',
                   'HTTP_WORKERS': '2', 'DB_MAX_CONNECTIONS': '3', 'DB_MIN_CONNECTIONS': '0',
                   'DISTRIBUTED_RATE_LIMITS': 'false', 'RUST_LOG': 'info'}
    environment.pop('PUBLICATION_STREAM_ID', None)
    executable = ROOT / 'backend/target/release' / ('football-heritage-backend.exe' if os.name == 'nt' else 'football-heritage-backend')
    evidence = ROOT / '.release/performance-smoke.json'
    evidence.parent.mkdir(exist_ok=True)
    with (evidence.parent / 'performance-backend.log').open('w', encoding='utf-8') as log:
        process = subprocess.Popen([str(executable)], cwd=ROOT / 'backend', env=environment,
                                   stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        try:
            start = time.perf_counter()
            base = f'http://127.0.0.1:{port}'
            while True:
                try:
                    with urlopen(base + '/health', timeout=1) as response:
                        assert response.status == 200
                    break
                except OSError:
                    if process.poll() is not None or time.perf_counter() - start > 30:
                        raise RuntimeError('Isolated backend startup failed; inspect private local log') from None
                    time.sleep(.1)
            startup = time.perf_counter() - start
            with urlopen(base + '/ready', timeout=4) as ready:
                assert ready.status == 200
                assert ready.headers.get('Cache-Control') == 'no-store'
                assert ready.headers.get('X-Request-Id')
            origin = settings.get('ALLOWED_ORIGINS', '').split(',')[0]
            if origin:
                request = Request(base + '/api/v1/me/features', method='OPTIONS', headers={
                    'Origin': origin, 'Access-Control-Request-Method': 'GET'})
                with urlopen(request, timeout=5) as response:
                    assert response.headers.get('Access-Control-Allow-Origin') == origin
            command = [sys.executable, str(ROOT / 'scripts/performance/measure.py'), '--base', base,
                       '--output', str(evidence.parent / 'performance-http-after.json')]
            subprocess.run(command, check=True)
            subprocess.run([*command[:-2], '--concurrency', '4', '--requests', '40', '--output',
                            str(evidence.parent / 'performance-http-concurrent.json')], check=True)
            # Windows process counters are snapshots, not peak resource measurements.
            counters = None
            if os.name == 'nt':
                query = f'Get-Process -Id {process.pid} | Select-Object WorkingSet64,CPU | ConvertTo-Json -Compress'
                counters = json.loads(subprocess.check_output(['powershell', '-NoProfile', '-Command', query], text=True))
            result = {'startup_to_health_seconds': startup, 'readiness': 200,
                      'cors_preflight': 'passed' if origin else 'not configured',
                      'process_snapshot': counters, 'peak_memory': 'Not measured',
                      'vercel_cold_start': 'Not measured'}
            evidence.write_text(json.dumps(result, indent=2), encoding='utf-8')
            print(json.dumps(result))
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == '__main__':
    main()
