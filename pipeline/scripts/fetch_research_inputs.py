"""Capture permitted public research files with retrieval times and SHA-256 hashes."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import urllib.request
import base64


SOURCES = {
    "drop_projections.json": "https://thedropcoverage.com/data/projections.json",
    "drop_games.json": "https://thedropcoverage.com/data/games.json",
    "hib_daily.json": "https://raw.githubusercontent.com/lumahoops/hoop-impact-bench/main/live/snapshots/daily/2026-11-07.json",
    "hib_protocol.md": "https://raw.githubusercontent.com/lumahoops/hoop-impact-bench/main/live/PROTOCOL.md",
    "hib_data_license.txt": "https://raw.githubusercontent.com/lumahoops/hoop-impact-bench/main/LICENSE-DATA",
    "openrapm.csv": "https://raw.githubusercontent.com/lumahoops/hoop-impact-bench/main/ratings/openrapm.csv",
    "openrapm_license.txt": "https://raw.githubusercontent.com/lumahoops/hoop-impact-bench/main/ratings/OPENRAPM_LICENSE.txt",
    "openrapm_current.json": "https://raw.githubusercontent.com/bbstats/openrapm/main/docs/data/ratings.json",
    "nba_players.csv": "https://raw.githubusercontent.com/lumahoops/hoop-impact-bench/main/live/data/players_2026-27.csv",
}


def capture(output: Path, names: list[str] | None = None) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("Use a new capture directory to preserve previous snapshots")

    def fetch(item: tuple[str, str]) -> tuple[str, dict]:
        name, url = item
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "FootballHeritage-Research/1.0"})
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = response.read()
                metadata = {"url": url, "retrieved_at": datetime.now(timezone.utc).isoformat(),
                            "sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload),
                            "last_modified": response.headers.get("Last-Modified"), "status": response.status}
            (output / name).write_bytes(payload)
            return name, metadata
        except Exception as error:
            if url.startswith("https://raw.githubusercontent.com/"):
                parts = url.removeprefix("https://raw.githubusercontent.com/").split("/", 3)
                api = f"https://api.github.com/repos/{parts[0]}/{parts[1]}/contents/{parts[3]}?ref={parts[2]}"
                try:
                    with urllib.request.urlopen(api, timeout=30) as response:
                        record = json.load(response)
                    payload = base64.b64decode(record["content"])
                    (output / name).write_bytes(payload)
                    return name, {"url": url, "transport_url": api, "git_blob_sha": record["sha"],
                                  "retrieved_at": datetime.now(timezone.utc).isoformat(),
                                  "sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload), "status": 200}
                except Exception as fallback_error:
                    return name, {"url": url, "error": str(error), "fallback_error": str(fallback_error)}
            return name, {"url": url, "error": str(error)}

    with ThreadPoolExecutor(max_workers=3) as executor:
        sources = dict(executor.map(fetch, [(name, url) for name, url in SOURCES.items() if names is None or name in names]))
    manifest = {"sources": sources, "attribution": {
        "drop_coverage": "Drop Coverage: https://thedropcoverage.com (public JSON reuse with link; https://thedropcoverage.com/api.html and /terms.html)",
        "hib": "Hoop Impact Bench: https://github.com/lumahoops/hoop-impact-bench (CC BY 4.0 data; provider-specific restrictions may apply)"},
        "note": "Retrieval time is observed availability, not an invented historical publication timestamp."}
    (output / "capture.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--only", nargs="+", choices=list(SOURCES))
    args = parser.parse_args()
    print(json.dumps(capture(args.output, args.only), indent=2))
