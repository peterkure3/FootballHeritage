"""Command-line preflight for basketball event-window leakage research."""
from __future__ import annotations

import argparse
import json
import hashlib
from pathlib import Path

import pandas as pd

from models.pbp_leakage_audit import audit


def _read(path: Path) -> pd.DataFrame:
    return pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", type=Path, required=True)
    parser.add_argument("--lineups", type=Path)
    parser.add_argument("--revisions", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    report = audit(_read(arguments.windows), _read(arguments.lineups) if arguments.lineups else None,
                   _read(arguments.revisions) if arguments.revisions else None)
    report["inputs"] = {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                        for path in [arguments.windows, arguments.lineups, arguments.revisions] if path is not None}
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    raise SystemExit(0 if report["passed"] else 1)
