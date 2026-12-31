"""Run selected DB-backed Rust tests using existing loopback credentials privately."""
import os
import subprocess
from pathlib import Path

from dotenv import dotenv_values
from psycopg2.extensions import parse_dsn

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    url = os.getenv('SESSION_TEST_DATABASE_URL') or dotenv_values(ROOT / 'backend/.env').get('DATABASE_URL')
    if not url or parse_dsn(url).get('host') not in {'localhost', '127.0.0.1', '::1'}:
        raise SystemExit('Loopback SESSION_TEST_DATABASE_URL required')
    environment = {**os.environ, 'SESSION_TEST_DATABASE_URL': url}
    for name in ('shared_counter_is_atomic', 'durable_sessions_survive_independent_instances'):
        result = subprocess.run(['cargo', 'test', '--offline', name, '--', '--ignored', '--nocapture'],
                                cwd=ROOT / 'backend', env=environment, check=False)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
