"""Resolve the isolated scraping interpreter on Windows and Linux hosts."""
import os
from pathlib import Path


def scraping_python() -> Path:
    configured = os.getenv('FH_SCRAPING_PYTHON')
    if configured:
        return Path(configured)
    relative = 'Scripts/python.exe' if os.name == 'nt' else 'bin/python'
    return Path(__file__).resolve().parent / '.venv-scrapling' / relative
