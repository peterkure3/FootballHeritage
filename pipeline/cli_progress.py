"""Thread-safe pipeline state, terminal rendering and bounded JSON work reports.

Only the parent runner declares success, after checking the child exit code.
Children may report measured work through an atomic, task-scoped JSON file.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import threading
import time
from typing import Callable, Mapping, TextIO

DAILY_TASKS = (
    'football_fetch', 'football_odds', 'nba_fetch', 'ncaab_fetch', 'form',
    'transform', 'load', 'schema', 'predictions', 'regional', 'backend_sync',
    'snapshot', 'export',
)
WEEKLY_TASKS = ('football_candidate', 'league_candidates')
MONITORED_TASKS = DAILY_TASKS + WEEKLY_TASKS
WEEKLY_COLORS = {'football_candidate': 'green', 'league_candidates': 'cyan'}
TASK_COLORS = dict(zip(DAILY_TASKS, (
    'green', 'cyan', 'blue', 'yellow', 'magenta', 'light_magenta', 'light_red',
    'light_cyan', 'light_blue', 'light_yellow', 'cyan', 'light_green', 'red',
)))
STATUS_COLORS = {'OK': 'light_green', 'RUN': 'light_cyan', 'WAIT': 'dark_grey',
                 'FAIL': 'light_red', 'SKIP': 'yellow'}
TERMINAL = {'OK', 'FAIL', 'SKIP'}
BAR_WIDTH = 40
CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')


def _finite_number(value: object) -> bool:
    try:
        return (not isinstance(value, bool) and isinstance(value, (int, float))
                and math.isfinite(value))
    except OverflowError:
        return False


def plain_text(value: str) -> str:
    value = CONTROL.sub('', str(value)).strip()
    value = re.sub(r'(?i)\bBearer\s+[^\s\"\x27<>]+', 'Bearer [REDACTED]', value)
    value = re.sub(r'(?i)(\b(?:api_?key|access_token|token|password|authorization)[\s\"\x27:=]+)[^&\s\"\x27<>]+', r'\1[REDACTED]', value)
    return re.sub(r'(://)[^/\s@]+@', r'\1[REDACTED]@', value)


def duration(seconds: float) -> str:
    value = max(0, int(seconds))
    return f'{value // 3600:02d}:{value // 60 % 60:02d}:{value % 60:02d}'


def progress_bar(percentage: float | None) -> str:
    if percentage is not None and not _finite_number(percentage):
        raise ValueError('Percentage must be finite')
    value = 0. if percentage is None else max(0., min(100., percentage))
    filled = int(BAR_WIDTH * value / 100)
    return '#' * filled + '-' * (BAR_WIDTH - filled)

def bar_color(percentage: float | None, status: str = 'RUN') -> str:
    if status == 'FAIL':
        return 'light_red'
    if status == 'SKIP':
        return 'dark_grey'
    if percentage is None:
        return 'light_cyan'
    if percentage < 34:
        return 'red'
    if percentage < 67:
        return 'yellow'
    return 'green'


@dataclass
class TaskProgress:
    name: str
    weight: float = 1.
    status: str = 'WAIT'
    completed: float = 0.
    total: float | None = None
    unit: str = ''
    started_at: float | None = None
    finished_at: float | None = None
    error: str = ''
    reason: str = ''
    blocked: bool = False
    attempts: int = 0

    @property
    def percentage(self) -> float | None:
        if self.status == 'OK':
            return 100.
        if self.status == 'SKIP':
            return 0.
        if self.total:
            return 100 * (self.completed / self.total)
        return None if self.status == 'RUN' else 0.

    def elapsed(self, now: float) -> float:
        if self.started_at is None:
            return 0.
        return (self.finished_at if self.finished_at is not None else now) - self.started_at


class PipelineProgress:
    def __init__(self, tasks: tuple[str, ...] = DAILY_TASKS,
                 weights: Mapping[str, float] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        if not tasks or len(set(tasks)) != len(tasks):
            raise ValueError('Task identifiers must be nonempty and unique')
        weights = dict(weights or {})
        if weights.keys() - set(tasks):
            raise ValueError('Weights contain unknown tasks')
        if any(not _finite_number(w) or w <= 0 for w in weights.values()):
            raise ValueError('Task weights must be finite positive numbers')
        self._tasks = {name: TaskProgress(name, weights.get(name, 1.)) for name in tasks}
        self._lock = threading.RLock()
        self.clock = clock
        self.started_at = clock()
        self.finished_at: float | None = None
        self.outcome = 'running'

    def snapshot(self) -> tuple[TaskProgress, ...]:
        with self._lock:
            return tuple(replace(task) for task in self._tasks.values())

    def frame_state(self) -> tuple[tuple[TaskProgress, ...], float, float, str, tuple[float, str]]:
        """Capture rows and totals under one lock, including concurrent completions."""
        with self._lock:
            now = self.clock()
            end = self.finished_at if self.finished_at is not None else now
            return self.snapshot(), now, end - self.started_at, self.outcome, self.overall()

    def start(self, name: str) -> None:
        with self._lock:
            task = self._tasks[name]
            if task.status != 'WAIT' or self.finished_at is not None:
                raise ValueError('Only waiting tasks may start')
            task.status, task.started_at = 'RUN', self.clock()
            task.attempts += 1

    def update(self, name: str, completed: float, total: float | None = None,
               unit: str = '') -> None:
        values = [completed, *([] if total is None else [total])]
        if any(not _finite_number(v) or v < 0 for v in values):
            raise ValueError('Work counts must be finite nonnegative numbers')
        if total is not None and completed > total:
            raise ValueError('Completed work exceeds total work')
        with self._lock:
            task = self._tasks[name]
            if self.finished_at is not None or task.status != 'RUN' or completed < task.completed:
                raise ValueError('Work must advance within a running attempt')
            task.completed, task.total, task.unit = completed, total, plain_text(unit)[:30]

    def _end(self, name: str, status: str, message: str = '', blocked: bool = False) -> None:
        with self._lock:
            task = self._tasks[name]
            if task.status in TERMINAL or self.finished_at is not None:
                raise ValueError('Task is already terminal')
            if status == 'OK' and task.status != 'RUN':
                raise ValueError('Only running tasks may succeed')
            task.status, task.finished_at, task.blocked = status, self.clock(), blocked
            if status == 'FAIL':
                task.error = str(message)
            else:
                task.reason = str(message)

    def complete(self, name: str) -> None:
        self._end(name, 'OK')

    def fail(self, name: str, error: str) -> None:
        self._end(name, 'FAIL', error)

    def skip(self, name: str, reason: str, *, blocked: bool = False) -> None:
        self._end(name, 'SKIP', reason, blocked)

    def retry(self, name: str) -> None:
        with self._lock:
            task = self._tasks[name]
            if task.status != 'FAIL' or self.finished_at is not None:
                raise ValueError('Only failed tasks may retry before the pipeline finishes')
            self._tasks[name] = TaskProgress(name, task.weight, attempts=task.attempts)
            self.start(name)

    def finish(self, outcome: str) -> None:
        with self._lock:
            if outcome not in {'succeeded', 'failed', 'interrupted'}:
                raise ValueError('Invalid pipeline outcome')
            if outcome == 'succeeded' and any(
                    task.status not in {'OK', 'SKIP'} or task.blocked for task in self._tasks.values()):
                raise ValueError('Pipeline has not successfully reached a terminal state')
            if self.finished_at is None:
                if outcome != 'succeeded':
                    for task in self._tasks.values():
                        if task.status == 'RUN':
                            self.fail(task.name, 'Pipeline ' + outcome)
                        elif task.status == 'WAIT':
                            self.skip(task.name, 'Pipeline ' + outcome, blocked=True)
                self.finished_at, self.outcome = self.clock(), outcome

    def overall(self) -> tuple[float, str]:
        with self._lock:
            eligible = [t for t in self._tasks.values() if t.status != 'SKIP' or t.blocked]
            scale = max((t.weight for t in eligible), default=1.)
            total = sum(t.weight / scale for t in eligible)
            done = sum((t.weight / scale) * (1. if t.status == 'OK' else
                       (t.percentage or 0.) / 100 if t.status == 'RUN' else 0.) for t in eligible)
            value = 100 * done / total if total else 0.
            if self.outcome == 'succeeded':
                value = 100.
            else:
                value = min(value, 99.)
            measured = any(t.status == 'RUN' and t.total for t in eligible)
            label = 'reported work + successful tasks' if measured else 'successful-task weights'
            return value, label + '; intentional skips excluded'


class TerminalRenderer:
    """No background thread: the runner polls and refreshes at most five times/s."""
    def __init__(self, progress: PipelineProgress, stream: TextIO | None = None,
                 mode: str = 'auto', refresh_rate: float = 5.,
                 clock: Callable[[], float] = time.monotonic,
                 heading: str = 'FOOTBALL HERITAGE - DAILY PIPELINE') -> None:
        from colorama import just_fix_windows_console
        from termcolor import colored
        if mode not in {'auto', 'plain'} or not 0 < refresh_rate <= 10:
            raise ValueError('Invalid rendering configuration')
        self.progress, self.clock, self._colored = progress, clock, colored
        self.heading = plain_text(heading)
        self.name_width = max(14, max(len(task.name) for task in progress.snapshot()))
        self.stream = stream if stream is not None else sys.stdout
        size = shutil.get_terminal_size((90, 24))
        self.width, self.height = size.columns, size.lines
        self.interactive = (mode == 'auto' and self.stream.isatty()
                            and os.getenv('TERM') != 'dumb' and self.width >= 80 and self.height >= 24)
        if self.interactive:
            just_fix_windows_console()
            if stream is None:
                self.stream = sys.stdout
        self.color = self.interactive and 'NO_COLOR' not in os.environ
        self.fill, self.empty = '#', '-'
        if self.color:
            try:
                '█░'.encode(getattr(self.stream, 'encoding', None) or 'ascii')
                self.fill, self.empty = '█', '░'
            except (UnicodeEncodeError, LookupError):
                pass  # terminal can't render block glyphs; keep ASCII
        self.interval = 1 / refresh_rate
        self._last = float('-inf')
        self._lines = 0
        self._seen: dict[str, tuple] = {}
        self._started = self._closed = False
        self._broken = False
        self._lock = threading.RLock()

    def _write(self, text: str) -> None:
        try:
            self.stream.write(text)
        except (OSError, ValueError):
            self._broken = True

    def _flush(self) -> None:
        try:
            self.stream.flush()
        except (OSError, ValueError):
            self._broken = True

    def paint(self, text: str, color: str, bold: bool = False) -> str:
        return self._colored(text, color, attrs=['bold'] if bold else None,
                             force_color=True) if self.color else text

    def bar(self, percentage: float | None, status: str = 'RUN') -> str:
        filled = progress_bar(percentage).count('#')  # reuses validation and clamping
        done = self.paint(self.fill * filled, bar_color(percentage, status)) if filled else ''
        rest = (self.paint(self.empty * (BAR_WIDTH - filled), 'dark_grey')
                if filled < BAR_WIDTH else '')
        return done + rest

    def task_line(self, task: TaskProgress, now: float) -> str:
        color = TASK_COLORS.get(task.name, WEEKLY_COLORS.get(task.name, 'white'))
        name = self.paint(f'{task.name:<{self.name_width}}', color)
        bar = '[' + self.bar(task.percentage, task.status) + ']'
        percent = f'{int(task.percentage):3d}%' if task.percentage is not None else ' --%'
        status = self.paint(f'[{task.status}]', STATUS_COLORS[task.status])
        # Pad before coloring so ANSI sequences cannot affect alignment.
        status += ' ' * (6 - len(task.status) - 2)
        line = f'{status} {name} {bar} {percent}'
        # Longer weekly identifiers still fit an 80-column console with full bars.
        if self.name_width + 64 < self.width:
            line += ' ' + duration(task.elapsed(now))
        return line

    def log(self, task: str, message: str) -> None:
        """Write bounded, sanitized details above the live display under its lock."""
        with self._lock:
            if not self._started or self._closed or self._broken:
                return
            if self.interactive and self._lines:
                self._write(f'\x1b[{self._lines}A\r\x1b[0J')
                self._lines = 0
            self._write(f'  {task}: {plain_text(message)[:600]}\n')
            self._flush()

    def frame(self) -> list[str]:
        tasks, now, elapsed, outcome, (value, metric) = self.progress.frame_state()
        separator = self.paint('=' * min(90, self.width - 1), 'dark_grey')
        lines = [self.paint(self.heading, 'light_blue', True),
                 separator, '', *(self.task_line(t, now) for t in tasks), '',
                 self.paint('-' * min(90, self.width - 1), 'dark_grey'),
                 f'TOTAL [{self.bar(value)}] {int(value):3d}%', metric,
                 _summary_line(tasks),
                 f'Elapsed: {duration(elapsed)} | {outcome.upper()}',
                 'RUN --% = indeterminate; durations are elapsed time.']
        running = [task for task in tasks if task.status == 'RUN' and task.total is not None]
        if running:
            task = running[0]
            lines[-1] = f'{task.name}: {task.completed:g}/{task.total:g} {task.unit}'[:self.width - 1]
        messages = [plain_text(f'{task.name}: {task.error or task.reason}')
                    for task in sorted(tasks, key=lambda t: (not bool(t.error), not t.blocked))
                    if task.error or task.reason]
        if messages:
            space = max(0, self.height - 1 - len(lines))
            if space:
                lines.extend(message[:self.width - 1] for message in messages[:space])
            else:
                suffix = f' (+{len(messages) - 1} more; see logs)' if len(messages) > 1 else ''
                lines[-1] = messages[0][:max(0, self.width - 1 - len(suffix))] + suffix
        return lines

    def __enter__(self) -> TerminalRenderer:
        self._started = True
        try:
            if self.interactive:
                self._write('\x1b[?25l')
            else:
                self._write(self.heading + '\n')
            self.refresh(force=True)
        except BaseException:
            self.close()
            raise
        return self

    def refresh(self, *, force: bool = False) -> None:
        with self._lock:
            now = self.clock()
            if not self._started or self._closed or self._broken or (not force and now - self._last < self.interval):
                return
            self._last = now
            size = shutil.get_terminal_size((90, 24))
            if self.interactive and (size.columns, size.lines) != (self.width, self.height):
                # A resize can move old rows into scrollback; avoid unsafe cursor rewinds.
                self._write(('\x1b[0m' if self.color else '') + '\x1b[?25h\n')
                self.interactive = self.color = False
                self._seen.clear()
            if self.interactive:
                lines = self.frame()
                if self._lines:
                    self._write(f'\x1b[{self._lines}A')
                self._write(''.join('\r\x1b[2K' + line + '\n' for line in lines))
                if self._lines > len(lines):
                    self._write('\x1b[0J')
                self._lines = len(lines)
            else:
                for task in self.progress.snapshot():
                    bucket = int(task.percentage or 0) // 25
                    key = (task.status, bucket, task.attempts)
                    if self._seen.get(task.name) != key:
                        line = self.task_line(task, self.progress.clock())
                        if task.status == 'RUN' and task.total is not None:
                            line += f' | Work: {task.completed:g}/{task.total:g} {task.unit}'
                        self._write(line + '\n')
                        if task.error or task.reason:
                            self._write('  ' + plain_text(task.error or task.reason)[:1000] + '\n')
                        self._seen[task.name] = key
            self._flush()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            try:
                self.refresh(force=True)
                if not self.interactive:
                    tasks, _, elapsed, outcome, (value, metric) = self.progress.frame_state()
                    self._write(f'TOTAL [{self.bar(value)}] {int(value):3d}% - '
                                f'{outcome.upper()} ({metric})\n')
                    self._write(_summary_line(tasks) + '\n')
                    self._write(f'Elapsed: {duration(elapsed)}\n')
            finally:
                self._closed = True
                if self.interactive:
                    try:
                        self._write(('\x1b[0m' if self.color else '') + '\x1b[?25h')
                        self._flush()
                    except OSError:
                        pass

    def __exit__(self, *_: object) -> None:
        self.close()


def _status_counts(tasks: tuple[TaskProgress, ...]) -> dict[str, int]:
    return {status: sum(task.status == status for task in tasks) for status in STATUS_COLORS}


def _summary_line(tasks: tuple[TaskProgress, ...]) -> str:
    counts = _status_counts(tasks)
    return (f"Completed: {counts['OK']}/{len(tasks)} | Running: {counts['RUN']} | "
            f"Waiting: {counts['WAIT']} | Failed: {counts['FAIL']} | Skipped: {counts['SKIP']}")


class ProgressReporter:
    """Parent lifecycle events or opt-in, atomic child work counts."""
    def __init__(self, progress: PipelineProgress | None = None,
                 renderer: TerminalRenderer | None = None, *, path: Path | None = None,
                 task: str = '', clock: Callable[[], float] = time.monotonic) -> None:
        self.progress, self.renderer, self.path, self.task = progress, renderer, path, task
        self.clock, self._last = clock, float('-inf')
        self._lock = threading.RLock()

    @classmethod
    def from_environment(cls) -> ProgressReporter:
        path, task = os.getenv('FH_PROGRESS_FILE'), os.getenv('FH_PROGRESS_TASK', '')
        return cls(path=Path(path) if path and task in MONITORED_TASKS else None, task=task)

    def refresh(self) -> None:
        if self.renderer is not None:
            self.renderer.refresh()

    def update(self, task: str, completed: float, total: float | None = None,
               unit: str = '') -> None:
        if self.progress is not None:
            self.progress.update(task, completed, total, unit)
            self.refresh()
        elif self.path is not None and task == self.task:
            with self._lock:
                now = self.clock()
                if now - self._last < .2 and completed != total:
                    return
                self._last = now
                temporary = None
                try:
                    payload = {'schema_version': 1, 'task': task, 'completed': completed,
                               'total': total, 'unit': plain_text(unit)[:30]}
                    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                            dir=self.path.parent, delete=False) as stream:
                        temporary = Path(stream.name)
                        json.dump(payload, stream, allow_nan=False)
                    os.replace(temporary, self.path)
                except (OSError, ValueError):
                    # Optional telemetry must not fail a working ETL operation.
                    pass
                finally:
                    if temporary is not None:
                        try:
                            temporary.unlink(missing_ok=True)
                        except OSError:
                            pass

    def start(self, task: str) -> None:
        if self.progress is not None:
            self.progress.start(task)
            self.refresh()

    def complete(self, task: str) -> None:
        if self.progress is not None:
            self.progress.complete(task)
            self.refresh()

    def fail(self, task: str, error: str) -> None:
        if self.progress is not None:
            self.progress.fail(task, error)
            self.refresh()

    def skip(self, task: str, reason: str, *, blocked: bool = False) -> None:
        if self.progress is not None:
            self.progress.skip(task, reason, blocked=blocked)
            self.refresh()

    def retry(self, task: str) -> None:
        if self.progress is not None:
            self.progress.retry(task)
            self.refresh()


class ProgressReader:
    def __init__(self, path: Path, task: str, reporter: ProgressReporter) -> None:
        self.path, self.task, self.reporter = path, task, reporter
        self._signature: tuple[int, int] | None = None

    def poll(self) -> None:
        try:
            stat = self.path.stat()
            signature = stat.st_mtime_ns, stat.st_size
            if signature == self._signature or stat.st_size > 4096:
                return
            self._signature = signature
            with self.path.open(encoding='utf-8') as stream:
                event = json.loads(stream.read(4097))
            if event.get('schema_version') == 1 and event.get('task') == self.task:
                self.reporter.update(self.task, event['completed'], event.get('total'), event.get('unit', ''))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # Logs are never parsed. Malformed/late telemetry does not change exit status.
            pass
