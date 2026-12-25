"""Persisted daily/market scheduling for an always-on pipeline host."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import signal
import sys
import threading
import time

from scripts.run_pipeline import BASE, RUNS, AlreadyRunning, atomic_json, pipeline_lock, run


class Shutdown(BaseException):
    """Unwind the existing runner so its active child process is stopped."""


def due_job(state: dict, now: float, intervals: dict[str, int]) -> str | None:
    for job in intervals:
        if now >= state.get(job, {}).get('next_run_at', 0):
            return job
    return None


def record_attempt(state: dict, job: str, code: int, now: float,
                   interval: int, retry: int) -> None:
    previous = state.get(job, {})
    state[job] = {
        'last_attempt_at': now,
        'last_success_at': now if code == 0 else previous.get('last_success_at'),
        'exit_code': code,
        'next_run_at': now + (interval if code == 0 else retry),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--daily-seconds', type=int, default=86400)
    parser.add_argument('--market-seconds', type=int, default=600)
    parser.add_argument('--retry-seconds', type=int, default=900)
    parser.add_argument('--paid-odds', action='store_true',
                        help='Enable the paid Odds API collectors; default uses public sources')
    parser.add_argument('--once', action='store_true', help='Run at most one due job')
    args = parser.parse_args()
    if min(args.daily_seconds, args.market_seconds, args.retry_seconds) < 60:
        parser.error('Intervals must be at least 60 seconds')
    intervals = {'daily': args.daily_seconds, 'markets': args.market_seconds}
    state_path = RUNS / 'cloud-schedule.json'
    stop = threading.Event()

    def shutdown(*_: object) -> None:
        stop.set()
        raise Shutdown()

    for name in ('SIGINT', 'SIGTERM'):
        signal.signal(getattr(signal, name), shutdown)
    try:
        # A second scheduler on this host must not create a second schedule.
        with pipeline_lock(RUNS / 'cloud-scheduler.lock'):
            state = json.loads(state_path.read_text()) if state_path.exists() else {}
            while not stop.is_set():
                job = due_job(state, time.time(), intervals)
                if job is None:
                    if args.once:
                        return 0
                    stop.wait(30)
                    continue
                try:
                    with pipeline_lock(RUNS / 'pipeline.lock'):
                        code = run(job, RUNS, Path(sys.executable),
                                   public_only=job == 'daily' and not args.paid_odds,
                                   progress_mode='off')
                except AlreadyRunning:
                    code = 75
                record_attempt(state, job, code, time.time(), intervals[job], args.retry_seconds)
                atomic_json(state_path, state)
                print(json.dumps({'at': datetime.now(timezone.utc).isoformat(),
                                  'job': job, **state[job]}), flush=True)
                if args.once:
                    return code
    except Shutdown:
        return 0
    except AlreadyRunning:
        print('Another cloud scheduler is running.', file=sys.stderr)
        return 75
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
