"""Cloud scheduling must survive restarts without hiding failed refreshes."""
import http.client
import json
import os
from pathlib import Path
import signal
import tempfile
import threading
import unittest
from unittest.mock import patch

from scraping_runtime import scraping_python
from scripts import cloud_worker as worker
from sync import gateway, scheduler


class CloudScheduleTests(unittest.TestCase):
    def test_first_boot_and_restart_order(self):
        intervals = {'daily': 86400, 'markets': 600}
        state = {}
        self.assertEqual(worker.due_job(state, 100, intervals), 'daily')
        worker.record_attempt(state, 'daily', 0, 100, 86400, 900)
        self.assertEqual(worker.due_job(state, 101, intervals), 'markets')
        worker.record_attempt(state, 'markets', 0, 101, 600, 900)
        restored = json.loads(json.dumps(state))
        self.assertIsNone(worker.due_job(restored, 102, intervals))
        self.assertEqual(worker.due_job(restored, 701, intervals), 'markets')
        self.assertEqual(worker.due_job(restored, 86500, intervals), 'daily')

    def test_failed_and_busy_jobs_retry_without_claiming_success(self):
        for code in (1, 75):
            state = {}
            worker.record_attempt(state, 'daily', 0, 100, 86400, 900)
            worker.record_attempt(state, 'daily', code, 200, 86400, 900)
            self.assertEqual(state['daily']['last_success_at'], 100)
            self.assertEqual(state['daily']['next_run_at'], 1100)
            self.assertEqual(state['daily']['exit_code'], code)

    def test_once_persists_and_restart_does_not_repeat_daily(self):
        handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            with tempfile.TemporaryDirectory() as directory:
                with patch.object(worker, 'RUNS', Path(directory)), \
                     patch.object(worker, 'run', return_value=0) as run, \
                     patch('sys.argv', ['cloud_worker', '--once']):
                    self.assertEqual(worker.main(), 0)
                    self.assertEqual(run.call_args.args[0], 'daily')
                    self.assertTrue(run.call_args.kwargs['public_only'])
                    self.assertEqual(worker.main(), 0)
                    self.assertEqual(run.call_args.args[0], 'markets')
                    self.assertEqual(worker.main(), 0)
                    self.assertEqual(run.call_count, 2)
                    self.assertTrue((Path(directory) / 'cloud-schedule.json').is_file())
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)

    def test_scraping_interpreter_override_and_native_default(self):
        with patch.dict(os.environ, {'FH_SCRAPING_PYTHON': '/opt/scraping/bin/python'}):
            self.assertEqual(scraping_python(), Path('/opt/scraping/bin/python'))
        with patch.dict(os.environ):
            os.environ.pop('FH_SCRAPING_PYTHON', None)
            suffix = Path('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
            self.assertEqual(scraping_python(), worker.BASE / '.venv-scrapling' / suffix)

    def test_publisher_accepts_injected_environment_without_a_file(self):
        with patch.dict(os.environ, {'SYNC_LOCAL_DATABASE_URL': 'source',
                                     'SYNC_NEON_DATABASE_URL': 'destination',
                                     'SYNC_MODEL_VERSION': '2.0.0'}), \
             patch('sys.argv', ['publisher', '--once']), \
             patch.object(scheduler, 'connect') as connect, \
             patch.object(scheduler, 'project', return_value={'processed': 0}), \
             patch.object(scheduler, 'run_batch', return_value={'outcome': 'idle'}), \
             patch.object(scheduler.signal, 'signal'):
            connect.return_value.cursor.return_value.__enter__.return_value.fetchone.return_value = (True,)
            self.assertEqual(scheduler.main(), 0)

    def test_gateway_accepts_injected_environment_without_a_file(self):
        with patch.dict(os.environ, {'SYNC_NEON_DATABASE_URL': 'destination',
                                     'SYNC_GATEWAY_STREAM_ID': '00000000-0000-0000-0000-000000000001'}), \
             patch('sys.argv', ['gateway', '--once']), \
             patch.object(gateway, 'connect'), \
             patch.object(gateway, 'prewarm'), \
             patch.object(gateway, 'run_one', return_value={'gateway': 'idle'}), \
             patch.object(gateway.signal, 'signal'):
            self.assertEqual(gateway.main(), 0)


class WakeTests(unittest.TestCase):
    def test_only_authenticated_wake_requests_are_accepted(self):
        wake, token = threading.Event(), 'w' * 32
        server = gateway.listen_for_wake(wake, token, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def post(path, supplied):
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
            try:
                connection.request('POST', path, headers={'Authorization': 'Bearer ' + supplied})
                return connection.getresponse().status
            finally:
                connection.close()

        self.assertEqual(post('/wake', 'wrong'), 404)
        self.assertEqual(post('/other', token), 404)
        self.assertFalse(wake.is_set())
        self.assertEqual(post('/wake', token), 204)
        self.assertTrue(wake.is_set())

    def test_short_wake_token_is_rejected(self):
        with self.assertRaises(ValueError):
            gateway.listen_for_wake(threading.Event(), 'short', 0)


if __name__ == '__main__':
    unittest.main()
