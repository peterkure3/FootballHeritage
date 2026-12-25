"""Compare publication SQL round trips on disposable loopback PostgreSQL schemas."""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'pipeline'))
sys.path.insert(0, str(ROOT / 'pipeline/tests'))


def main() -> None:
    from dotenv import dotenv_values
    from psycopg2.extensions import parse_dsn
    from psycopg2.extras import RealDictCursor
    from sync.worker import deliver
    from test_publication_sync import CursorProxy, DatabaseTests

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-ref', default='7f23879')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not args.baseline_ref.isalnum():
        parser.error('Use a commit SHA')
    dsn = os.getenv('PUBLICATION_TEST_DATABASE_URL') or dotenv_values(ROOT / 'pipeline/.env').get('DATABASE_URL')
    if not dsn or parse_dsn(dsn).get('host') not in {'localhost', '127.0.0.1', '::1'}:
        parser.error('A loopback PUBLICATION_TEST_DATABASE_URL is required')
    os.environ['PUBLICATION_TEST_DATABASE_URL'] = dsn
    module = ModuleType('sync._benchmark_baseline')
    module.__package__ = 'sync'
    baseline = subprocess.check_output(['git', 'show', f'{args.baseline_ref}:pipeline/sync/worker.py'], cwd=ROOT, text=True)
    # Only trusted code from the explicitly selected local repository commit.
    exec(compile(baseline, '<committed-sync-baseline>', 'exec'), module.__dict__)  # noqa: S102
    results = {}
    for label, publisher in [('before', module.deliver), ('after', deliver)]:
        samples = []
        for _ in range(3):
            case = DatabaseTests()
            try:
                case.setUp()
                for index in range(100):
                    case.publish(key=f'fixture:{index}')
                with case.local, case.local.cursor(cursor_factory=RealDictCursor) as cursor:
                    cursor.execute('SELECT * FROM fh_sync.outbox ORDER BY id')
                    events = [dict(row) for row in cursor.fetchall()]
                queries = []
                execute = CursorProxy.execute

                def counted(cursor, statement, params=None, _queries=queries, _execute=execute):
                    _queries.append(1)
                    return _execute(cursor, statement, params)

                start = time.perf_counter()
                with patch.object(CursorProxy, 'execute', counted):
                    publisher(case.remote, events)
                elapsed = time.perf_counter() - start
                assert case.scalar(case.remote, 'SELECT count(*) FROM published.records') == 100
                assert case.scalar(case.remote, 'SELECT count(*) FROM published.receipts') == 100
                samples.append({'seconds': elapsed, 'sql_calls': len(queries)})
            finally:
                case.doCleanups()
        results[label] = {'samples': samples, 'median_seconds': statistics.median(row['seconds'] for row in samples)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, indent=2), encoding='utf-8')
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
