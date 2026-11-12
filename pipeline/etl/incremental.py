"""Content-addressed checkpoints for deterministic file transformations only."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path


def manifest(paths: Iterable[Path]) -> dict[str, str]:
    result = {}
    for path in sorted(set(paths)):
        with path.open('rb') as stream:
            result[str(path.resolve())] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return result


def run_checkpointed(checkpoint: Path, inputs: Callable[[], Iterable[Path]],
                     outputs: Callable[[], Iterable[Path]], action: Callable[[], None],
                     version: str) -> bool:
    """Return False only for verified identical inputs AND intact output contents.

    A failed/interrupted action never advances the checkpoint. Changed inputs during
    processing prevent publication of a checkpoint; the next run recomputes them.
    The caller must serialize writers (the daily runner already holds an OS lock).
    """
    before = {'version': version, 'inputs': manifest(inputs())}
    current_outputs = manifest(outputs())
    try:
        saved = json.loads(checkpoint.read_text(encoding='utf-8'))
        if before['inputs'] and saved == {**before, 'outputs': current_outputs} and current_outputs:
            return False
    except (OSError, ValueError, TypeError):
        pass
    action()
    after = manifest(outputs())
    # Do not bless pre-existing outputs after a no-op/empty transformation.
    if not before['inputs'] or after == current_outputs or manifest(inputs()) != before['inputs']:
        return True
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=checkpoint.parent,
                                         delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({**before, 'outputs': after}, stream, sort_keys=True, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, checkpoint)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return True
