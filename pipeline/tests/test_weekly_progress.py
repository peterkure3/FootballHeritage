"""Weekly monitoring tests: no real fitting, provider calls or serving writes."""
from dataclasses import asdict
import io
import json
import logging
import os
from pathlib import Path
import re
import sys
from unittest.mock import Mock, patch

import pytest

from cli_progress import (
    PipelineProgress, ProgressReader, ProgressReporter, TerminalRenderer, WEEKLY_TASKS,
)
from models.training_progress import TrainingProgress
from scripts import run_pipeline as runner


def test_weekly_plan_preserves_order_arguments_timeouts_and_no_publication():
    steps = runner.plan('weekly', Path('unused'), ('--threads', '3'))
    assert [asdict(step) for step in steps] == [
        {'name': 'football_candidate', 'module': 'models.train_model_v2',
         'args': ('--threads', '3'), 'needs': (), 'timeout': 21600},
        {'name': 'league_candidates', 'module': 'models.train_football_leagues',
         'args': (), 'needs': (), 'timeout': 21600},
    ]


@pytest.mark.parametrize('fail_first', [False, True])
def test_weekly_dashboard_tracks_two_jobs_and_preserves_failure_policy(tmp_path, capsys, fail_first):
    visited = []
    def execute(step, directory, python, progress=None):
        visited.append(step.name)
        progress.update(step.name, 1, 2)
        return {'name': step.name, 'status': 'failed' if fail_first and len(visited) == 1 else 'succeeded',
                'exit_code': 1 if fail_first and len(visited) == 1 else 0}
    with patch.object(runner, 'execute', side_effect=execute):
        assert runner.run('weekly', tmp_path, Path(sys.executable)) == int(fail_first)
    text = capsys.readouterr().out
    assert 'FOOTBALL HERITAGE - WEEKLY RETRAIN' in text
    assert visited == list(WEEKLY_TASKS)
    assert 'football_fetch' not in text
    assert ('Completed: 1/2' if fail_first else 'Completed: 2/2') in text
    report = json.loads((tmp_path / 'latest-weekly.json').read_text())
    assert report['status'] == ('failed' if fail_first else 'succeeded')
    assert ' 50% - FAILED' in text if fail_first else '100% - SUCCEEDED' in text


def test_weekly_legacy_output_mode(tmp_path, capsys):
    with patch.object(runner, 'execute', return_value={'status': 'succeeded'}):
        assert runner.run('weekly', tmp_path, Path(sys.executable), progress_mode='off') == 0
    text = capsys.readouterr().out
    assert '[weekly] football_candidate' in text and '[weekly] league_candidates' in text
    assert 'TOTAL [' not in text


def test_weekly_names_and_bars_fit_80_columns(monkeypatch):
    monkeypatch.setattr('cli_progress.shutil.get_terminal_size', lambda *args: os.terminal_size((80, 24)))
    state = PipelineProgress(WEEKLY_TASKS)
    renderer = TerminalRenderer(state, io.StringIO(), heading='FOOTBALL HERITAGE - WEEKLY RETRAIN')
    lines = [renderer.task_line(task, state.clock()) for task in state.snapshot()]
    assert all(len(line) < 80 for line in lines)
    assert len({line.index('[', 7) for line in lines}) == 1
    assert all(len(re.search(r'\[([#-]+)\]', line).group(1)) == 40 for line in lines)


def test_weekly_child_work_reports_are_accepted_without_child_success(tmp_path, monkeypatch):
    path = tmp_path / 'candidate.progress.json'
    monkeypatch.setenv('FH_PROGRESS_FILE', str(path))
    monkeypatch.setenv('FH_PROGRESS_TASK', 'football_candidate')
    child = ProgressReporter.from_environment()
    child.update('football_candidate', 3, 14, 'completed fitting stages')
    state = PipelineProgress(WEEKLY_TASKS)
    state.start('football_candidate')
    ProgressReader(path, 'football_candidate', ProgressReporter(state)).poll()
    task = state.snapshot()[0]
    assert task.completed == 3 and task.total == 14 and task.status == 'RUN'


def test_training_callback_counts_only_successful_completed_stages():
    events = []
    with TrainingProgress(2, logging.getLogger(__name__), stream=io.StringIO(),
                          on_advance=lambda done, total: events.append((done, total))) as progress:
        with progress.step('first fit', 100):
            assert events == [(0, 2)]
        with pytest.raises(ValueError):
            with progress.step('failed fit', 100):
                raise ValueError('synthetic fit failure')
    assert events == [(0, 2), (1, 2)]
    assert not progress.thread.is_alive()


def test_optional_callback_failure_cannot_abort_training(caplog):
    def broken(done, total):
        raise OSError('telemetry unavailable')
    with TrainingProgress(1, logging.getLogger(__name__), stream=io.StringIO(), on_advance=broken) as progress:
        with progress.step('synthetic successful fit', 1):
            pass
    assert progress.completed == 1 and not progress.thread.is_alive()
    assert 'Optional progress callback unavailable' in caplog.text


@pytest.mark.parametrize('fail_second', [False, True])
def test_league_counts_advance_after_completed_bundle(tmp_path, monkeypatch, fail_second):
    pytest.importorskip('lightgbm')
    pytest.importorskip('xgboost')
    from models import train_football_leagues as trainer
    reporter = Mock()
    monkeypatch.setattr(sys, 'argv', ['train', '--leagues', 'PD', 'BL1', '--output-dir', str(tmp_path / 'run')])
    def train(code, history, directory, threads):
        if fail_second and code == 'BL1':
            raise ValueError('synthetic league failure')
        return {'competition_code': code}
    with patch.object(trainer, 'load_histories', return_value={'PD': list(range(1000)), 'BL1': list(range(1000))}), \
            patch.object(trainer, 'train_league', side_effect=train), \
            patch.object(trainer.ProgressReporter, 'from_environment', return_value=reporter):
        if fail_second:
            with pytest.raises(ValueError, match='synthetic league failure'):
                trainer.main()
        else:
            trainer.main()
    done = [call.args[1] for call in reporter.update.call_args_list]
    assert done == ([0, 1] if fail_second else [0, 1, 2])
    assert all(call.args[0] == 'league_candidates' and call.args[2] == 2 for call in reporter.update.call_args_list)


def test_weekly_weight_arguments_are_validated_against_weekly_names(tmp_path, monkeypatch, capsys):
    weights = tmp_path / 'weights.json'
    weights.write_text(json.dumps({'football_candidate': 2, 'league_candidates': 3}))
    monkeypatch.chdir(runner.BASE)
    monkeypatch.setattr(sys, 'argv', ['runner', 'weekly', '--dry-run', '--progress-weights', str(weights),
                                     '--training-args', '--threads', '3'])
    assert runner.main() == 0
    assert json.loads(capsys.readouterr().out)[0]['args'] == ['--threads', '3']
    weights.write_text(json.dumps({'football_fetch': 2}))
    with pytest.raises(SystemExit) as error:
        runner.main()
    assert error.value.code == 2
