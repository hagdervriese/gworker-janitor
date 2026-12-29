"""Mocked unit tests for Layer 2 `agy` Co-Pilot, Remediation Executor, and Quiet Watcher."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from gworker_janitor.ai.agy_client import (
    AgyStatus,
    build_agy_login_konsole_command,
    build_konsole_handoff_command,
    build_triage_prompt,
    check_agy_auth,
    collect_pacnew_diff,
    parse_agy_envelope,
    run_agy_triage,
)
from gworker_janitor.core.command import CommandResult
from gworker_janitor.core.config import JanitorConfig
from gworker_janitor.core.models import (
    CategorySummary,
    CheckResult,
    HealthReport,
    RemediationAction,
    Severity,
)
from gworker_janitor.service.executor import (
    build_execution_plan,
    execute_plan,
    render_konsole_script,
)
from gworker_janitor.service.watcher import (
    render_service_unit,
    render_timer_unit,
    send_health_notification,
)


def _sample_report(severity: Severity = Severity.YELLOW) -> HealthReport:
    chk = CheckResult(
        id="arch.orphans",
        category="arch",
        title="Orphan Packages",
        severity=severity,
        summary="2 orphan packages found" if severity != Severity.GREEN else "No orphan packages",
        details={"packages": ["libfoo", "libbar"]} if severity != Severity.GREEN else {},
    )
    cat = CategorySummary.from_checks("arch", "Arch Maintenance", [chk])
    return HealthReport(
        schema_version="1.0",
        app_version="0.1.0",
        timestamp="2026-12-06T14:00:00+00:00",
        hostname="Workstation",
        kernel="6.18.66-1-lts",
        offline=False,
        scan_duration_ms=300,
        overall_severity=severity,
        categories=[cat],
    )


class TestAgyClient(unittest.TestCase):
    def test_parse_agy_structured_envelope(self) -> None:
        envelope = {
            "conversation_id": "abc-123",
            "status": "SUCCESS",
            "duration_seconds": 3.4,
            "usage": {"total_tokens": 950},
            "response": "{}",
            "structured_output": {
                "headline": "Workstation is mostly healthy with 2 orphan packages.",
                "overall_assessment": "Only minor Arch housekeeping is needed.",
                "findings": [
                    {
                        "check_id": "arch.orphans",
                        "severity": "yellow",
                        "explanation": "Two unused dependencies remain.",
                        "recommendation": "Remove with pacman -Rns.",
                    }
                ],
                "proposed_fixes": [
                    {
                        "title": "Remove Orphans",
                        "description": "Clean up unused packages.",
                        "commands": ["pacman -Rns libfoo libbar"],
                        "requires_root": True,
                        "requires_snapper_checkpoint": True,
                        "interactive_only": True,
                    }
                ],
            },
        }
        res = parse_agy_envelope(json.dumps(envelope))
        self.assertTrue(res.ok)
        self.assertEqual(res.conversation_id, "abc-123")
        self.assertEqual(len(res.findings), 1)
        self.assertEqual(len(res.proposed_fixes), 1)
        self.assertTrue(res.proposed_fixes[0].requires_snapper_checkpoint)

    def test_parse_agy_auth_error(self) -> None:
        res = parse_agy_envelope("", "Error: authentication required")
        self.assertFalse(res.ok)
        self.assertTrue(res.auth_required)
        self.assertIn("authenticated", res.error or "")

        env_err = json.dumps({"status": "ERROR", "error": "Please sign in to continue"})
        res2 = parse_agy_envelope(env_err)
        self.assertFalse(res2.ok)
        self.assertTrue(res2.auth_required)

    def test_check_agy_auth_states_and_login_command(self) -> None:
        base = AgyStatus(available=True, binary_path="/home/hag/.local/bin/agy", version="1.6.5")

        # 1. Signed out -> authenticated=False
        signed_out = check_agy_auth(
            base,
            runner=lambda args, **kw: CommandResult(
                list(args),
                1,
                "",
                "Error: Please sign in to view account usage. Launch the CLI without arguments to sign in.\n",
            ),
        )
        self.assertIs(signed_out.authenticated, False)

        # 2. Signed in -> authenticated=True
        signed_in = check_agy_auth(
            base,
            runner=lambda args, **kw: CommandResult(list(args), 0, '{"quota": {}}\n', ""),
        )
        self.assertIs(signed_in.authenticated, True)

        # 3. Network/offline error -> authenticated=None (never falsely nags offline)
        offline = check_agy_auth(
            base,
            runner=lambda args, **kw: CommandResult(
                list(args), 1, "", "dial tcp: lookup cloudcode: no such host\n"
            ),
        )
        self.assertIsNone(offline.authenticated)

        # 4. Login Konsole command passes bash -n syntax check
        cmd = build_agy_login_konsole_command(
            agy_binary="/home/hag/.local/bin/agy",
            konsole_binary="/usr/bin/konsole",
            language="de",
        )
        self.assertEqual(cmd[0], "/usr/bin/konsole")
        self.assertIn("bash", cmd)
        proc = subprocess.run(["bash", "-n"], input=cmd[-1], text=True, capture_output=True, check=False)
        self.assertEqual(proc.returncode, 0, f"bash -n failed: {proc.stderr}\n{cmd[-1]}")

    def test_run_agy_triage_uses_official_flags(self) -> None:
        seen_cmds: list[list[str]] = []

        with tempfile.TemporaryDirectory() as tmp:
            fake_agy = Path(tmp) / "agy"
            fake_agy.write_text("#!/bin/sh\n", encoding="utf-8")
            fake_agy.chmod(0o755)

            def fake_runner(args, *, timeout=8.0, env_extra=None):
                seen_cmds.append(list(args))
                if "--version" in args:
                    return CommandResult(list(args), 0, "1.5.25\n", "")
                payload = {
                    "conversation_id": "conv-42",
                    "status": "SUCCESS",
                    "structured_output": {
                        "headline": "All good",
                        "overall_assessment": "Minor warning.",
                        "findings": [],
                        "proposed_fixes": [],
                    },
                }
                return CommandResult(list(args), 0, json.dumps(payload), "")

            cfg = JanitorConfig(agy_binary=str(fake_agy), agy_timeout_seconds=60, agy_effort="low")
            res = run_agy_triage(_sample_report(), config=cfg, runner=fake_runner)
            self.assertTrue(res.ok)
            self.assertEqual(res.conversation_id, "conv-42")

            triage_cmd = seen_cmds[-1]
            self.assertIn("-p", triage_cmd)
            self.assertIn("--output-format", triage_cmd)
            self.assertIn("json", triage_cmd)
            self.assertIn("--json-schema", triage_cmd)
            self.assertIn("--disable-slash-commands", triage_cmd)
            self.assertIn("--print-timeout", triage_cmd)
            self.assertIn("60s", triage_cmd)

    def test_pacnew_diff_and_konsole_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "mkinitcpio.conf"
            pacnew = Path(tmp) / "mkinitcpio.conf.pacnew"
            base.write_text("HOOKS=(base udev)\n", encoding="utf-8")
            pacnew.write_text("HOOKS=(base systemd)\n", encoding="utf-8")
            diff = collect_pacnew_diff(pacnew)
            self.assertIn("-HOOKS=(base udev)", diff)
            self.assertIn("+HOOKS=(base systemd)", diff)

        cmd_resume = build_konsole_handoff_command(
            conversation_id="conv-99",
            agy_binary="/home/hag/.local/bin/agy",
            konsole_binary="/usr/bin/konsole",
        )
        self.assertEqual(cmd_resume[-2:], ["--conversation", "conv-99"])

        cmd_new = build_konsole_handoff_command(
            _sample_report(),
            agy_binary="/home/hag/.local/bin/agy",
            konsole_binary="/usr/bin/konsole",
        )
        self.assertIn("-i", cmd_new)


class TestExecutorAndWatcher(unittest.TestCase):
    def test_executor_creates_snapper_checkpoint_and_refuses_unconfirmed(self) -> None:
        action = RemediationAction(
            id="arch-orphans",
            title="Remove Orphans",
            description="Removes unused deps",
            commands=["pacman -Rns libfoo"],
            requires_root=True,
            requires_snapper_checkpoint=True,
        )
        plan = build_execution_plan([action], create_snapper_checkpoint=True)
        self.assertIsNotNone(plan.snapper_checkpoint_command)
        self.assertIn("--cleanup-algorithm number", plan.snapper_checkpoint_command or "")
        self.assertIn("pre-janitor:", plan.snapper_checkpoint_command or "")
        self.assertIn("pacman -Rns libfoo", plan.render_preview())

        # Cleanup-only root action (requires_snapper_checkpoint=False) must NOT create a snapshot
        cleanup = RemediationAction(
            id="storage-snapper-cleanup",
            title="Run Snapper Cleanup",
            description="Prunes old snapshots",
            commands=["snapper -c root cleanup number"],
            requires_root=True,
            requires_snapper_checkpoint=False,
        )
        cleanup_plan = build_execution_plan([cleanup], create_snapper_checkpoint=True)
        self.assertIsNone(cleanup_plan.snapper_checkpoint_command)

        # Guardrail: must refuse execution without confirmed=True
        res = execute_plan(plan, confirmed=False)
        self.assertFalse(res.ok)
        self.assertIn("confirmation", res.stderr.lower())

    def test_konsole_script_with_single_quotes_passes_bash_syntax_check(self) -> None:
        action = RemediationAction(
            id="storage-snapper-migrate-prejanitor",
            title="Enable Auto-Rotation on Old pre-janitor Snapshots & Prune",
            description="Assigns number cleanup algorithm.",
            commands=[
                "bash -c 'for id in 13 15 20; do snapper -c root modify --cleanup-algorithm number \"$id\"; done'",
                "snapper -c root cleanup number",
            ],
            requires_root=True,
            requires_snapper_checkpoint=False,
        )
        guarded = RemediationAction(
            id="agy-check-udev",
            title="Inspect Udev Rule",
            description="Guarded file inspection.",
            commands=[
                "if [ -f /etc/udev/rules.d/51-android-pixel5.rules ]; then cat /etc/udev/rules.d/51-android-pixel5.rules; else echo 'Not present'; fi"
            ],
            requires_root=True,
            requires_snapper_checkpoint=False,
        )
        plan = build_execution_plan([action, guarded], create_snapper_checkpoint=True)
        script = render_konsole_script(plan)
        self.assertIn("sudo bash -c ", script)
        proc = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True, check=False)
        self.assertEqual(proc.returncode, 0, f"bash -n failed: {proc.stderr}\n{script}")

    def test_konsole_script_continues_after_nonfatal_action_error(self) -> None:
        a1 = RemediationAction(
            id="stale-file",
            title="Inspect Missing File",
            description="Simulates already-cleaned file",
            commands=["cat /nonexistent_gworker_janitor_test_file_12345"],
            requires_root=False,
        )
        a2 = RemediationAction(
            id="second-step",
            title="Second Independent Action",
            description="Should still run cleanly",
            commands=["echo SECOND_STEP_OK"],
            requires_root=False,
        )
        plan = build_execution_plan([a1, a2], create_snapper_checkpoint=False)
        script = render_konsole_script(plan)
        proc = subprocess.run(["bash", "-c", script], text=True, capture_output=True, check=False)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("[WARN] Inspect Missing File exited with status", proc.stdout)
        self.assertIn("SECOND_STEP_OK", proc.stdout)
        self.assertIn("Finished with 1 step(s)", proc.stdout)

    def test_triage_prompt_mentions_historical_journal_and_guarded_commands(self) -> None:
        prompt = build_triage_prompt(_sample_report())
        self.assertIn("historical", prompt)
        self.assertIn("idempotent", prompt)

    def test_watcher_units_and_silent_on_green(self) -> None:
        svc = render_service_unit("/home/hag/Apps/gworker-janitor.AppImage watch --notify")
        self.assertIn("Type=oneshot", svc)
        self.assertIn("watch --notify", svc)

        tmr = render_timer_unit("weekly")
        self.assertIn("OnCalendar=weekly", tmr)
        self.assertIn("Persistent=true", tmr)

        called: list[list[str]] = []

        def fake_runner(args, *, timeout=8.0, env_extra=None):
            called.append(list(args))
            return CommandResult(list(args), 0, "", "")

        # Silent when Green
        self.assertFalse(send_health_notification(_sample_report(Severity.GREEN), runner=fake_runner))
        self.assertEqual(called, [])

        # Fires notify-send on Yellow/Red
        self.assertTrue(send_health_notification(_sample_report(Severity.YELLOW), runner=fake_runner))
        self.assertEqual(called[0][0], "notify-send")
        self.assertIn("--urgency=normal", called[0])


if __name__ == "__main__":
    unittest.main()
