"""Bounded diagnostic log readers. Log text never determines work percentages."""
from pathlib import Path
import json

from cli_progress import plain_text

TASK_DESCRIPTIONS = {
    'football_fetch': 'Fetch official competitions and match fixtures (football-data.org)',
    'football_odds': 'Fetch football market odds and scores (The Odds API)',
    'nba_fetch': 'Fetch NBA fixtures, odds and scores',
    'ncaab_fetch': 'Fetch college basketball odds, scores and events',
    'form': 'Refresh team form and import match history',
    'transform': 'Transform raw football responses into normalized records',
    'load': 'Load validated football records into the pipeline database',
    'schema': 'Check required database tables',
    'predictions': 'Generate match predictions using the active model',
    'regional': 'Collect bookmakers, ingest verified odds and refresh forecasts/trials',
    'backend_sync': 'Synchronize pipeline data and predictions to the backend',
    'snapshot': 'Refresh betting intelligence snapshot',
    'export': 'Write market analysis JSON, Markdown and CSV reports',
    'football_candidate': 'Train and evaluate a football model candidate',
    'league_candidates': 'Train and evaluate league model candidates',
}


def structured_message(line):
    try:
        record = json.loads(line)
        if isinstance(record, dict) and record.get('level') in {'INFO', 'WARNING', 'ERROR', 'CRITICAL'}:
            return record['level'], plain_text(record['message'])[:600]
    except (ValueError, KeyError, TypeError):
        pass
    return None


class LiveLogReader:
    """Read at most 64 KiB per poll without retaining growing logs in memory."""
    def __init__(self, path, task, renderer):
        self.path, self.task, self.renderer = path, task, renderer
        self.offset = 0
        self.pending = b''

    def poll(self):
        try:
            with self.path.open('rb') as stream:
                stream.seek(self.offset)
                chunk = stream.read(65536)
                self.offset = stream.tell()
            lines = (self.pending + chunk).split(b'\n')
            self.pending = lines.pop()[-8192:]
            records = [item for line in lines if (item := structured_message(line.decode('utf-8', errors='replace')))]
            # Preserve warnings/errors in busy batches; full output stays in the task log.
            selected = sorted(enumerate(records), key=lambda pair: pair[1][0] == 'INFO')[:8]
            for _, (level, message) in sorted(selected):
                self.renderer.log(self.task, f'{level}: {message}')
        except OSError:
            pass


def failure_summary(path):
    """Return a useful redacted cause from a bounded tail, without changing status."""
    try:
        with Path(path).open('rb') as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - 32768))
            lines = stream.read(32768).decode('utf-8', errors='replace').splitlines()
        errors = [message for line in lines if (record := structured_message(line))
                  and record[0] in {'ERROR', 'CRITICAL'} for message in [record[1]]]
        # The first concrete cause is usually more informative than the final generic failure.
        if errors:
            return errors[0]
        for line in reversed(lines):
            if 'Error:' in line or 'Exception:' in line:
                return plain_text(line)[:600]
    except OSError:
        pass
    return ''
