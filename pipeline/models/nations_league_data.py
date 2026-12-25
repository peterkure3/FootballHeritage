"""Verified Nations League captures shared by training and read-only reports."""
import hashlib
import json
from pathlib import Path

import pandas as pd

from config import RAW_DATA_DIR
from models.data import canonical_matches


def load_capture(path: Path) -> dict:
    manifest = json.loads((path/'manifest.json').read_text(encoding='utf-8'))
    raw = (path/'dataset.json').read_bytes()
    if manifest.get('competition') != 'UNL' or manifest.get('schema_version') != 1:
        raise ValueError('Unexpected Nations League capture identity')
    if hashlib.sha256(raw).hexdigest() != manifest.get('dataset_sha256'):
        raise ValueError('Nations League dataset checksum mismatch')
    return json.loads(raw)


def load_history(root: Path = RAW_DATA_DIR/'nations_league') -> pd.DataFrame:
    frames = []
    for manifest in sorted(root.glob('*/manifest.json')):
        if json.loads(manifest.read_text(encoding='utf-8')).get('status') != 'complete':
            continue
        data = load_capture(manifest.parent)
        rows = [r for r in data['events'] if r.get('status') == 'FINISHED'
                and r.get('competition') == 'UNL']
        if rows:
            frames.append(pd.DataFrame(rows))
    if not frames:
        return pd.DataFrame()
    history = canonical_matches(frames)
    # Date-only scores become eligible only on the following UTC day.
    return history[history.date.lt(pd.Timestamp.now(tz='UTC').normalize())].reset_index(drop=True)
