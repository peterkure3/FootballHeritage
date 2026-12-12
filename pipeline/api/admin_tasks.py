"""Fixed operational tasks; no caller-controlled commands, arguments or paths."""
import hmac
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictBool

from scripts.run_pipeline import BASE, AlreadyRunning, atomic_json, pipeline_lock, plan

ROOT = Path(os.getenv('ADMIN_TASK_RUN_ROOT', str(BASE / 'logs' / 'admin_tasks')))
TASKS = {
    'daily': ('Daily refresh and backend sync', 'Fetch fixtures, update forecasts and sync backend events.'),
    'daily-local': ('Daily pipeline refresh', 'Refresh pipeline data and forecasts without backend sync.'),
    'markets': ('Collect markets', 'Refresh regional prices and export the market report.'),
    'weekly': ('Train model candidates', 'Train football candidates. Does not promote or replace active models.'),
    'report': ('Export market report', 'Export the current market evidence.'),
    'backend-sync': ('Sync backend events', 'Synchronize pipeline fixtures and odds into the backend database.'),
}


def trusted_admin(request: Request) -> str:
    # Unlike public development feeds, operations always require the private token.
    token = os.getenv('PIPELINE_INTERNAL_TOKEN', '')
    if len(token) < 32 or not hmac.compare_digest(token, request.headers.get('x-internal-token', '')):
        raise HTTPException(403, 'Private admin gateway required')
    try:
        return str(UUID(request.headers.get('x-admin-id', '')))
    except ValueError:
        raise HTTPException(403, 'Verified administrator identity required')


router = APIRouter(prefix='/admin-operations', tags=['admin operations'])


class TaskRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    task: str
    request_id: UUID
    dry_run: StrictBool = True


def task_steps(task: str) -> list[dict]:
    if task == 'backend-sync':
        return [{'name': 'backend_sync', 'module': 'sync_to_backend', 'needs': []}]
    return [{'name': step.name, 'module': step.module, 'needs': list(step.needs)}
            for step in plan(task, ROOT / 'preview')]


def read_run(run_id: str) -> dict:
    from datetime import datetime
    import json
    try:
        identifier = str(UUID(run_id))
        record = json.loads((ROOT / f'{identifier}.json').read_text(encoding='utf-8'))
        if record['status'] in {'queued', 'running'}:
            heartbeat = ROOT / f'{identifier}.heartbeat'
            updated = heartbeat.stat().st_mtime if heartbeat.exists() else datetime.fromisoformat(record['created_at']).timestamp()
            if time.time() - updated > 120:
                record.update(status='indeterminate', message='Worker stopped reporting. Check host logs before retrying; the task may have partially completed.')
        return record
    except (ValueError, OSError):
        raise HTTPException(404, 'Run not found')


@router.get('/tasks')
def catalog(actor: str = Depends(trusted_admin)) -> dict:
    return {'tasks': [{'id': key, 'label': value[0], 'description': value[1],
                       'steps': task_steps(key)} for key, value in TASKS.items()]}


@router.get('/runs')
def history(actor: str = Depends(trusted_admin)) -> dict:
    paths = sorted(ROOT.glob('*.json'), key=lambda path: path.stat().st_mtime, reverse=True)[:20]
    return {'runs': [read_run(path.stem) for path in paths]}


@router.get('/runs/{run_id}')
def status(run_id: UUID, actor: str = Depends(trusted_admin)) -> dict:
    return read_run(str(run_id))


@router.post('/runs', status_code=202)
def submit(body: TaskRequest, actor: str = Depends(trusted_admin)) -> dict:
    from datetime import datetime, timezone
    if body.task not in TASKS:
        raise HTTPException(422, 'Unknown operational task')
    ROOT.mkdir(parents=True, exist_ok=True)
    run_id = str(body.request_id)
    path = ROOT / f'{run_id}.json'
    try:
        with pipeline_lock(ROOT / 'submission.lock'):
            if path.exists():
                previous = read_run(run_id)
                if (previous['task'], previous['dry_run'], previous['requested_by']) != (body.task, body.dry_run, actor):
                    raise HTTPException(409, 'Request ID already belongs to another operation')
                return previous
            record = {'id': run_id, 'task': body.task, 'dry_run': body.dry_run,
                      'requested_by': actor, 'status': 'queued', 'steps': task_steps(body.task),
                      'created_at': datetime.now(timezone.utc).isoformat()}
            atomic_json(path, record)
            try:
                subprocess.Popen([sys.executable, '-m', 'scripts.admin_task_worker', run_id],
                                 cwd=BASE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=os.name != 'nt',
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            except OSError:
                record.update(status='failed', message='Unable to start task worker')
                atomic_json(path, record)
                raise HTTPException(503, 'Unable to start task worker')
            return record
    except AlreadyRunning:
        raise HTTPException(409, 'Another submission is being processed. Retry shortly.')
