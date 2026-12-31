"""Safe monitor demonstration: mocked work only; no child jobs, APIs or databases."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

from cli_progress import ProgressReporter
from scripts import run_pipeline


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plain', action='store_true')
    parser.add_argument('--delay', type=float, default=.05)
    parser.add_argument('--job', choices=['daily', 'weekly'], default='daily')
    parser.add_argument('--fail', choices=(*run_pipeline.DAILY_TASKS, *run_pipeline.WEEKLY_TASKS))
    args = parser.parse_args()
    if not 0 <= args.delay <= 1:
        parser.error('--delay must be 0..1 seconds')
    tasks = run_pipeline.WEEKLY_TASKS if args.job == 'weekly' else run_pipeline.DAILY_TASKS
    if args.fail and args.fail not in tasks:
        parser.error('--fail must name a task in the selected job')

    def mock_execute(step: run_pipeline.Step, directory: Path, python: Path,
                     progress: ProgressReporter | None = None) -> dict:
        log = directory / f'{step.name}.log'
        log.write_text('Mock task: no business logic executed.\n', encoding='utf-8')
        for count in range(5):
            if progress is not None:
                progress.update(step.name, count, 4, 'mock work units')
            time.sleep(args.delay)
        failed = step.name == args.fail
        return {'name': step.name, 'status': 'failed' if failed else 'succeeded',
                'exit_code': 1 if failed else 0, 'log': str(log)}

    print('DEMONSTRATION: MOCK TASKS ONLY - no API or database access', flush=True)
    with tempfile.TemporaryDirectory() as directory, patch.object(run_pipeline, 'execute', mock_execute):
        return run_pipeline.run(args.job, Path(directory), Path(sys.executable),
                                progress_mode='plain' if args.plain else 'auto')


if __name__ == '__main__':
    raise SystemExit(main())
