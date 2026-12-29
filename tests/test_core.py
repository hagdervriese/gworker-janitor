"""Unit tests for core models, size parsers, and configuration."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from gworker_janitor.core.command import format_bytes, parse_size_to_bytes
from gworker_janitor.core.config import JanitorConfig, load_config, save_config
from gworker_janitor.core.models import (
    CategorySummary,
    CheckResult,
    HealthReport,
    RemediationAction,
    Severity,
)


class TestSizeHelpers(unittest.TestCase):
    def test_parse_size_to_bytes_variants(self) -> None:
        self.assertEqual(parse_size_to_bytes("0B"), 0)
        self.assertEqual(parse_size_to_bytes("32M"), 32 * 1024**2)
        self.assertEqual(parse_size_to_bytes("12.02GiB"), int(round(12.02 * 1024**3)))
        self.assertEqual(parse_size_to_bytes("201.2MB"), int(round(201.2 * 1000**2)))
        self.assertEqual(parse_size_to_bytes("34.16kB"), int(round(34.16 * 1000)))
        self.assertIsNone(parse_size_to_bytes("not-a-size"))

    def test_format_bytes(self) -> None:
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(1024), "1.00 KiB")
        self.assertEqual(format_bytes(32 * 1024**2), "32.0 MiB")
        self.assertEqual(format_bytes(2.5 * 1024**3), "2.50 GiB")


class TestModelsAndConfig(unittest.TestCase):
    def test_severity_worst(self) -> None:
        self.assertEqual(Severity.worst([]), Severity.GREEN)
        self.assertEqual(Severity.worst([Severity.GREEN, Severity.YELLOW]), Severity.YELLOW)
        self.assertEqual(
            Severity.worst([Severity.GREEN, Severity.RED, Severity.YELLOW]),
            Severity.RED,
        )

    def test_report_roundtrip_and_compact_json(self) -> None:
        rem = RemediationAction(
            id="fix-1",
            title="Prune Cache",
            description="Cleans cache",
            commands=["paccache -rk2"],
            requires_root=True,
        )
        c_ok = CheckResult(
            id="arch.orphans",
            category="arch",
            title="Orphans",
            severity=Severity.GREEN,
            summary="No orphans",
            details={"verbose_data": list(range(50))},
        )
        c_warn = CheckResult(
            id="arch.cache",
            category="arch",
            title="Cache",
            severity=Severity.YELLOW,
            summary="3.1 GiB",
            details={"bytes": 3_300_000_000},
            remediations=[rem],
        )
        cat = CategorySummary.from_checks("arch", "Arch Maintenance", [c_ok, c_warn])
        report = HealthReport(
            schema_version="1.0",
            app_version="0.1.0",
            timestamp="2026-12-06T14:00:00+00:00",
            hostname="Workstation",
            kernel="6.18.66-1-lts",
            offline=False,
            scan_duration_ms=420,
            overall_severity=cat.severity,
            categories=[cat],
        )

        # Round-trip full JSON
        parsed = HealthReport.from_dict(json.loads(report.to_json()))
        self.assertEqual(parsed.overall_severity, Severity.YELLOW)
        self.assertEqual(len(parsed.all_remediations()), 1)
        self.assertEqual(parsed.counts(), {"green": 1, "yellow": 1, "red": 0})

        # Compact JSON strips verbose details on GREEN checks to save tokens
        compact = json.loads(report.to_compact_json())
        green_chk = compact["categories"][0]["checks"][0]
        warn_chk = compact["categories"][0]["checks"][1]
        self.assertNotIn("details", green_chk)
        self.assertIn("details", warn_chk)
        self.assertIn("proposed_commands", warn_chk)

    def test_config_save_and_load(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            cfg = JanitorConfig(watcher_schedule="daily", pacman_cache_warn_gib=3.5)
            save_config(cfg, path)
            loaded = load_config(path)
            self.assertEqual(loaded.watcher_schedule, "daily")
            self.assertAlmostEqual(loaded.pacman_cache_warn_gib, 3.5)

    def test_config_migrates_v1_defaults_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(
                json.dumps(
                    {
                        "pacman_cache_warn_gib": 2.0,
                        "pacman_cache_crit_gib": 5.0,
                        "snapper_warn_count": 40,
                        "snapper_crit_count": 80,
                        "watcher_schedule": "daily",
                    }
                ),
                encoding="utf-8",
            )
            loaded = load_config(path)
            self.assertEqual(loaded.config_version, 2)
            self.assertAlmostEqual(loaded.pacman_cache_warn_gib, 4.0)
            self.assertAlmostEqual(loaded.pacman_cache_crit_gib, 8.0)
            self.assertEqual(loaded.snapper_warn_count, 60)
            self.assertEqual(loaded.snapper_crit_count, 100)
            self.assertEqual(loaded.watcher_schedule, "daily")

    def test_cancel_active_readonly_commands_unblocks_worker_thread(self) -> None:
        import sys
        import threading
        import time

        from gworker_janitor.core.command import cancel_active_readonly_commands, run_readonly

        results: list[object] = []
        t_ident: list[int] = []

        def worker() -> None:
            t_ident.append(threading.get_ident())
            res = run_readonly([sys.executable, "-c", "import time; time.sleep(10)"], timeout=15.0)
            results.append(res)

        t = threading.Thread(target=worker)
        t.start()
        # Wait briefly for subprocess to spawn and register
        deadline = time.monotonic() + 2.0
        killed = 0
        while time.monotonic() < deadline and killed == 0:
            if t_ident:
                killed = cancel_active_readonly_commands(t_ident[0])
            if killed == 0:
                time.sleep(0.02)

        t.join(timeout=3.0)
        self.assertFalse(t.is_alive(), "Worker thread should exit immediately after cancellation")
        self.assertEqual(killed, 1)
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0].ok)


if __name__ == "__main__":
    unittest.main()
