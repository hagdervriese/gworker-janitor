"""Mocked unit tests for System & Logs and Storage/Btrfs/Snapper collectors."""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace

from gworker_janitor.collectors.storage import (
    collect_btrfs_usage,
    collect_disk_usage,
    collect_docker_storage,
    collect_journal_disk_usage,
    collect_snapper_status,
    parse_snapper_list,
)
from gworker_janitor.collectors.system import (
    collect_failed_units,
    collect_journal_errors,
    format_journal_errors_txt,
)
from gworker_janitor.core.command import CommandResult
from gworker_janitor.core.config import JanitorConfig
from gworker_janitor.core.models import Severity


def _mock_runner(mapping: dict[tuple[str, ...], CommandResult]):
    def _run(args, *, timeout=8.0, env_extra=None):
        key = tuple(args)
        if key in mapping:
            return mapping[key]
        return CommandResult(list(args), 1, "", f"unmocked: {args}")

    return _run


BTRFS_SAMPLE = """Overall:
    Device size:                 100.00GiB
    Device allocated:             12.02GiB
    Device unallocated:           87.98GiB
    Used:                          8.51GiB
    Free (estimated):             89.94GiB      (min: 45.95GiB)

Data,single: Size:10.01GiB, Used:8.04GiB (80.39%)
Metadata,DUP: Size:1.00GiB, Used:238.23MiB (23.27%)
"""

SNAPPER_SAMPLE = """# | Type   | Pre # | Date                     | User | Cleanup  | Description
--+--------+-------+--------------------------+------+----------+------------------------
0 | single |       |                          | root |          | current
1 | pre    |       | Sun Dec  6 10:39:43 2026 | root | number   | pacman -Syu
2 | post   |     1 | Sun Dec  6 10:39:44 2026 | root | number   | google-chrome
3 | single |       | Sun Dec  6 10:54:18 2026 | root | timeline | timeline
"""


