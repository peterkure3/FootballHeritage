"""Run the producer database and all workers in one small container.

One container keeps idle memory low and lets the budget guard meter everything.
Work starts only when ``<state>/ENABLED`` exists, so source data can be restored
first. See deploy/railway/README.md.
"""

from __future__ import annotations

import calendar
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
LINKS = {
    "data": BASE / "data",
    "models": BASE / "models/model_store",
    "logs": BASE / "logs",
}
WORKERS = {
    "publisher": ["-m", "sync.scheduler"],
    "gateway": ["-m", "sync.gateway"],
    "jobs": ["-m", "scripts.cloud_worker"],
}
REQUIRED = (
    "SYNC_PUBLISHER_DATABASE_URL",
    "SYNC_GATEWAY_DATABASE_URL",
    "SYNC_GATEWAY_STREAM_ID",
    "SYNC_MODEL_VERSION",
)
# Collected evidence that is written every cycle and never read back as input.
PRUNE = {
    "data/raw/sportsbooks": 7,
    "data/raw/nba_public": 7,
    "logs/automation": 14,
}
PG_BIN = Path(os.getenv("FH_PG_BIN", "/usr/lib/postgresql/17/bin"))
CGROUP = Path("/sys/fs/cgroup")
APP_ID = 10001
MONTH_SECONDS = 30 * 86400
MINIMUM_FREE_BYTES = 400 * 1024**2
# Railway bills file cache as memory, so idle cache is worth releasing.
MAXIMUM_CACHE_BYTES = 200 * 1024**2


def log(event: str, **fields) -> None:
    print(
        json.dumps({"at": datetime.now(UTC).isoformat(), "event": event, **fields}),
        flush=True,
    )


def period_start(now: datetime, reset_day: int) -> str:
    """First day of the current billing period, clamped for short months."""

    def anchor(year: int, month: int) -> datetime:
        day = min(reset_day, calendar.monthrange(year, month)[1])
        return datetime(year, month, day, tzinfo=UTC)

    start = anchor(now.year, now.month)
    if now < start:
        year, month = (
            (now.year - 1, 12) if now.month == 1 else (now.year, now.month - 1)
        )
        start = anchor(year, month)
    return start.date().isoformat()


class Budget:
    """Estimate this container's Railway usage and persist it across restarts."""

    def __init__(
        self,
        path: Path,
        limit: float,
        reset_day: int = 1,
        cpu_rate: float = 20.0,
        memory_rate: float = 10.0,
    ):
        self.path, self.limit, self.reset_day = path, limit, reset_day
        self.cpu_rate, self.memory_rate = cpu_rate, memory_rate
        self.previous: tuple[float, float] | None = None
        try:
            self.state = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.state = {}

    def add(
        self, now: datetime, clock: float, cpu_seconds: float, memory: int
    ) -> float:
        period = period_start(now, self.reset_day)
        if self.state.get("period") != period:
            self.state = {"period": period, "cpu_usd": 0.0, "memory_usd": 0.0}
        if self.previous is not None:
            elapsed = max(0.0, clock - self.previous[0])
            used = max(0.0, cpu_seconds - self.previous[1])
            self.state["cpu_usd"] += used * self.cpu_rate / MONTH_SECONDS
            self.state["memory_usd"] += (
                elapsed * (memory / 1024**3) * self.memory_rate / MONTH_SECONDS
            )
        self.previous = (clock, cpu_seconds)
        return self.spent

    @property
    def spent(self) -> float:
        return self.state.get("cpu_usd", 0.0) + self.state.get("memory_usd", 0.0)

    def save(self) -> None:
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.state), encoding="utf-8")
        os.replace(temporary, self.path)

    def allowed(self, enabled: bool) -> set[str]:
        """Stop collection at 85% so page requests can use the remainder."""
        if not enabled or self.spent >= self.limit:
            return set()
        if self.spent >= self.limit * 0.85:
            return {"publisher", "gateway"}
        return set(WORKERS)


def container_usage(root: Path = CGROUP) -> tuple[float, int]:
    stats = dict(
        line.split() for line in (root / "cpu.stat").read_text().splitlines() if line
    )
    return int(stats["usage_usec"]) / 1e6, int((root / "memory.current").read_text())


def cached_bytes(root: Path = CGROUP) -> int:
    for line in (root / "memory.stat").read_text().splitlines():
        if line.startswith("file "):
            return int(line.split()[1])
    return 0


