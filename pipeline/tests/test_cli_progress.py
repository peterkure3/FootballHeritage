"""Monitor tests use synthetic counts/processes; no API or database access."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import re
import sys
from unittest.mock import patch

import pytest

from cli_progress import (
    DAILY_TASKS, TASK_COLORS, PipelineProgress, ProgressReader, ProgressReporter,
    TerminalRenderer, duration, progress_bar,
)
from scripts import run_pipeline as runner

ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')


class Clock:
    def __init__(self):
        self.now = 0.

    def __call__(self):
        return self.now


class TTY(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.delenv('NO_COLOR', raising=False)
    monkeypatch.delenv('TERM', raising=False)
    monkeypatch.setattr('cli_progress.shutil.get_terminal_size', lambda *args: os.terminal_size((90, 40)))
    return TTY()


def test_all_daily_identifiers_and_colors_in_exact_order():
    expected = ('football_fetch', 'football_odds', 'nba_fetch', 'ncaab_fetch', 'form',
                'transform', 'load', 'schema', 'predictions', 'regional', 'backend_sync', 'snapshot', 'export')
    assert DAILY_TASKS == expected
    assert tuple(TASK_COLORS) == expected
    assert [t.name for t in PipelineProgress().snapshot()] == list(expected)
    assert tuple(s.name for s in runner.plan('daily', Path('unused'))) == expected
    assert list(TASK_COLORS.values()) == ['green', 'cyan', 'blue', 'yellow', 'magenta',
        'light_magenta', 'light_red', 'light_cyan', 'light_blue', 'light_yellow', 'cyan', 'light_green', 'red']


@pytest.mark.parametrize('percentage,filled', [(None, 0), (-5, 0), (0, 0), (25, 10), (75, 30), (100, 40), (110, 40)])
def test_exact_ascii_bar_width(percentage, filled):
    bar = progress_bar(percentage)
    assert len(bar) == 40 and set(bar) <= {'#', '-'}
    assert bar.count('#') == filled


@pytest.mark.parametrize('value', [float('nan'), float('inf'), 10**400])
def test_invalid_bar_percentage(value):
    with pytest.raises(ValueError):
        progress_bar(value)


def test_running_zero_and_indeterminate_are_not_waiting(clock):
    state = PipelineProgress(('form',), clock=clock)
    state.start('form')
    task = state.snapshot()[0]
    assert task.status == 'RUN' and task.percentage is None
    state.update('form', 0, 20)
    assert state.snapshot()[0].status == 'RUN'
    assert state.snapshot()[0].percentage == 0
    state.update('form', 15, 20)
    assert state.snapshot()[0].percentage == 75
    state.update('form', 20, 20)
    assert state.snapshot()[0].status == 'RUN'
    assert state.overall()[0] < 100
    state.complete('form')
    assert state.overall()[0] < 100
    state.finish('succeeded')
    assert state.overall()[0] == 100


@pytest.mark.parametrize('completed,total', [(-1, 10), (11, 10), (float('nan'), 10), (1, -1), (True, 10), (1, float('inf'))])
def test_work_boundaries(completed, total):
    state = PipelineProgress(('form',))
    state.start('form')
    with pytest.raises(ValueError):
        state.update('form', completed, total)


def test_unknown_total_empty_work_and_regressions():
    state = PipelineProgress(('form',))
    state.start('form')
    state.update('form', 0, 0)
    assert state.snapshot()[0].percentage is None
    state.update('form', 4)
    assert state.snapshot()[0].percentage is None
    with pytest.raises(ValueError):
        state.update('form', 3)


def test_transitions_failure_and_retry(clock):
    state = PipelineProgress(('form',), clock=clock)
    with pytest.raises(ValueError):
        state.complete('form')
    state.start('form')
    with pytest.raises(ValueError):
        state.start('form')
    state.update('form', 10, 10)
    clock.now = 3
    state.fail('form', 'Full error\nretained')
    assert state.snapshot()[0].error == 'Full error\nretained'
    assert state.snapshot()[0].elapsed(20) == 3
    assert state.overall()[0] == 0
    state.retry('form')
    assert state.snapshot()[0].attempts == 2
    assert state.snapshot()[0].completed == 0
    assert state.snapshot()[0].error == ''
    state.complete('form')
    state.finish('succeeded')
    with pytest.raises(ValueError):
        state.retry('form')


def test_skip_and_blocked_tasks_have_distinct_completion_effects():
    state = PipelineProgress(('form', 'load'))
    state.start('form')
    state.complete('form')
    state.skip('load', 'Configuration excludes load')
    state.finish('succeeded')
    assert state.overall()[0] == 100
    blocked = PipelineProgress(('form', 'load'))
    blocked.start('form')
    blocked.complete('form')
    blocked.skip('load', 'Dependency failed', blocked=True)
    with pytest.raises(ValueError):
        blocked.finish('succeeded')
    blocked.finish('failed')
    assert blocked.overall()[0] == 50


def test_weights_use_actual_counts_and_failures_are_not_success():
    state = PipelineProgress(('form', 'load'), {'form': 3, 'load': 1})
    state.start('form')
    state.update('form', 1, 2)
    assert state.overall()[0] == 37.5
    assert 'reported work' in state.overall()[1]
    state.complete('form')
    assert state.overall()[0] == 75
    state.start('load')
    state.update('load', 1, 1)
    state.fail('load', 'failed after work')
    state.finish('failed')
    assert state.overall()[0] == 75


def test_large_finite_weights_do_not_overflow():
    state = PipelineProgress(('form', 'load'), {'form': 1e308, 'load': 1e308})
    state.start('form')
    state.complete('form')
    assert state.overall()[0] == 50
    state.start('load')
    state.update('load', 1e308, 1e308)
    assert state.snapshot()[1].percentage == 100


def test_failure_finishes_remaining_tasks_and_rejects_late_updates():
    state = PipelineProgress(('form', 'load'))
    state.start('form')
    state.finish('interrupted')
    assert [t.status for t in state.snapshot()] == ['FAIL', 'SKIP']
    assert state.snapshot()[1].blocked
    with pytest.raises(ValueError):
        state.update('form', 1, 2)


def test_atomic_frame_contains_consistent_rows_and_totals():
    state = PipelineProgress(('form',))
    state.start('form')
    state.update('form', 1, 2)
    tasks, now, elapsed, outcome, (percent, _) = state.frame_state()
    assert tasks[0].percentage == percent == 50
    assert outcome == 'running' and elapsed >= 0


@pytest.mark.parametrize('weights', [{'missing': 1}, {'form': 0}, {'form': -1}, {'form': float('nan')}, {'form': True}, {'form': 10**400}])
def test_invalid_weights(weights):
    with pytest.raises(ValueError):
        PipelineProgress(('form',), weights)


def test_concurrent_updates_and_snapshot_isolation():
    state = PipelineProgress()
    def work(name):
        state.start(name)
        for count in range(101):
            state.update(name, count, 100)
        state.complete(name)
    with ThreadPoolExecutor(max_workers=13) as pool:
        list(pool.map(work, DAILY_TASKS))
    state.finish('succeeded')
    assert all(t.status == 'OK' and t.percentage == 100 for t in state.snapshot())
    copy = state.snapshot()[0]
    copy.status = 'FAIL'
    assert state.snapshot()[0].status == 'OK'


def test_terminal_colors_alignment_and_cursor_cleanup(terminal, clock):
    state = PipelineProgress(clock=clock)
    renderer = TerminalRenderer(state, terminal, clock=clock)
    with patch('colorama.just_fix_windows_console') as compatibility:
        renderer = TerminalRenderer(state, terminal, clock=clock)
    compatibility.assert_called_once()
    with renderer:
        state.start('football_fetch')
        state.update('football_fetch', 3, 4)
        clock.now = 1
        renderer.refresh()
    output = terminal.getvalue()
    assert '\x1b[?25l' in output and output.endswith('\x1b[0m\x1b[?25h')
    assert '\x1b[94m' in output and '\x1b[32m' in output
    assert '\x1b[2J' not in output
    lines = renderer.frame()
    task_lines = [ANSI.sub('', line) for line in lines if re.match(r'\x1b\[.*|\[', line)]
    task_lines = [line for line in task_lines if re.match(r'^\[(OK|RUN|WAIT|FAIL|SKIP)\]', line)]
    assert len(task_lines) == 13
    assert len({line.index('[', 7) for line in task_lines}) == 1
    assert all(len(re.search(r'\[([#-]+)\]', line).group(1)) == 40 for line in task_lines)
    assert '[RUN]' in task_lines[0] and ' 75%' in task_lines[0]
    assert all(len(line) <= 89 for line in map(lambda line: ANSI.sub('', line), lines))


def test_no_color_and_dumb_terminal(terminal, monkeypatch):
    monkeypatch.setenv('NO_COLOR', '')
    renderer = TerminalRenderer(PipelineProgress(), terminal)
    assert not renderer.color
    with renderer:
        pass
    assert not re.search(r'\x1b\[\d+m', terminal.getvalue())
    monkeypatch.setenv('TERM', 'dumb')
    assert not TerminalRenderer(PipelineProgress(), terminal).interactive


def test_error_summary_fits_standard_terminal_height(terminal, monkeypatch):
    monkeypatch.setattr('cli_progress.shutil.get_terminal_size', lambda *args: os.terminal_size((80, 24)))
    state = PipelineProgress()
    for name in DAILY_TASKS:
        state.fail(name, 'Example failure with full details in the step log')
    state.finish('failed')
    renderer = TerminalRenderer(state, terminal)
    frame = renderer.frame()
    assert len(frame) < 24
    assert '+12 more' in frame[-1]
    assert max(len(ANSI.sub('', line)) for line in frame) < 80


def test_failure_summary_takes_priority_over_configuration_skips(terminal, monkeypatch):
    monkeypatch.setattr('cli_progress.shutil.get_terminal_size', lambda *args: os.terminal_size((80, 24)))
    state = PipelineProgress()
    state.skip('football_odds', 'Omitted by configuration')
    state.fail('form', 'API request failed; see form.log')
    state.finish('failed')
    summary = TerminalRenderer(state, terminal).frame()[-1]
    assert summary.startswith('form: API request failed')


def test_small_terminal_and_resize_use_safe_plain_output(terminal, monkeypatch):
    size = [os.terminal_size((90, 40))]
    monkeypatch.setattr('cli_progress.shutil.get_terminal_size', lambda *args: size[0])
    with TerminalRenderer(PipelineProgress(), terminal) as renderer:
        size[0] = os.terminal_size((80, 24))
        renderer.refresh(force=True)
        assert not renderer.interactive
    assert '\x1b[?25h' in terminal.getvalue()
    size[0] = os.terminal_size((80, 15))
    assert not TerminalRenderer(PipelineProgress(), terminal).interactive


def test_redirected_output_has_no_ansi_even_with_force_color(monkeypatch):
    monkeypatch.setenv('FORCE_COLOR', '1')
    output = io.StringIO()
    renderer = TerminalRenderer(PipelineProgress(), output)
    with renderer:
        pass
    assert '\x1b' not in output.getvalue()
    assert 'FOOTBALL HERITAGE' in output.getvalue()
    assert output.getvalue().isascii()


def test_plain_logging_is_bounded_and_visual_refresh_is_throttled(clock, terminal):
    state = PipelineProgress(('form',), clock=clock)
    stream = io.StringIO()
    with TerminalRenderer(state, stream, clock=clock) as renderer:
        state.start('form')
        for count in range(101):
            state.update('form', count, 100)
            clock.now += .2
            renderer.refresh()
        state.complete('form')
        state.finish('succeeded')
    assert len(stream.getvalue().splitlines()) < 12
    assert 'Completed: 1/1 | Running: 0 | Waiting: 0 | Failed: 0 | Skipped: 0' in stream.getvalue()
    state = PipelineProgress(clock=clock)
    with TerminalRenderer(state, terminal, clock=clock) as renderer:
        initial = len(terminal.getvalue())
        for _ in range(100):
            renderer.refresh()
        assert len(terminal.getvalue()) == initial


def test_keyboard_interrupt_restores_cursor(terminal):
    with pytest.raises(KeyboardInterrupt):
        with TerminalRenderer(PipelineProgress(), terminal):
            raise KeyboardInterrupt
    assert terminal.getvalue().endswith('\x1b[0m\x1b[?25h')


def test_broken_output_does_not_fail_pipeline_monitor():
    class Broken(io.StringIO):
        def write(self, text):
            raise BrokenPipeError('consumer closed')
    with TerminalRenderer(PipelineProgress(), Broken()):
        pass


def test_elapsed_time_format_and_frozen_duration(clock):
    assert duration(3661) == '01:01:01'
    state = PipelineProgress(('form',), clock=clock)
    state.start('form')
    clock.now = 102
    state.complete('form')
    state.finish('succeeded')
    clock.now = 200
    assert state.snapshot()[0].elapsed(clock.now) == 102
    assert 'Elapsed: 00:01:42' in '\n'.join(TerminalRenderer(state, io.StringIO()).frame())


def test_atomic_work_reporting_is_bounded_and_cannot_complete_task(tmp_path, clock):
    path = tmp_path / 'form.progress.json'
    child = ProgressReporter(path=path, task='form', clock=clock)
    state = PipelineProgress(('form',))
    parent = ProgressReporter(state)
    parent.start('form')
    reader = ProgressReader(path, 'form', parent)
    child.update('form', 0, 10)
    reader.poll()
    for count in range(1, 9):
        child.update('form', count, 10)
    assert json.loads(path.read_text())['completed'] == 0
    child.update('form', 10, 10)
    reader.poll()
    assert state.snapshot()[0].percentage == 100
    assert state.snapshot()[0].status == 'RUN'
    assert len(list(tmp_path.iterdir())) == 1
    assert path.stat().st_size < 4096


@pytest.mark.parametrize('payload', ['not json', '[]', '{"task":"other"}',
    '{"schema_version":1,"task":"form","completed":99,"total":1}', 'x' * 5000,
    json.dumps({'schema_version': 1, 'task': 'form', 'completed': 10**400, 'total': 10**400})])
def test_bad_work_reports_are_ignored(tmp_path, payload):
    path = tmp_path / 'progress.json'
    state = PipelineProgress(('form',))
    state.start('form')
    path.write_text(payload)
    ProgressReader(path, 'form', ProgressReporter(state)).poll()
    assert state.snapshot()[0].percentage is None


def test_no_telemetry_environment_has_no_side_effects(monkeypatch):
    monkeypatch.delenv('FH_PROGRESS_FILE', raising=False)
    reporter = ProgressReporter.from_environment()
    reporter.update('form', 1, 2)
    assert reporter.path is None


def test_real_subprocess_structured_progress_and_normal_log_isolation(tmp_path):
    state = PipelineProgress(('football_fetch',))
    reporter = ProgressReporter(state)
    reporter.start('football_fetch')
    statement = ("from cli_progress import ProgressReporter; "
        "ProgressReporter.from_environment().update('football_fetch',2,2); "
        "print('ordinary log says 99 percent; not telemetry')")
    step = runner.Step('football_fetch', 'timeit', ('-n', '1', '-r', '1', statement))
    result = runner.execute(step, tmp_path, Path(sys.executable), progress=reporter)
    assert result['status'] == 'succeeded'
    assert state.snapshot()[0].percentage == 100 and state.snapshot()[0].status == 'RUN'
    assert 'ordinary log' in (tmp_path / 'football_fetch.log').read_text()
    reporter.complete('football_fetch')
    state.finish('succeeded')


def test_real_subprocess_failure_after_reporting_all_work_is_still_failure(tmp_path):
    statement = ("from cli_progress import ProgressReporter; "
        "ProgressReporter.from_environment().update('football_fetch',2,2); __import__('os')._exit(7)")
    step = runner.Step('football_fetch', 'timeit', ('-n', '1', '-r', '1', statement))
    with patch.object(runner, 'plan', return_value=[step]):
        assert runner.run('daily', tmp_path, Path(sys.executable)) == 1
    report = json.loads((tmp_path / 'latest-daily.json').read_text())
    assert report['status'] == 'failed' and report['steps'][0]['exit_code'] == 7


def test_public_only_monitor_shows_all_13_with_skips(tmp_path, capsys):
    def success(step, directory, python, **kwargs):
        return {'name': step.name, 'status': 'succeeded'}
    with patch.object(runner, 'execute', side_effect=success):
        assert runner.run('daily', tmp_path, Path(sys.executable), public_only=True) == 0
    text = capsys.readouterr().out
    for name in ('football_odds', 'nba_fetch', 'ncaab_fetch'):
        assert re.search(r'\[SKIP\]\s+' + name, text)
    assert '[########################################] 100% - SUCCEEDED' in text


def test_runner_interrupt_records_failure_and_cleans_terminal(tmp_path, terminal):
    with patch.object(runner, 'execute', side_effect=KeyboardInterrupt), patch('sys.stdout', terminal):
        with pytest.raises(KeyboardInterrupt):
            runner.run('daily', tmp_path, Path(sys.executable))
    assert '\x1b[?25h' in terminal.getvalue()
    assert '[FAIL]' in ANSI.sub('', terminal.getvalue())
    report = json.loads((tmp_path / 'latest-daily.json').read_text())
    assert report['status'] == 'interrupted'


def test_off_mode_preserves_legacy_output(tmp_path, capsys):
    with patch.object(runner, 'execute', return_value={'name': 'football_fetch', 'status': 'succeeded'}):
        runner.run('daily', tmp_path, Path(sys.executable), progress_mode='off')
    text = capsys.readouterr().out
    assert '[daily] football_fetch' in text and 'TOTAL [' not in text


def test_monitored_process_timeout_stops_child(tmp_path):
    state = PipelineProgress(('form',))
    reporter = ProgressReporter(state)
    reporter.start('form')
    step = runner.Step('form', 'timeit', ('-n', '1', '-r', '1', '__import__("time").sleep(30)'), timeout=.1)
    result = runner.execute(step, tmp_path, Path(sys.executable), progress=reporter)
    assert result['status'] == 'timeout' and result['seconds'] < 15
    assert 'Timed out after' in (tmp_path / 'form.log').read_text()


def test_process_launch_failure_retains_full_details(tmp_path):
    state = PipelineProgress(('form',))
    state.start('form')
    result = runner.execute(runner.Step('form', 'unused'), tmp_path,
                            tmp_path / 'missing-python.exe', progress=ProgressReporter(state))
    assert result['error'] == 'FileNotFoundError'
    text = (tmp_path / 'form.log').read_text()
    assert 'Traceback' in text and 'FileNotFoundError' in text


def test_monitored_process_interrupt_stops_child(tmp_path):
    state = PipelineProgress(('form',))
    state.start('form')
    with patch.object(runner.subprocess, 'Popen') as spawn, patch.object(runner, 'stop_tree') as stop:
        spawn.return_value.wait.side_effect = KeyboardInterrupt
        with pytest.raises(KeyboardInterrupt):
            runner.execute(runner.Step('form', 'unused'), tmp_path, Path(sys.executable),
                           progress=ProgressReporter(state))
        stop.assert_called_once_with(spawn.return_value)
