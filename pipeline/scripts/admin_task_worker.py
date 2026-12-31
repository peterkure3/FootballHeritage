"""Independent task supervisor, sharing the terminal scheduler's exclusive lock."""
from datetime import datetime, timezone
from contextlib import contextmanager
import json
from pathlib import Path
import sys
import threading
import traceback
from uuid import UUID

from scripts.run_pipeline import BASE, AlreadyRunning, Step, atomic_json, execute, pipeline_lock


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def keepalive(path: Path):
    stopped = threading.Event()
    path.touch()

    def heartbeat() -> None:
        while not stopped.wait(5):
            path.touch()

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join()
        path.unlink(missing_ok=True)


def run(run_id: str) -> None:
    from api.admin_tasks import ROOT, TASKS, read_run
    run_id = str(UUID(run_id))
    record = read_run(run_id)
    if record['task'] not in TASKS or record['status'] != 'queued':
        return
    path = ROOT / f'{run_id}.json'
    directory = ROOT / run_id
    directory.mkdir(exist_ok=True)
    try:
        # Lock covers dry runs too; never race a terminal refresh or training run.
        with keepalive(ROOT / f'{run_id}.heartbeat'), pipeline_lock(BASE / 'logs/automation/pipeline.lock'):
            record.update(status='running', started_at=now())
            atomic_json(path, record)
            if record['task'] == 'backend-sync':
                step = Step('backend_sync', 'sync_to_backend',
                            ('--dry-run',) if record['dry_run'] else (), timeout=1800)
                result = execute(step, directory, Path(sys.executable))
                code = result.get('exit_code', 1)
            elif record['dry_run']:
                # Exercise the actual CLI parser/planner without network or data writes.
                result = execute(Step('preview', 'scripts.run_pipeline',
                                     (record['task'], '--dry-run'), timeout=60),
                                 directory, Path(sys.executable))
                code = result.get('exit_code', 1)
                if code == 0:
                    json.loads((directory / 'preview.log').read_text(encoding='utf-8'))
            else:
                from scripts.run_pipeline import run as run_pipeline
                code = run_pipeline(record['task'], directory, Path(sys.executable), progress_mode='off')
            record.update(status='succeeded' if code == 0 else 'failed', exit_code=code,
                          message=('Dry run completed' if record['dry_run'] else 'Task completed')
                          if code == 0 else 'Task failed. See worker logs on the pipeline host.')
    except AlreadyRunning:
        record.update(status='blocked', message='Another pipeline job holds the lock. Retry after it finishes.')
    except Exception:
        # Raw subprocess/database errors may contain private host paths or credentials.
        with (directory / 'worker.log').open('a', encoding='utf-8') as log:
            traceback.print_exc(file=log)
        record.update(status='failed', message='Task worker failed. See worker logs on the pipeline host.')
    finally:
        record['finished_at'] = now()
        atomic_json(path, record)


if __name__ == '__main__':
    run(sys.argv[1])
