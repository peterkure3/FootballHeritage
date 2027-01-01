"""Install and exercise the debug APK on one authorized physical Android device."""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid
import xml.etree.ElementTree as ET

PACKAGE = "com.footballheritage.app"
COMPONENT = PACKAGE + "/.MainActivity"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", type=Path, required=True)
    parser.add_argument("--apk", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    def adb(*command: str, timeout: int = 45) -> str:
        result = subprocess.run([str(args.adb), *command], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout)
        if result.returncode:
            raise RuntimeError(f"adb {command[0]}: {result.stderr[-1500:]}")
        return result.stdout.strip()

    observed: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            observed.append(self.path)
            if self.path == "/api/v1/me/features":
                body = {"features": {"sports": True, "betting": False}}
            elif self.path == "/api/v1/sports":
                body = {"sports": [
                    {"name": name.lower(), "display_name": name, "icon": "ball",
                     "event_count": count, "active": True, "leagues": []}
                    for name, count in [("Football", 4), ("Basketball", 2)]
                ], "total_events": 6}
            else:
                self.send_error(404)
                return
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *values: object) -> None:
            pass

    remote_xml = f"/data/local/tmp/fh-apk-ui-{uuid.uuid4().hex}.xml"

    def snapshot(name: str) -> ET.Element:
        adb("shell", "uiautomator", "dump", remote_xml)
        xml = adb("shell", "cat", remote_xml)
        (args.output / f"{name}.xml").write_text(xml, encoding="utf-8")
        return ET.fromstring(xml)

    def screenshot(name: str) -> None:
        result = subprocess.run([str(args.adb), "exec-out", "screencap", "-p"],
                                capture_output=True, timeout=20, check=True)
        (args.output / f"{name}.png").write_bytes(result.stdout)

    def wait_status(expected: str, name: str) -> ET.Element:
        for _ in range(10):
            tree = snapshot(name)
            if any(expected in node.get("text", "") or expected in node.get("content-desc", "")
                   for node in tree.iter("node")):
                return tree
            time.sleep(0.5)
        raise RuntimeError(f"UI did not display {expected!r}")

    def tap(tree: ET.Element, description: str) -> None:
        for node in tree.iter("node"):
            if node.get("content-desc") == description:
                values = [int(value) for value in re.findall(r"\d+", node.get("bounds", ""))]
                if len(values) == 4:
                    adb("shell", "input", "tap", str((values[0] + values[2]) // 2),
                        str((values[1] + values[3]) // 2))
                    return
        raise RuntimeError(f"Missing accessible control: {description}")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    port = server.server_port
    reversed_port = False
    rotation = adb("shell", "settings", "get", "system", "user_rotation")
    automatic = adb("shell", "settings", "get", "system", "accelerometer_rotation")
    report: dict = {"passed": False, "scope": "APK and GPUI/Kotlin host against synthetic fixtures", "checks": []}
    try:
        if f"tcp:{port}" in adb("reverse", "--list").split():
            raise RuntimeError("Selected reverse port is already in use")
        installed = adb("install", "-r", str(args.apk.resolve()), timeout=120)
        if "Success" not in installed:
            raise RuntimeError(f"APK installation failed: {installed}")
        report["checks"].append("install")
        worker.start()
        adb("reverse", f"tcp:{port}", f"tcp:{port}")
        reversed_port = True
        adb("shell", "am", "start", "-S", "-W", "-n", COMPONENT, "--es", "page", "developer", "--es", "backend", f"http://127.0.0.1:{port}")
        time.sleep(1)
        if not adb("shell", "pidof", PACKAGE):
            raise RuntimeError("App process exited at launch; inspect its Android crash buffer")
        tree = wait_status("2 sports available", "loaded")
        screenshot("loaded")
        report["checks"].append("Kotlin-JNI-Rust-backend catalogue flow")
        tap(tree, "Increase native touch count")
        tree = wait_status("touch count 1", "touch")
        report["checks"].append("native accessible interaction")
        tap(tree, "Search sports")
        adb("shell", "input", "text", "Football")
        tree = wait_status("search Football", "typed")
        screenshot("typed")
        adb("shell", "input", "keyevent", "4")
        report["checks"].append("Android text input to GPUI filter")
        adb("shell", "input", "keyevent", "3")
        time.sleep(1)
        adb("shell", "am", "start", "-W", "-n", COMPONENT)
        wait_status("search Football", "resumed")
        report["checks"].append("background-foreground")
        adb("shell", "settings", "put", "system", "accelerometer_rotation", "0")
        adb("shell", "settings", "put", "system", "user_rotation", "1")
        time.sleep(2)
        wait_status("search Football", "rotated")
        screenshot("rotated")
        report["checks"].append("rotation and Activity recreation")
        pid = adb("shell", "pidof", PACKAGE).split()[0]
        logs = adb("logcat", "--pid=" + pid, "-d", "-v", "brief")
        (args.output / "app-log.txt").write_text(logs, encoding="utf-8")
        if "FH_GPUI_READY" not in logs or "FH_GPUI_PANIC" in logs or "FH_SURFACE_RELEASE_TIMEOUT" in logs:
            raise RuntimeError("GPUI readiness or lifecycle log check failed")
        report["checks"].append("GPUI ready; no recorded renderer panic or surface timeout")
        report["requests"] = observed
        report["passed"] = True
    except Exception as error:
        report["error"] = str(error)
        screenshot("failure")
        raise
    finally:
        cleanup = []
        for name, value in [("accelerometer_rotation", automatic), ("user_rotation", rotation)]:
            try:
                if value == "null":
                    adb("shell", "settings", "delete", "system", name)
                else:
                    adb("shell", "settings", "put", "system", name, value)
            except Exception:
                cleanup.append(f"restore {name}")
        if reversed_port:
            try:
                adb("reverse", "--remove", f"tcp:{port}")
            except Exception:
                cleanup.append("remove reverse rule")
        try:
            adb("shell", "rm", "-f", remote_xml)
        except Exception:
            cleanup.append("remove temporary UI XML")
        if worker.is_alive():
            server.shutdown()
            worker.join(timeout=5)
        server.server_close()
        report["cleanup_errors"] = cleanup
        if cleanup:
            report["passed"] = False
        (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not report["passed"]:
        raise RuntimeError("Device verification did not complete cleanly; see report")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