def release_cache(state: Path) -> int:
    """Drop clean cached pages of files on the volume; no data is changed."""
    released = 0
    for directory, _, names in os.walk(state):
        for name in names:
            try:
                descriptor = os.open(
                    os.path.join(directory, name),
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                )
            except OSError:
                continue  # Files can disappear while jobs run.
            try:
                os.posix_fadvise(descriptor, 0, 0, os.POSIX_FADV_DONTNEED)
                released += 1
            except OSError:
                pass  # Not a regular file.
            finally:
                os.close(descriptor)
    return released


def prune(state: Path, now: float, rules: dict[str, int] = PRUNE) -> int:
    """Remove old run directories, always keeping the newest one."""
    removed = 0
    for relative, days in rules.items():
        root = state / relative
        if not root.is_dir():
            continue
        runs = sorted(
            (p for p in root.iterdir() if p.is_dir() and not p.is_symlink()),
            key=lambda p: p.stat().st_mtime,
        )
        for path in runs[:-1]:
            if now - path.stat().st_mtime > days * 86400:
                shutil.rmtree(path, ignore_errors=True)
                removed += 1
    return removed


def prepare(state: Path) -> None:
    """Point the application's writable folders at the volume, then drop root."""
    for name, target in LINKS.items():
        (state / name).mkdir(parents=True, exist_ok=True)
        if target.is_symlink():
            continue
        if target.exists():
            target.rmdir()  # The image ships these empty; never discard content.
        target.symlink_to(state / name, target_is_directory=True)
    if os.geteuid() == 0:
        subprocess.run(["chown", "-R", f"{APP_ID}:{APP_ID}", str(state)], check=True)
        os.setgroups([])
        os.setgid(APP_ID)
        os.setuid(APP_ID)
        os.environ["HOME"] = "/home/app"


class Database:
    """Producer PostgreSQL, reachable only from inside this container."""

    def __init__(self, state: Path):
        self.directory = state / "postgres"
        self.process: subprocess.Popen | None = None

    def start(self) -> None:
        fresh = not (self.directory / "PG_VERSION").exists()
        if fresh:
            subprocess.run(
                [PG_BIN / "initdb", "-D", self.directory, "-U", "postgres"],
                +["--auth=trust", "--encoding=UTF8", "--locale=C.UTF-8"],
                check=True,
                stdout=subprocess.DEVNULL,
            )
        settings = {
            "listen_addresses": "127.0.0.1",
            "unix_socket_directories": "/tmp",
            "shared_buffers": "48MB",
            "max_connections": "30",
            "max_wal_size": "256MB",
            "jit": "off",
            "timezone": "UTC",
        }
        command = [str(PG_BIN / "postgres"), "-D", str(self.directory)]
        for key, value in settings.items():
            command += ["-c", f"{key}={value}"]
        # Its own session, so a stop signal reaches the workers first.
        self.process = subprocess.Popen(command, start_new_session=True)
        for _ in range(120):
            if self.process.poll() is not None:
                raise RuntimeError("Producer database stopped during startup")
            ready = subprocess.run(
                [PG_BIN / "pg_isready", "-q", "-h", "127.0.0.1", "-U", "postgres"],
                check=False,
            )
            if ready.returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("Producer database did not become ready")
        if fresh:
            for statement in (
                "CREATE ROLE fh_producer LOGIN",
                "CREATE DATABASE football_betting OWNER fh_producer",
                "CREATE DATABASE football_heritage OWNER fh_producer",
            ):
                subprocess.run(
                    [PG_BIN / "psql", "-h", "127.0.0.1", "-U", "postgres", "-q"]
                    + ["-v", "ON_ERROR_STOP=1", "-c", statement],
                    check=True,
                )
        log("database_ready", initialized=fresh)

    def stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)  # PostgreSQL fast shutdown.
            self.process.wait(timeout=30)


class Worker:
    def __init__(self, name: str, command: list[str], environment: dict[str, str]):
        self.name, self.command, self.environment = name, command, environment
        self.process: subprocess.Popen | None = None
        self.failures, self.started, self.retry_at = 0, 0.0, 0.0

    def ensure(self, clock: float) -> None:
        if self.process is not None:
            code = self.process.poll()
            if code is None:
                return
            self.process = None
            self.failures = 1 if clock - self.started > 600 else self.failures + 1
            self.retry_at = clock + min(600, 5 * 2**self.failures)
            log("worker_exited", worker=self.name, code=code, failures=self.failures)
        if clock >= self.retry_at:
            self.process = subprocess.Popen(
                self.command, cwd=BASE, env=self.environment, start_new_session=True
            )
            self.started = clock
            log("worker_started", worker=self.name)

    def stop(self, grace: float = 30) -> None:
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait()
        self.process = None
        self.failures, self.retry_at = 0, 0.0
        log("worker_stopped", worker=self.name)


