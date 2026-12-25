"""Serve the built frontend on an isolated port for a bounded k6 HTML smoke."""
from __future__ import annotations

import subprocess
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def main() -> int:
    executable = ROOT / '.release/performance-k6/k6-v1.0.0-windows-amd64/k6.exe'
    if not executable.is_file() or not (ROOT / 'frontend/dist/index.html').is_file():
        raise SystemExit('Requires the verified local k6 binary and npm --prefix frontend run build')
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(QuietHandler, directory=str(ROOT / 'frontend/dist')))
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        return subprocess.run([str(executable), 'run', '--quiet', '--no-usage-report',
                               '-e', 'SCENARIO=homepage', '-e', f'WEB_URL=http://127.0.0.1:{server.server_port}',
                               '--summary-export', str(ROOT / '.release/performance-k6-homepage.json'),
                               str(ROOT / 'scripts/performance/load.js')],
                              cwd=ROOT, timeout=45, check=False).returncode
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


if __name__ == '__main__':
    raise SystemExit(main())
