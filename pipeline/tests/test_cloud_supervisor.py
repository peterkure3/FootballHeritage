"""The single-container host must respect its budget and never lose state."""

import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from scripts import cloud_supervisor as supervisor

NOW = datetime(2026, 12, 25, tzinfo=UTC)
GIB = 1024**3


class BudgetTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "budget.json"

    def test_prices_one_vcpu_and_one_gib_for_a_month(self):
        budget = supervisor.Budget(self.path, 100)
        budget.add(NOW, 0, 0, GIB)
        month = supervisor.MONTH_SECONDS
        self.assertAlmostEqual(budget.add(NOW, month, month, GIB), 30)

    def test_spending_survives_restart_and_counter_reset(self):
        budget = supervisor.Budget(self.path, 4)
        budget.add(NOW, 100, 50, GIB)
        spent = budget.add(NOW, 1100, 1050, GIB)
        budget.save()
        restored = supervisor.Budget(self.path, 4)
        self.assertAlmostEqual(restored.add(NOW, 5, 1, GIB), spent)
        self.assertGreater(restored.add(NOW, 105, 2, GIB), spent)

    def test_new_billing_period_starts_from_zero(self):
        budget = supervisor.Budget(self.path, 4, reset_day=4)
        budget.add(NOW, 0, 0, GIB)
        self.assertGreater(budget.add(NOW, 1000, 1000, GIB), 0)
        later = datetime(2027, 1, 4, tzinfo=UTC)
        self.assertLess(budget.add(later, 1005, 1000, GIB), 0.0001)
        self.assertEqual(budget.state["period"], "2027-01-04")

    def test_collection_stops_before_requests_and_then_everything(self):
        budget = supervisor.Budget(self.path, 4)
        for spent, expected in (
            (0, {"publisher", "gateway", "jobs"}),
            (3.5, {"publisher", "gateway"}),
            (4, set()),
        ):
            budget.state = {"cpu_usd": spent, "memory_usd": 0}
            self.assertEqual(budget.allowed(True), expected)
            self.assertEqual(budget.allowed(False), set())

    def test_period_is_clamped_in_short_months(self):
        march = datetime(2027, 3, 1, tzinfo=UTC)
        self.assertEqual(supervisor.period_start(march, 31), "2027-02-28")
        january = datetime(2027, 1, 2, tzinfo=UTC)
        self.assertEqual(supervisor.period_start(january, 4), "2026-12-04")


class HostTests(unittest.TestCase):
    def test_reads_container_counters(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "cpu.stat").write_text("usage_usec 2500000\nuser_usec 1\n")
            (root / "memory.current").write_text("1048576\n")
            self.assertEqual(supervisor.container_usage(root), (2.5, 1048576))

    def test_reads_cached_file_memory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "memory.stat").write_text("anon 5\nfile 4096\nfile_mapped 7\n")
            self.assertEqual(supervisor.cached_bytes(root), 4096)

    @unittest.skipUnless(hasattr(os, "posix_fadvise"), "Linux only")
    def test_releasing_cache_keeps_file_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "data.bin"
            path.parent.mkdir()
            path.write_bytes(b"evidence")
            (path.parent / "link").symlink_to(path)
            self.assertEqual(supervisor.release_cache(Path(directory)), 1)
            self.assertEqual(path.read_bytes(), b"evidence")

    def test_prune_keeps_recent_and_newest_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            now = 100 * 86400
            for name, age in (("a", 30), ("b", 20), ("c", 10)):
                (root / "runs" / name).mkdir(parents=True)
                stamp = now - age * 86400
                os.utime(root / "runs" / name, (stamp, stamp))
            self.assertEqual(supervisor.prune(root, now, {"runs": 15, "none": 1}), 2)
            self.assertEqual([p.name for p in (root / "runs").iterdir()], ["c"])
            self.assertEqual(supervisor.prune(root, now, {"runs": 1}), 0)

    def test_workers_receive_only_their_own_hosted_credential(self):
        source = {
            "SYNC_PUBLISHER_DATABASE_URL": "publisher-secret",
            "SYNC_GATEWAY_DATABASE_URL": "gateway-secret",
        }
        environments = {
            name: supervisor.worker_environment(name, source)
            for name in supervisor.WORKERS
        }
        self.assertNotIn("gateway-secret", environments["publisher"].values())
        self.assertNotIn("publisher-secret", environments["gateway"].values())
        self.assertFalse(
            {"publisher-secret", "gateway-secret"} & set(environments["jobs"].values())
        )
        for environment in environments.values():
            self.assertIn("@127.0.0.1:", environment["DATABASE_URL"])

    def test_missing_settings_stop_startup(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(supervisor.main(), 2)

    def test_crashed_worker_backs_off(self):
        worker = supervisor.Worker("gateway", ["python"], {})
        with patch.object(supervisor.subprocess, "Popen") as popen:
            popen.return_value.poll.return_value = 1
            worker.ensure(100)
            worker.ensure(105)
            worker.ensure(110)
            self.assertEqual(popen.call_count, 1)
            worker.ensure(116)
            self.assertEqual(popen.call_count, 2)


if __name__ == "__main__":
    unittest.main()
