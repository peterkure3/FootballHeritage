"""Offline regression tests for verbose output and provider cooldown handling."""
import io
import json
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import pytest
import requests

from cli_progress import DAILY_TASKS, PipelineProgress, TerminalRenderer, plain_text
from etl.fetch_raw_data import FootballDataOrgFetcher
from scripts.pipeline_diagnostics import LiveLogReader, TASK_DESCRIPTIONS, failure_summary


def response(status, headers=None, body=''):
    result = requests.Response()
    result.status_code = status
    result.headers.update(headers or {})
    result._content = body.encode()
    result._content_consumed = True
    return result


@pytest.mark.parametrize('headers,body,expected', [
    ({'Retry-After': '12'}, '', 13),
    ({}, 'You reached your request limit. Wait 36 seconds.', 37),
    ({}, '', 61),
    ({'Retry-After': 'invalid'}, '', 61),
])
def test_provider_cooldown_then_success(headers, body, expected):
    fetcher = FootballDataOrgFetcher('test', 'https://example.invalid')
    fetcher.session = Mock()
    fetcher.session.get.side_effect = [response(429, headers, body), response(200)]
    with patch('etl.fetch_raw_data.time.sleep') as sleep:
        assert fetcher._get('unused').status_code == 200
    sleep.assert_called_once_with(expected)


def test_retries_are_bounded_and_auth_failures_are_not_retried():
    fetcher = FootballDataOrgFetcher('test', 'unused')
    fetcher.session = Mock()
    fetcher.session.get.side_effect = [response(429), response(429), response(429)]
    with patch('etl.fetch_raw_data.time.sleep') as sleep:
        assert fetcher._get('unused').status_code == 429
        assert sleep.call_count == 2
    for status in [401, 403, 500]:
        fetcher.session.get.side_effect = None
        fetcher.session.get.return_value = response(status)
        with patch('etl.fetch_raw_data.time.sleep') as sleep:
            assert fetcher._get('unused').status_code == status
            sleep.assert_not_called()


@pytest.mark.parametrize('delay', ['121', '-1', 'nan', 'inf'])
def test_excessive_or_invalid_cooldown_is_not_retried_early(delay):
    fetcher = FootballDataOrgFetcher('test', 'unused')
    fetcher.session = Mock()
    fetcher.session.get.return_value = response(429, {'Retry-After': delay})
    with patch('etl.fetch_raw_data.time.sleep') as sleep:
        assert fetcher._get('unused').status_code == 429
        sleep.assert_not_called()


def test_verbose_output_is_safe_and_only_structured_logs_are_forwarded(tmp_path):
    assert set(DAILY_TASKS) <= TASK_DESCRIPTIONS.keys()
    state = PipelineProgress(('football_fetch',))
    stream = io.StringIO()
    path = tmp_path / 'task.log'
    with TerminalRenderer(state, stream, mode='plain') as renderer:
        reader = LiveLogReader(path, 'football_fetch', renderer)
        reader.poll()  # A process has not opened its log yet.
        path.write_text(json.dumps({'level': 'INFO', 'message': 'Fetching PL'}) + '\nnot a progress contract\n')
        reader.poll()
        reader.poll()
        with path.open('a') as log:
            log.write(json.dumps({'level': 'ERROR', 'message': '401 apiKey=secret&region=uk'}) + '\n')
        reader.poll()
    text = stream.getvalue()
    assert text.count('Fetching PL') == 1
    assert 'secret' not in text and '401 apiKey=[REDACTED]' in text
    assert 'not a progress contract' not in text
    assert state.snapshot()[0].status == 'WAIT'
    assert 'secret' not in failure_summary(path)
    assert '401' in failure_summary(path)


@pytest.mark.parametrize('message', ['apiKey=secret&x=1', 'Authorization: Bearer secret',
                                  'postgresql://user:secret@host/db', 'password=secret'])
def test_terminal_redacts_credentials_and_controls(message):
    assert 'secret' not in plain_text(message + '\x1b\r\n')
    assert '\x1b' not in plain_text(message + '\x1b')


def test_failure_summary_traceback_and_bounded_live_reads(tmp_path):
    path = tmp_path / 'task.log'
    path.write_text('x' * 100000 + '\nRuntimeError: upstream unavailable\n')
    assert failure_summary(path) == 'RuntimeError: upstream unavailable'
    reader = LiveLogReader(path, 'regional', Mock())
    reader.poll()
    assert reader.offset == 65536 and len(reader.pending) <= 8192
    reader.poll()
    reader.renderer.log.assert_not_called()


def test_live_details_restore_interactive_terminal(tmp_path, monkeypatch):
    class TTY(io.StringIO):
        def isatty(self):
            return True
    monkeypatch.delenv('TERM', raising=False)
    monkeypatch.setattr('cli_progress.shutil.get_terminal_size', lambda fallback: __import__('os').terminal_size((90, 30)))
    stream = TTY()
    with pytest.raises(KeyboardInterrupt):
        with TerminalRenderer(PipelineProgress(), stream) as renderer:
            renderer.log('football_fetch', 'Fetching official fixtures')
            renderer.refresh(force=True)
            raise KeyboardInterrupt
    assert 'Fetching official fixtures' in stream.getvalue()
    assert '\x1b[?25h' in stream.getvalue()


def test_failed_subprocess_has_live_cause_and_durable_diagnostic(tmp_path):
    from scripts import run_pipeline as runner
    from cli_progress import ProgressReporter
    state = PipelineProgress(('football_fetch',))
    state.start('football_fetch')
    stream = io.StringIO()
    statement = ('import json; print(json.dumps({"level":"ERROR",'
                 '"message":"HTTP 401 apiKey=secret&source=test"})); __import__("os")._exit(7)')
    step = runner.Step('football_fetch', 'timeit', ('-n', '1', '-r', '1', statement))
    with TerminalRenderer(state, stream, mode='plain') as renderer:
        result = runner.execute(step, tmp_path, Path(sys.executable),
                                progress=ProgressReporter(state, renderer))
    assert result['exit_code'] == 7 and result['status'] == 'failed'
    assert 'HTTP 401' in result['diagnostic'] and 'secret' not in result['diagnostic']
    assert 'HTTP 401' in stream.getvalue() and 'secret' not in stream.getvalue()
