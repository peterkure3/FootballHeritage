"""Operational command boundary, replay, locking and real dry-run execution."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import admin_tasks as tasks
from scripts import admin_task_worker as worker
from scripts.run_pipeline import BASE, pipeline_lock


class AdminTaskTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.patch = patch.object(tasks, 'ROOT', self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.env = patch.dict(os.environ, {'PIPELINE_INTERNAL_TOKEN': 'test-private-token-at-least-32-characters'})
        self.env.start()
        self.addCleanup(self.env.stop)
        app = FastAPI()
        app.include_router(tasks.router)
        self.client = TestClient(app)
        self.headers = {'X-Internal-Token': os.environ['PIPELINE_INTERNAL_TOKEN'], 'X-Admin-Id': str(uuid4())}

    def submit(self, task='daily', **extra):
        return self.client.post('/admin-operations/runs', headers=self.headers,
                                json={'task': task, 'request_id': str(uuid4()), **extra})

    def test_private_access_required_even_without_global_middleware(self):
        for path in ['/admin-operations/tasks', '/admin-operations/runs']:
            self.assertEqual(self.client.get(path).status_code, 403)
            self.assertEqual(self.client.get(path, headers={'X-Internal-Token': self.headers['X-Internal-Token']}).status_code, 403)
        self.assertEqual(self.client.post('/admin-operations/runs', json={'task': 'daily', 'request_id': str(uuid4())}).status_code, 403)

    def test_unknown_tasks_and_extra_shell_parameters_never_spawn(self):
        with patch.object(tasks.subprocess, 'Popen') as spawn:
            self.assertEqual(self.submit('daily; echo private').status_code, 422)
            self.assertEqual(self.submit(command='echo private').status_code, 422)
            self.assertEqual(self.submit(dry_run='false').status_code, 422)
            spawn.assert_not_called()

    def test_dry_run_default_replay_and_conflicting_request_id(self):
        with patch.object(tasks.subprocess, 'Popen') as spawn:
            response = self.submit()
            self.assertEqual(response.status_code, 202)
            record = response.json()
            self.assertTrue(record['dry_run'])
            request = {'task': 'daily', 'request_id': record['id']}
            self.assertEqual(self.client.post('/admin-operations/runs', headers=self.headers, json=request).json(), record)
            request['dry_run'] = False
            self.assertEqual(self.client.post('/admin-operations/runs', headers=self.headers, json=request).status_code, 409)
            self.assertEqual(spawn.call_count, 1)

    def test_real_cli_dry_runs_have_no_pipeline_data_writes(self):
        for task in TASK_NAMES:
            with self.subTest(task=task), patch.object(tasks.subprocess, 'Popen'):
                record = self.submit(task).json()
            # Popen must be real inside the worker: execute the actual CLI subprocess.
            worker.run(record['id'])
            result = tasks.read_run(record['id'])
            self.assertEqual(result['status'], 'succeeded', result)
            self.assertEqual(result['exit_code'], 0)
            self.assertNotIn(str(BASE), json.dumps(result))

    def test_active_terminal_job_blocks_admin_run(self):
        with patch.object(tasks.subprocess, 'Popen'):
            record = self.submit('report').json()
        with pipeline_lock(BASE / 'logs/automation/pipeline.lock'):
            worker.run(record['id'])
        self.assertEqual(tasks.read_run(record['id'])['status'], 'blocked')

    def test_worker_failure_is_recorded_without_private_error(self):
        with patch.object(tasks.subprocess, 'Popen', side_effect=OSError('private password')):
            self.assertEqual(self.submit().status_code, 503)
        record = json.loads(next(self.root.glob('*.json')).read_text())
        self.assertEqual(record['status'], 'failed')
        self.assertNotIn('password', json.dumps(record))

    def test_stopped_worker_is_indeterminate_and_never_reported_successful(self):
        with patch.object(tasks.subprocess, 'Popen'):
            record = self.submit().json()
        with patch.object(tasks.time, 'time', return_value=tasks.time.time() + 121):
            self.assertEqual(tasks.read_run(record['id'])['status'], 'indeterminate')

    def test_execute_mode_uses_existing_runner_and_records_failure(self):
        with patch.object(tasks.subprocess, 'Popen'):
            record = self.submit('markets', dry_run=False).json()
        with patch('scripts.run_pipeline.run', return_value=1) as runner:
            worker.run(record['id'])
        self.assertEqual(runner.call_args.args[0], 'markets')
        self.assertEqual(tasks.read_run(record['id'])['status'], 'failed')


class DurableAdminTaskTests(unittest.IsolatedAsyncioTestCase):
    async def test_isolated_dispatch_requires_verified_actor_and_private_token(self):
        from sync.gateway_execute import dispatch
        app = FastAPI()
        app.include_router(tasks.router, prefix='/api/v1')
        envelope = {'method': 'GET', 'path': 'admin-operations/tasks', 'query': [], 'body': None}
        with patch.dict(os.environ, {'PIPELINE_INTERNAL_TOKEN': 'test-private-token-at-least-32-characters'}):
            response = await dispatch(envelope, app)
            self.assertEqual(response['status'], 403)
            response = await dispatch({**envelope, 'admin_id': str(uuid4())}, app)
            self.assertEqual(response['status'], 200)
            self.assertEqual(len(response['body']['tasks']), 6)


TASK_NAMES = ['daily', 'daily-local', 'markets', 'weekly', 'report']

if __name__ == '__main__':
    unittest.main()
