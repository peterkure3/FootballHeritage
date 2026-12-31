"""Run the ARM64 shared-client probe on an authorized phone against local fixtures.

This verifies transport/decoding, not a live backend, Android UI, or JNI host.
Only the unique temporary binary and this invocation's reverse rule are removed.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--device", default=None)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.adb.is_file() or not args.binary.is_file():
        parser.error("adb and the built Android probe must exist")
    adb = [str(args.adb.resolve())]
    if args.device:
        adb += ["-s", args.device]

    def run(*command: str, timeout: int = 45) -> str:
        result = subprocess.run(
            [*adb, *command], capture_output=True, text=True, timeout=timeout, check=True
        )
        return result.stdout.strip()

    if run("get-state") != "device":
        raise RuntimeError("Authorize exactly one phone, or select it with --device")
    observed: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            observed.append(self.path)
            if self.path == "/api/v1/me/features":
                body = {"features": {"sports": True, "betting": False}}
            elif self.path == "/api/v1/sports":
                body = {
                    "sports": [{
                        "name": "basketball", "display_name": "Basketball", "icon": "ball",
                        "event_count": 2, "active": True,
                        "leagues": [{"name": "NBA", "sport": "basketball",
                                     "event_count": 2, "upcoming_events": 2}],
                    }],
                    "total_events": 2,
                }
            else:
                self.send_error(404)
                return
            encoded = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, format: str, *values: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    remote = f"/data/local/tmp/fh-core-probe-{uuid.uuid4().hex}"
    port = server.server_port
    reversed_port = False
    uploaded = False
    report = {"scope": "Android native core against loopback fixtures; not live API or UI", "passed": False}
    try:
        if f"tcp:{port}" in run("reverse", "--list").split():
            raise RuntimeError("Selected port already has an ADB reverse rule; left it unchanged")
        report["android_api"] = run("shell", "getprop", "ro.build.version.sdk")
        report["abis"] = run("shell", "getprop", "ro.product.cpu.abilist")
        report["page_size"] = run("shell", "getconf", "PAGE_SIZE")
        worker.start()
        run("reverse", f"tcp:{port}", f"tcp:{port}")
        reversed_port = True
        # Mark ownership before push so even a partial upload is cleaned up.
        uploaded = True
        run("push", str(args.binary.resolve()), remote)
        run("shell", "chmod", "700", remote)
        output = run("shell", remote, "--loopback", f"http://127.0.0.1:{port}")
        report["probe_output"] = output
        report["requests"] = observed
        if output.splitlines() != ["features: 1 enabled of 2", "sports: 1; events: 2"]:
            raise RuntimeError("Unexpected native probe output")
        if observed != ["/api/v1/me/features", "/api/v1/sports"]:
            raise RuntimeError("Native probe did not use the expected backend paths")
        report["passed"] = True
    finally:
        cleanup_errors = []
        if uploaded:
            try:
                run("shell", "rm", "-f", remote)
            except (subprocess.SubprocessError, OSError):
                cleanup_errors.append("temporary probe removal failed")
        if reversed_port:
            try:
                run("reverse", "--remove", f"tcp:{port}")
            except (subprocess.SubprocessError, OSError):
                cleanup_errors.append("temporary reverse rule removal failed")
        if worker.is_alive():
            server.shutdown()
            worker.join(timeout=5)
        server.server_close()
        report["cleanup_errors"] = cleanup_errors
        if cleanup_errors:
            report["passed"] = False
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not report["passed"]:
        raise RuntimeError("Android verification failed; see report")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
