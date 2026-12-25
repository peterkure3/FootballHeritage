"""Verify browser -> Rust auth -> private API -> CLI using a disposable local DB.

Build the backend test binary first with the compatible toolchain, then run:
py -3 scripts/verify_admin_tasks_http.py --binary PATH
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import parse_dsn
from dotenv import dotenv_values

from verify_auth_http import request, stop

ROOT = Path(__file__).resolve().parents[1]


def port() -> int:
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


def wait_ready(base: str, path: str, process: subprocess.Popen, headers=None) -> None:
    for _ in range(160):
        if process.poll() is not None:
            raise RuntimeError('Verification server exited; inspect .release/admin-tasks logs')
        try:
            if request(base, path, extra_headers=headers)[0] == 200:
                return
        except (OSError, TimeoutError):
            pass
        time.sleep(.25)
    raise RuntimeError('Verification server readiness timed out')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    source = dotenv_values(ROOT / 'pipeline/.env')['DATABASE_URL']
    if parse_dsn(source).get('host') not in {'localhost', '127.0.0.1', '::1'}:
        raise SystemExit('Verification requires a local disposable PostgreSQL database')
    name = 'fh_admin_tasks_test_' + uuid4().hex
    destination = urlunsplit(urlsplit(source)._replace(path='/' + name))
    admin = psycopg2.connect(source)
    admin.autocommit = True
    processes = []
    created = False
    evidence = ROOT / 'stages/03-build/output/admin-task-dry-run.json'
    logs = ROOT / '.release/admin-tasks'
    logs.mkdir(parents=True, exist_ok=True)
    try:
        with admin.cursor() as cursor:
            cursor.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        created = True
        with ExitStack() as cleanup:
            temporary = cleanup.enter_context(TemporaryDirectory(prefix='fh-admin-tasks-'))
            pipeline_port, backend_port = port(), port()
            private_token = secrets.token_hex(32)
            actor_headers = {'X-Internal-Token': private_token, 'X-Admin-Id': str(uuid4())}
            env = {**os.environ, 'APP_ENV': 'development', 'DATABASE_URL': destination,
                   'AUTH_HTTP_FIXTURE_MODE': 'enabled', 'RUN_MIGRATIONS': 'true',
                   'HOST': '127.0.0.1', 'PORT': str(backend_port), 'HTTPS_ENABLED': 'false',
                   'HTTP_WORKERS': '1', 'DB_MAX_CONNECTIONS': '3',
                   'JWT_SECRET': secrets.token_hex(32), 'ENCRYPTION_KEY': secrets.token_hex(16),
                   'RAG_GEMINI_API_KEY': '', 'GEMINI_API_KEY': '', 'AI_PICKS_PROVIDER': 'disabled',
                   'PIPELINE_INTERNAL_TOKEN': private_token,
                   'PIPELINE_API_URL': f'http://127.0.0.1:{pipeline_port}',
                   'ALLOWED_ORIGINS': 'http://127.0.0.1:5187',
                   'LOGIN_RATE_LIMIT_PER_MINUTE': '100', 'REGISTER_RATE_LIMIT_PER_HOUR': '100',
                   'ADMIN_TASK_RUN_ROOT': str(Path(temporary) / 'runs'),
                   'PIPELINE_DATABASE_URL': source, 'BACKEND_DATABASE_URL': destination}
            env.pop('PUBLICATION_STREAM_ID', None)
            pipeline_env = {**env, 'DATABASE_URL': source, 'HERITAGE_DATABASE_URL': destination}
            with (logs / 'pipeline.log').open('w', encoding='utf-8') as pipeline_log, (logs / 'backend.log').open('w', encoding='utf-8') as backend_log:
                processes.append(subprocess.Popen([sys.executable, '-m', 'uvicorn', 'api.main:app', '--host', '127.0.0.1', '--port', str(pipeline_port)],
                    cwd=ROOT / 'pipeline', env=pipeline_env, stdout=pipeline_log, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0))
                cleanup.callback(stop, processes[-1])
                private = f'http://127.0.0.1:{pipeline_port}'
                wait_ready(private, '/api/v1/admin-operations/tasks', processes[-1], actor_headers)
                processes.append(subprocess.Popen([str(binary), '--ignored', '--exact', 'session_tests::serve_http_fixture', '--nocapture'],
                    cwd=temporary, env=env, stdout=backend_log, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0))
                cleanup.callback(stop, processes[-1])
                base = f'http://127.0.0.1:{backend_port}'
                wait_ready(base, '/ready', processes[-1])
                credentials = {'email': 'admin-task-test@example.test', 'password': 'Test-only!' + secrets.token_hex(12),
                               'first_name': 'Task', 'last_name': 'Verifier', 'date_of_birth': '1990-01-01'}
                status, account = request(base, '/api/v1/auth/register', method='POST', data=credentials)
                assert status == 201, ('Registration', status)
                token, user = account['token'], account['user']
                paths = ['/api/v1/pipeline/admin-operations/tasks', '/api/v1/pipeline/admin-operations/runs']
                for path in paths:
                    assert request(base, path)[0] == 401
                    assert request(base, path, token=token)[0] == 403
                conn = psycopg2.connect(destination)
                cleanup.callback(conn.close)
                with conn, conn.cursor() as cursor:
                    cursor.execute("UPDATE users SET role='admin' WHERE id=%s", (user['id'],))
                    cursor.execute("SELECT md5(COALESCE(string_agg(to_jsonb(e)::text, ',' ORDER BY id),'')) FROM events e")
                    events_before = cursor.fetchone()[0]
                # Real DB role wins over the old JWT claim, and a spoofed actor is ignored.
                assert request(base, paths[0], token=token, extra_headers={'X-Admin-Id': str(uuid4())})[0] == 200
                user['is_admin'] = True
                browser_env = {**env, 'VITE_API_URL': base, 'ADMIN_TASK_TEST_TOKEN': token,
                               'ADMIN_TASK_TEST_USER': json.dumps(user)}
                result = subprocess.run(['cmd', '/c', 'npx', 'playwright', 'test', 'admin-tasks-live.spec.js', '--project=chromium', '--workers=1', '--reporter=line'],
                    cwd=ROOT / 'frontend', env=browser_env, timeout=240)
                assert result.returncode == 0, 'Admin-panel dry run failed'
                code, history = request(base, paths[1], token=token)
                assert code == 200 and len(history['runs']) == 6
                assert all(run['status'] == 'succeeded' and run['dry_run'] and run['requested_by'] == user['id'] for run in history['runs'])
                with conn, conn.cursor() as cursor:
                    cursor.execute("SELECT md5(COALESCE(string_agg(to_jsonb(e)::text, ',' ORDER BY id),'')) FROM events e")
                    assert cursor.fetchone()[0] == events_before, 'Dry run changed backend events'
                    cursor.execute("UPDATE users SET role='user' WHERE id=%s", (user['id'],))
                assert request(base, paths[1], token=token)[0] == 403, 'Revoked admin retained task access'
                conn.close()
                evidence.write_text(json.dumps({'result': 'passed', 'path': 'admin panel -> Rust -> private Python API -> CLI worker',
                    'checks': ['unauthenticated denied', 'non-admin denied', 'current database role enforced',
                               'six browser dry runs succeeded', 'no backend event writes', 'history survives page reload',
                               'desktop and mobile checked', 'revoked admin denied'], 'runs': history['runs']}, indent=2), encoding='utf-8')
                print('PASS: six admin-panel dry runs, real auth and CLI workers, zero backend event writes')
                for process in reversed(processes):
                    stop(process)
        return 0
    finally:
        for process in reversed(processes):
            stop(process)
        if created:
            # This exact random database is created above by this verification only.
            assert name.startswith('fh_admin_tasks_test_') and len(name) == 52
            with admin.cursor() as cursor:
                cursor.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))
        admin.close()


if __name__ == '__main__':
    raise SystemExit(main())