def worker_environment(name: str, source: dict[str, str]) -> dict[str, str]:
    """Give each worker only its own hosted database credential."""
    local = "postgresql://fh_producer@127.0.0.1:5432/"
    environment = {
        key: value
        for key, value in source.items()
        if key not in {"SYNC_PUBLISHER_DATABASE_URL", "SYNC_GATEWAY_DATABASE_URL"}
    }
    environment.update(
        DB_HOST="127.0.0.1",
        DB_PORT="5432",
        DB_USER="fh_producer",
        DB_PASSWORD="",
        DATABASE_URL=local + "football_betting",
        PIPELINE_DATABASE_URL=local + "football_betting",
        HERITAGE_DATABASE_URL=local + "football_heritage",
        BACKEND_DATABASE_URL=local + "football_heritage",
    )
    if name == "publisher":
        environment["SYNC_LOCAL_DATABASE_URL"] = local + "football_betting"
        environment["SYNC_NEON_DATABASE_URL"] = source["SYNC_PUBLISHER_DATABASE_URL"]
    elif name == "gateway":
        environment["SYNC_NEON_DATABASE_URL"] = source["SYNC_GATEWAY_DATABASE_URL"]
    if name != "gateway":
        environment.pop("SYNC_WAKE_TOKEN", None)
    return environment


def job_arguments() -> list[str]:
    # A failed cycle often means a source had no prices. Retrying it every few
    # minutes, as on an owned machine, would spend the budget on nothing.
    return [
        "--market-seconds",
        os.getenv("FH_MARKET_SECONDS", "21600"),
        "--retry-seconds",
        os.getenv("FH_RETRY_SECONDS", "21600"),
    ]


def main() -> int:
    missing = [name for name in REQUIRED if not os.getenv(name)]
    if missing:
        print("Missing settings: " + ", ".join(missing), file=sys.stderr)
        return 2
    state = Path(os.getenv("FH_STATE_DIR", "/state"))
    budget_limit = float(os.getenv("FH_BUDGET_USD", "4.25"))
    prepare(state)
    container_usage()  # Refuse to run unmetered if the counters are unavailable.
    budget = Budget(
        state / "budget.json", budget_limit, int(os.getenv("FH_BUDGET_RESET_DAY", "1"))
    )
    stop = threading.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop.set())
    database = Database(state)
    workers = {
        name: Worker(
            name,
            [
                sys.executable,
                "-u",
                *command,
                *(job_arguments() if name == "jobs" else []),
            ],
            worker_environment(name, dict(os.environ)),
        )
        for name, command in WORKERS.items()
    }
    allowed: set[str] | None = None
    maintain_at = report_at = cache_at = 0.0
    try:
        while not stop.is_set():
            clock = time.monotonic()
            spent = budget.add(datetime.now(UTC), clock, *container_usage())
            enabled = (state / "ENABLED").exists()
            current = budget.allowed(enabled)
            free = shutil.disk_usage(state).free
            if free < MINIMUM_FREE_BYTES:
                current.discard("jobs")  # Keep room for the database itself.
            if current != allowed:
                log(
                    "workers_allowed",
                    workers=sorted(current),
                    enabled=enabled,
                    spent_usd=round(spent, 4),
                    limit_usd=budget_limit,
                    free_gb=round(free / 1024**3, 2),
                )
                allowed = current
            over_budget = spent >= budget_limit
            for name, worker in workers.items():
                if name not in current:
                    worker.stop()
            if over_budget:
                database.stop()
            elif database.process is None or database.process.poll() is not None:
                database.start()
            for name in current:
                workers[name].ensure(clock)
            if clock >= maintain_at:
                log("maintenance", removed=prune(state, time.time()))
                maintain_at = clock + 21600
            if clock >= cache_at:
                if cached_bytes() > MAXIMUM_CACHE_BYTES:
                    release_cache(state)
                cache_at = clock + 60
            if clock >= report_at:
                budget.save()
                log(
                    "budget",
                    limit_usd=budget_limit,
                    free_gb=round(free / 1024**3, 2),
                    **budget.state,
                )
                report_at = clock + 300
            stop.wait(5)
    finally:
        for worker in workers.values():
            worker.stop()
        database.stop()
        budget.save()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
