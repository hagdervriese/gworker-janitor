"""Unit tests for English/German i18n coverage, CLI, notifications, and agy prompts."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from gworker_janitor.ai.agy_client import build_triage_prompt
from gworker_janitor.cli.main import format_report_text
from gworker_janitor.core.command import CommandResult
from gworker_janitor.core.i18n import (
    _CATALOG,
    detect_system_language,
    set_language,
    tr,
    tr_category,
    tr_check,
    tr_check_summary,
    tr_severity,
)
from gworker_janitor.core.models import (
    CategorySummary,
    CheckResult,
    HealthReport,
    Severity,
)
from gworker_janitor.service.watcher import send_health_notification


def _sample_report() -> HealthReport:
    chk = CheckResult(
        id="arch.orphans",
        category="arch",
        title="Orphan Packages",
        severity=Severity.YELLOW,
        summary="2 orphan packages found",
        details={"packages": ["a", "b"]},
    )
    cat = CategorySummary.from_checks("arch", "Arch Maintenance", [chk])
    return HealthReport(
        schema_version="1.0",
        app_version="0.1.0",
        timestamp="2026-12-06T15:00:00+00:00",
        hostname="Workstation",
        kernel="6.18.66-1-lts",
        offline=False,
        scan_duration_ms=250,
        overall_severity=Severity.YELLOW,
        categories=[cat],
    )


class TestI18n(unittest.TestCase):
    def tearDown(self) -> None:
        set_language("en")

    def test_german_catalog_has_all_english_keys(self) -> None:
        en_keys = set(_CATALOG["en"].keys())
        de_keys = set(_CATALOG["de"].keys())
        missing = en_keys - de_keys
        self.assertEqual(missing, set(), f"Missing German translations: {sorted(missing)}")

    def test_detect_system_language(self) -> None:
        with patch.dict(os.environ, {"LC_ALL": "", "LC_MESSAGES": "", "LANG": "de_DE.UTF-8", "LANGUAGE": ""}):
            self.assertEqual(detect_system_language(), "de")
        with patch.dict(os.environ, {"LC_ALL": "", "LC_MESSAGES": "", "LANG": "en_US.UTF-8", "LANGUAGE": ""}):
            self.assertEqual(detect_system_language(), "en")

    def test_translations_categories_checks_and_severity(self) -> None:
        set_language("de")
        self.assertEqual(tr_severity("red"), "KRIT")
        self.assertEqual(tr_category("arch", "Arch Maintenance"), "Arch-Wartung")
        self.assertEqual(tr_check("arch.orphans", "Orphan Packages"), "Verwaiste Pakete")
        self.assertEqual(tr("gui.scan_now"), "Jetzt scannen")

        set_language("en")
        self.assertEqual(tr_severity("red"), "CRIT")
        self.assertEqual(tr_category("arch", "Arch Maintenance"), "Arch Maintenance")

    def test_agy_prompt_respects_language(self) -> None:
        report = _sample_report()
        prompt_de = build_triage_prompt(report, language="de")
        prompt_en = build_triage_prompt(report, language="en")
        self.assertIn("German (Deutsch)", prompt_de)
        self.assertIn("concise English", prompt_en)

    def test_cli_and_notifications_in_german(self) -> None:
        set_language("de")
        report = _sample_report()

        text = format_report_text(report)
        self.assertIn("Gesamtstatus:", text)
        self.assertIn("Arch-Wartung", text)
        self.assertIn("Verwaiste Pakete", text)

        captured: list[list[str]] = []

        def fake_runner(args, *, timeout=8.0, env_extra=None):
            captured.append(list(args))
            return CommandResult(list(args), 0, "", "")

        self.assertTrue(send_health_notification(report, runner=fake_runner))
        self.assertIn("1 Warnung", captured[0][-2])
        self.assertIn("Verwaiste Pakete", captured[0][-1])

    def test_german_journal_ignored_summary(self) -> None:
        set_language("de")
        chk_green = CheckResult(
            id="system.journal_errors",
            category="system",
            title="Boot Journal Errors",
            severity=Severity.GREEN,
            summary="No active journal errors since boot (263 ignored)",
            details={"total_lines": 0, "unique_count": 0, "ignored_lines": 263},
        )
        self.assertIn("263 ignoriert", tr_check_summary(chk_green))

        chk_warn = CheckResult(
            id="system.journal_errors",
            category="system",
            title="Boot Journal Errors",
            severity=Severity.YELLOW,
            summary="2 error lines (1 unique) since boot (200 ignored)",
            details={"total_lines": 2, "unique_count": 1, "ignored_lines": 200},
        )
        self.assertIn("200 ignoriert", tr_check_summary(chk_warn))


if __name__ == "__main__":
    unittest.main()
