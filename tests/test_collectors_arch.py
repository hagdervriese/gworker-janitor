"""Mocked unit tests for Arch Maintenance Layer 1 collectors."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from gworker_janitor.collectors.arch import (
    collect_arch_news,
    collect_kernel_match,
    collect_orphans,
    collect_pacman_cache,
    collect_pacnew_files,
    collect_pending_updates,
)
from gworker_janitor.core.command import CommandResult
from gworker_janitor.core.config import JanitorConfig
from gworker_janitor.core.models import Severity


def _mock_runner(mapping: dict[tuple[str, ...], CommandResult]):
    def _run(args, *, timeout=8.0, env_extra=None):
        key = tuple(args)
        if key in mapping:
            return mapping[key]
        return CommandResult(list(args), 1, "", "unexpected command")

    return _run


SAMPLE_RSS = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0">
  <channel>
    <title>Arch Linux: Recent news updates</title>
    <item>
      <title>linux-firmware upgrade requires manual intervention</title>
      <link>https://archlinux.org/news/linux-firmware-manual/</link>
      <pubDate>Thu, 03 Dec 2026 12:00:00 +0000</pubDate>
      <description><![CDATA[<p>Users must run a manual step before updating.</p>]]></description>
    </item>
    <item>
      <title>Arch Linux Monthly Report</title>
      <link>https://archlinux.org/news/monthly/</link>
      <pubDate>Tue, 01 Dec 2026 10:00:00 +0000</pubDate>
      <description><![CDATA[<p>Community highlights.</p>]]></description>
    </item>
    <item>
      <title>Old breaking change requiring manual intervention</title>
      <link>https://archlinux.org/news/old/</link>
      <pubDate>Mon, 01 Jun 2026 10:00:00 +0000</pubDate>
      <description><![CDATA[<p>Old advisory outside lookback window.</p>]]></description>
    </item>
  </channel>
</rss>
"""