class TestSystemAndStorageCollectors(unittest.TestCase):
    def test_failed_units_green_and_red(self) -> None:
        cmd_sys = ("systemctl", "--failed", "--no-legend", "--plain", "--no-pager")
        cmd_usr = ("systemctl", "--user", "--failed", "--no-legend", "--plain", "--no-pager")

        runner_ok = _mock_runner(
            {
                cmd_sys: CommandResult(list(cmd_sys), 0, "", ""),
                cmd_usr: CommandResult(list(cmd_usr), 0, "", ""),
            }
        )
        self.assertEqual(collect_failed_units(runner_ok).severity, Severity.GREEN)

        runner_bad = _mock_runner(
            {
                cmd_sys: CommandResult(
                    list(cmd_sys), 0, "foo.service loaded failed failed Foo Daemon\n", ""
                ),
                cmd_usr: CommandResult(list(cmd_usr), 0, "", ""),
            }
        )
        res = collect_failed_units(runner_bad)
        self.assertEqual(res.severity, Severity.RED)
        self.assertIn("foo.service", res.summary)

    def test_journal_errors_deduplication(self) -> None:
        cmd = ("journalctl", "-b", "-p", "err", "--no-pager", "-o", "json", "-n", "500")
        out = (
            "2026-12-06T13:49:11+0100 Workstation kernel: amdgpu: Unsupported format RA24\n"
            "2026-12-06T13:49:12+0100 Workstation kernel: amdgpu: Unsupported format RA24\n"
            "2026-12-06T13:49:15+0100 Workstation foo[1234]: Disk timeout\n"
            "2026-12-06T13:49:16+0100 Workstation foo[5678]: Disk timeout\n"
        )
        runner = _mock_runner({cmd: CommandResult(list(cmd), 0, out, "")})
        res = collect_journal_errors(runner)
        self.assertEqual(res.severity, Severity.YELLOW)
        self.assertEqual(res.details["total_lines"], 4)
        self.assertEqual(res.details["unique_count"], 2)
        self.assertEqual(res.details["ignored_lines"], 0)

    def test_journal_errors_ignore_patterns_substring_and_regex(self) -> None:
        cmd = ("journalctl", "-b", "-p", "err", "--no-pager", "-o", "json", "-n", "500")
        out = (
            "2026-12-27T08:18:57+0100 Workstation kernel: amdgpu: Unsupported screen format RA24\n"
            "2026-12-27T08:19:12+0100 Workstation kernel: amdgpu: Unsupported screen format RA24\n"
            "2026-12-27T08:22:00+0100 Workstation p5-droid-install-kernel[123]: fatal: bad rev\n"
            "2026-12-27T08:25:00+0100 Workstation nvme0[1]: Real hardware error\n"
        )
        runner = _mock_runner({cmd: CommandResult(list(cmd), 0, out, "")})

        # Partial ignore: 3 lines ignored, 1 real error stays active (YELLOW)
        cfg_partial = JanitorConfig(
            journal_ignore_patterns=[
                "unsupported screen format ra24",
                "re:^p5-droid-install-",
                "re:[invalid-regex(",  # must not crash
            ]
        )
        res_partial = collect_journal_errors(runner, config=cfg_partial)
        self.assertEqual(res_partial.severity, Severity.YELLOW)
        self.assertEqual(res_partial.details["total_lines"], 1)
        self.assertEqual(res_partial.details["unique_count"], 1)
        self.assertEqual(res_partial.details["ignored_lines"], 3)
        self.assertIn("(3 ignored)", res_partial.summary)

        # All ignored -> GREEN with ignored count reported
        cfg_all = JanitorConfig(
            journal_ignore_patterns=[
                "Unsupported screen format RA24",
                "p5-droid-install-",
                "Real hardware error",
            ]
        )
        res_all = collect_journal_errors(runner, config=cfg_all)
        self.assertEqual(res_all.severity, Severity.GREEN)
        self.assertEqual(res_all.details["total_lines"], 0)
        self.assertEqual(res_all.details["ignored_lines"], 4)
        self.assertIn("(4 ignored)", res_all.summary)
        self.assertEqual(res_all.remediations, [])

    def test_journal_errors_json_coredump_collapses_stack_and_keeps_cmdline(self) -> None:
        cmd = ("journalctl", "-b", "-p", "err", "--no-pager", "-o", "json", "-n", "500")
        long_trace = (
            "Process 7232 (python3) of user 1000 dumped core.\n\n"
            "Stack trace of thread 31:\n"
            + "\n".join(f"#{i}  0x00007f5af009a{i:03x} frame{i} (libQt6Core.so.6 + 0x{i:x})" for i in range(40))
        )
        ndjson = "\n".join(
            [
                json.dumps(
                    {
                        "SYSLOG_IDENTIFIER": "systemd-coredump",
                        "COREDUMP_COMM": "python3",
                        "COREDUMP_EXE": "/usr/bin/python3.14",
                        "COREDUMP_CMDLINE": "python3 -m unittest tests.test_gui_smoke -v",
                        "MESSAGE": long_trace,
                        "__REALTIME_TIMESTAMP": "1798556403355846",
                    }
                ),
                json.dumps(
                    {
                        "SYSLOG_IDENTIFIER": "systemd-coredump",
                        "COREDUMP_COMM": "python3",
                        "COREDUMP_EXE": "/usr/bin/python3.14",
                        "COREDUMP_CMDLINE": "python3 -m unittest tests.test_gui_smoke -v",
                        "MESSAGE": None,  # oversized MESSAGE omitted by journald
                        "__REALTIME_TIMESTAMP": "1798556395787365",
                    }
                ),
                json.dumps(
                    {
                        "SYSLOG_IDENTIFIER": "kernel",
                        "MESSAGE": [65, 77, 68, 32, 69, 82, 82],  # byte array "AMD ERR"
                        "__REALTIME_TIMESTAMP": "1798556400000000",
                    }
                ),
            ]
        )
        runner = _mock_runner({cmd: CommandResult(list(cmd), 0, ndjson, "")})
        res = collect_journal_errors(runner)

        # Must count 3 entries (NOT 40+ stack trace lines -> stays YELLOW, never false RED!)
        self.assertEqual(res.severity, Severity.YELLOW)
        self.assertEqual(res.details["total_lines"], 3)
        self.assertLessEqual(res.details["unique_count"], 3)

        msgs = [e["message"] for e in res.details["top_errors"]]
        self.assertTrue(any("tests.test_gui_smoke" in m for m in msgs))
        self.assertTrue(any("kernel: AMD ERR" in m for m in msgs))

        # Coredump metadata & top stack frames preserved for agy triage
        cd_entry = next(e for e in res.details["top_errors"] if "coredump" in e)
        self.assertEqual(cd_entry["coredump"]["exe"], "/usr/bin/python3.14")
        self.assertEqual(len(cd_entry["coredump"]["stack_frames"]), 6)

        # Ignore pattern matching COREDUMP_CMDLINE filters both coredumps cleanly
        res_ign = collect_journal_errors(
            runner,
            config=JanitorConfig(journal_ignore_patterns=["test_gui_smoke"]),
        )
        self.assertEqual(res_ign.details["total_lines"], 1)
        self.assertEqual(res_ign.details["ignored_lines"], 2)

    def test_format_journal_errors_txt(self) -> None:
        txt = format_journal_errors_txt(
            [
                {
                    "count": 10,
                    "message": "p5-droid-install-kernel[*]: fatal: bad rev",
                    "sample": "2026-12-27T08:22:00+0100 Workstation p5-droid-install-kernel[123]: fatal: bad rev",
                }
            ],
            hostname="Workstation",
            kernel="6.18.70-1-lts",
            timestamp="2026-12-27T10:00:00+00:00",
        )
        self.assertIn("Workstation (6.18.70-1-lts)", txt)
        self.assertIn("1 unique error(s), 10 total line(s)", txt)
        self.assertIn("[1] (10x) p5-droid-install-kernel[*]: fatal: bad rev", txt)
        self.assertIn("Sample: 2026-12-27T08:22:00+0100", txt)

    def test_disk_usage_thresholds(self) -> None:
        def fake_statvfs(path: str):
            # 100 GiB total, 92 GiB used -> RED
            blocks = 100 * 1024
            free = 8 * 1024 if path == "/" else 50 * 1024
            return SimpleNamespace(f_blocks=blocks, f_bfree=free, f_bavail=free, f_frsize=1024**2)

        res = collect_disk_usage(mounts=("/",), statvfs_fn=fake_statvfs)
        self.assertEqual(res.severity, Severity.RED)
        self.assertAlmostEqual(res.details["mounts"][0]["used_percent"], 92.0)

    def test_btrfs_usage(self) -> None:
        cmd = ("btrfs", "filesystem", "usage", "/")
        runner = _mock_runner({cmd: CommandResult(list(cmd), 0, BTRFS_SAMPLE, "")})
        res = collect_btrfs_usage(runner)
        self.assertEqual(res.severity, Severity.GREEN)
        self.assertAlmostEqual(res.details["allocated_percent"], 12.0)
        self.assertAlmostEqual(res.details["metadata_used_percent"], 23.27)

    def test_snapper_list_and_thresholds(self) -> None:
        snaps = parse_snapper_list(SNAPPER_SAMPLE)
        self.assertEqual(len(snaps), 3)
        self.assertEqual(snaps[0]["id"], "1")

        cmd = ("snapper", "-c", "root", "list")
        runner = _mock_runner({cmd: CommandResult(list(cmd), 0, SNAPPER_SAMPLE, "")})
        res = collect_snapper_status(runner, config=JanitorConfig(snapper_warn_count=2, snapper_crit_count=10))
        self.assertEqual(res.severity, Severity.YELLOW)
        self.assertEqual(len(res.remediations), 1)

    def test_snapper_detects_legacy_unmanaged_pre_janitor_snapshots(self) -> None:
        legacy_table = "\n".join(
            [
                "# | Type | Pre # | Date | User | Cleanup | Description",
                "--+------+-------+------+------+---------+------------",
                "0 | single | | | root | | current",
                "3 | single | | Sun Dec 6 | root | | gWorker initial clean install",
                "13 | single | | Sun Dec 6 | root | | pre-janitor: Update",
                "15 | single | | Mon Dec 7 | root | | pre-janitor: Update",
                "20 | single | | Tue Dec 8 | root | | pre-janitor: Cache",
                "30 | single | | Wed Dec 9 | root | | pre-janitor: Chrome",
                "38 | single | | Thu Dec 10 | root | | pre-janitor: Cleanup",
            ]
        )
        cfg_out = "Key | Value\nNUMBER_LIMIT | 15\nNUMBER_LIMIT_IMPORTANT | 10\nTIMELINE_LIMIT_HOURLY | 5\n"
        runner = _mock_runner(
            {
                ("snapper", "-c", "root", "list"): CommandResult([], 0, legacy_table, ""),
                ("snapper", "-c", "root", "get-config"): CommandResult([], 0, cfg_out, ""),
            }
        )
        res = collect_snapper_status(runner)
        self.assertEqual(res.severity, Severity.YELLOW)
        self.assertEqual(res.details["unmanaged_pre_janitor_ids"], ["13", "15", "20", "30", "38"])
        self.assertEqual(res.remediations[0].id, "storage-snapper-migrate-prejanitor")
        self.assertIn("--cleanup-algorithm number", res.remediations[0].commands[0])
        self.assertNotIn(" 3 ", f" {res.remediations[0].commands[0]} ")
        self.assertFalse(res.remediations[0].requires_snapper_checkpoint)

    def test_journal_disk_usage(self) -> None:
        cmd = ("journalctl", "--disk-usage")
        runner = _mock_runner(
            {cmd: CommandResult(list(cmd), 0, "Archived and active journals take up 750.0M in the file system.\n", "")}
        )
        res = collect_journal_disk_usage(runner)
        self.assertEqual(res.severity, Severity.YELLOW)
        self.assertEqual(res.remediations[0].commands, ["journalctl --vacuum-size=200M"])

    def test_docker_storage_ndjson(self) -> None:
        cmd = ("docker", "system", "df", "--format", "{{json .}}")
        ndjson = (
            '{"Type":"Images","TotalCount":"4","Active":"1","Size":"3.5GB","Reclaimable":"2.8GB (80%)"}\n'
            '{"Type":"Containers","TotalCount":"1","Active":"1","Size":"0B","Reclaimable":"0B"}\n'
        )
        runner = _mock_runner({cmd: CommandResult(list(cmd), 0, ndjson, "")})
        res = collect_docker_storage(runner)
        self.assertEqual(res.severity, Severity.YELLOW)
        self.assertEqual(res.remediations[0].commands, ["docker system prune -a"])


if __name__ == "__main__":
    unittest.main()