class TestArchCollectors(unittest.TestCase):
    def test_pending_updates_none(self) -> None:
        runner = _mock_runner({("checkupdates",): CommandResult(["checkupdates"], 2, "", "")})
        res = collect_pending_updates(runner)
        self.assertEqual(res.severity, Severity.GREEN)
        self.assertEqual(res.details["count"], 0)

    def test_pending_updates_with_kernel(self) -> None:
        out = "linux-lts 6.18.66-1 -> 6.18.67-1\nmesa 26.0.1-1 -> 26.0.2-1\n"
        runner = _mock_runner({("checkupdates",): CommandResult(["checkupdates"], 0, out, "")})
        res = collect_pending_updates(runner)
        self.assertEqual(res.severity, Severity.YELLOW)
        self.assertEqual(res.details["count"], 2)
        self.assertTrue(res.details["kernel_pending"])
        self.assertEqual(res.remediations[0].commands, ["gworker-update"])
        self.assertTrue(res.remediations[0].requires_snapper_checkpoint)

    def test_arch_news_manual_intervention_recent_is_red(self) -> None:
        now = datetime(2026, 12, 6, 14, 0, tzinfo=timezone.utc)
        res = collect_arch_news(fetch_fn=lambda _url: SAMPLE_RSS, now=now)
        self.assertEqual(res.severity, Severity.RED)
        self.assertEqual(len(res.details["interventions"]), 1)
        self.assertIn("linux-firmware", res.summary)

    def test_arch_news_offline_skips(self) -> None:
        res = collect_arch_news(offline=True)
        self.assertEqual(res.severity, Severity.GREEN)
        self.assertTrue(res.details["skipped"])

    def test_orphans_none_and_present(self) -> None:
        runner_none = _mock_runner({("pacman", "-Qdtq"): CommandResult(["pacman", "-Qdtq"], 1, "", "")})
        self.assertEqual(collect_orphans(runner_none).severity, Severity.GREEN)

        runner_some = _mock_runner(
            {("pacman", "-Qdtq"): CommandResult(["pacman", "-Qdtq"], 0, "libfoo\nlibbar\n", "")}
        )
        res = collect_orphans(runner_some)
        self.assertEqual(res.severity, Severity.YELLOW)
        self.assertEqual(res.details["packages"], ["libfoo", "libbar"])
        self.assertIn("pacman -Rns libfoo libbar", res.remediations[0].commands[0])

    def test_pacnew_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            etc = Path(tmp)
            self.assertEqual(collect_pacnew_files(etc).severity, Severity.GREEN)
            (etc / "pacman.conf.pacnew").write_text("new", encoding="utf-8")
            (etc / "sub").mkdir()
            (etc / "sub" / "foo.pacsave").write_text("old", encoding="utf-8")
            res = collect_pacnew_files(etc)
            self.assertEqual(res.severity, Severity.YELLOW)
            self.assertEqual(len(res.details["pacnew"]), 1)
            self.assertEqual(len(res.details["pacsave"]), 1)
            self.assertTrue(res.remediations[0].requires_snapper_checkpoint)

    def test_pacman_cache_thresholds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / "pkg1.pkg.tar.zst").write_bytes(b"x" * 2048)
            res_ok = collect_pacman_cache(cache, config=JanitorConfig(pacman_cache_warn_gib=1.0))
            self.assertEqual(res_ok.severity, Severity.GREEN)
            self.assertEqual(res_ok.details["files"], 1)

            # Force low warn threshold without dry-run runner
            res_warn = collect_pacman_cache(
                cache,
                config=JanitorConfig(pacman_cache_warn_gib=0.000001, pacman_cache_crit_gib=1.0),
            )
            self.assertEqual(res_warn.severity, Severity.YELLOW)
            self.assertIn("paccache -rk2", res_warn.remediations[0].commands)

            # With dry-run runner: keep-2 has 0 candidates, keep-1 saves 958 MiB -> suggests -rk1
            runner_k1 = _mock_runner(
                {
                    ("paccache", "-dk2"): CommandResult(
                        ["paccache", "-dk2"], 0, "==> no candidate packages found for pruning\n", ""
                    ),
                    ("paccache", "-duk0"): CommandResult(
                        ["paccache", "-duk0"], 0, "==> no candidate packages found for pruning\n", ""
                    ),
                    ("paccache", "-dk1"): CommandResult(
                        ["paccache", "-dk1"],
                        0,
                        "==> finished dry run: 121 candidates (disk space saved: 958.41 MiB)\n",
                        "",
                    ),
                }
            )
            res_k1 = collect_pacman_cache(
                cache,
                runner=runner_k1,
                config=JanitorConfig(pacman_cache_warn_gib=0.000001, pacman_cache_crit_gib=1.0),
            )
            self.assertEqual(res_k1.severity, Severity.YELLOW)
            self.assertEqual(res_k1.remediations[0].commands, ["paccache -rk1", "paccache -ruk0"])

            # With dry-run runner: keep-2 has 700 MiB reclaimable -> warns even if total < warn_gib
            runner_k2 = _mock_runner(
                {
                    ("paccache", "-dk2"): CommandResult(
                        ["paccache", "-dk2"],
                        0,
                        "==> finished dry run: 42 candidates (disk space saved: 700.00 MiB)\n",
                        "",
                    ),
                    ("paccache", "-duk0"): CommandResult(
                        ["paccache", "-duk0"], 0, "==> no candidate packages found for pruning\n", ""
                    ),
                }
            )
            res_k2 = collect_pacman_cache(
                cache,
                runner=runner_k2,
                config=JanitorConfig(pacman_cache_warn_gib=4.0, pacman_cache_reclaim_warn_mib=500.0),
            )
            self.assertEqual(res_k2.severity, Severity.YELLOW)
            self.assertEqual(res_k2.remediations[0].commands, ["paccache -rk2", "paccache -ruk0"])

    def test_kernel_match_and_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp)
            (mod_dir / "6.18.66-1-lts").mkdir()
            runner = _mock_runner(
                {("pacman", "-Q", "linux-lts"): CommandResult(["pacman", "-Q", "linux-lts"], 0, "linux-lts 6.18.66-1\n", "")}
            )
            ok = collect_kernel_match(runner, running_release="6.18.66-1-lts", modules_dir=mod_dir)
            self.assertEqual(ok.severity, Severity.GREEN)

            # New kernel installed (modules for old running kernel removed)
            runner_new = _mock_runner(
                {("pacman", "-Q", "linux-lts"): CommandResult(["pacman", "-Q", "linux-lts"], 0, "linux-lts 6.18.67-1\n", "")}
            )
            mismatch = collect_kernel_match(
                runner_new,
                running_release="6.18.65-1-lts",
                modules_dir=mod_dir,
            )
            self.assertEqual(mismatch.severity, Severity.YELLOW)
            self.assertTrue(mismatch.details["reboot_required"])


if __name__ == "__main__":
    unittest.main()
