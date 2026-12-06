"""Layer 1 Collector: System & Logs.

Checks:
  1. Failed systemd system and user units (`systemctl --failed`)
  2. High-severity errors since last boot (`journalctl -b -p err`)
"""

from __future__ import annotations

import re
import time
from collections import Counter

from gworker_janitor.core.command import CommandRunner, run_readonly
from gworker_janitor.core.config import JanitorConfig
from gworker_janitor.core.models import (
    CategorySummary,
    CheckResult,
    RemediationAction,
    Severity,
)


def parse_failed_units(stdout: str) -> list[dict[str, str]]:
    """Parse `systemctl --failed --no-legend --plain --no-pager` output."""
    units: list[dict[str, str]] = []
    for raw in stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split(None, 4)
        if not parts:
            continue
        units.append(
            {
                "unit": parts[0],
                "load": parts[1] if len(parts) > 1 else "",
                "active": parts[2] if len(parts) > 2 else "",
                "sub": parts[3] if len(parts) > 3 else "",
                "description": parts[4] if len(parts) > 4 else "",
            }
        )
    return units


def collect_failed_units(runner: CommandRunner = run_readonly) -> CheckResult:
    t0 = time.monotonic()
    sys_res = runner(
        ["systemctl", "--failed", "--no-legend", "--plain", "--no-pager"],
        timeout=6.0,
    )
    usr_res = runner(
        ["systemctl", "--user", "--failed", "--no-legend", "--plain", "--no-pager"],
        timeout=6.0,
    )
    ms = int((time.monotonic() - t0) * 1000)

    if sys_res.not_found:
        return CheckResult(
            id="system.failed_units",
            category="system",
            title="Failed Systemd Units",
            severity=Severity.YELLOW,
            summary="`systemctl` not available",
            details={"error": sys_res.stderr},
            duration_ms=ms,
        )

    sys_failed = parse_failed_units(sys_res.stdout) if sys_res.ok else []
    usr_failed = parse_failed_units(usr_res.stdout) if usr_res.ok else []

    total = len(sys_failed) + len(usr_failed)
    if total == 0:
        return CheckResult(
            id="system.failed_units",
            category="system",
            title="Failed Systemd Units",
            severity=Severity.GREEN,
            summary="No failed system or user units",
            details={"system_failed": [], "user_failed": []},
            duration_ms=ms,
        )

    severity = Severity.RED if sys_failed else Severity.YELLOW
    names = [u["unit"] for u in sys_failed] + [f"user:{u['unit']}" for u in usr_failed]

    inspect_cmds: list[str] = []
    for u in sys_failed[:5]:
        inspect_cmds.append(f"systemctl status --no-pager {u['unit']}")
    for u in usr_failed[:5]:
        inspect_cmds.append(f"systemctl --user status --no-pager {u['unit']}")

    remediation = RemediationAction(
        id="system-inspect-failed-units",
        title="Inspect Failed Systemd Units",
        description="Shows detailed status and recent journal lines for each failed unit.",
        commands=inspect_cmds,
        requires_root=False,
        requires_snapper_checkpoint=False,
        interactive_only=True,
        category="system",
    )
    return CheckResult(
        id="system.failed_units",
        category="system",
        title="Failed Systemd Units",
        severity=severity,
        summary=f"{total} failed unit{'s' if total != 1 else ''}: {', '.join(names[:4])}",
        details={"system_failed": sys_failed, "user_failed": usr_failed},
        remediations=[remediation],
        duration_ms=ms,
    )


# Matches short-iso or standard journalctl prefix: "2026-12-06T13:49:11+0100 Host unit[pid]: msg"
_JOURNAL_PREFIX_RE = re.compile(
    r"^(?:\d{4}-\d{2}-\d{2}T\S+|[A-Z][a-z]{2}\s+\d+\s+\d{2}:\d{2}:\d{2})\s+\S+\s+(.*)$"
)


def parse_journal_errors(stdout: str, *, max_groups: int = 10) -> dict[str, object]:
    """Group and deduplicate error lines from `journalctl -b -p err`."""
    total_lines = 0
    counts: Counter[str] = Counter()
    samples: dict[str, str] = {}

    for raw in stdout.splitlines():
        line = raw.strip()
        if not line or line.startswith("-- "):
            continue
        total_lines += 1
        match = _JOURNAL_PREFIX_RE.match(line)
        body = match.group(1) if match else line
        # Normalize PIDs so identical messages collapse cleanly
        normalized = re.sub(r"\[\d+\]:", "[*]:", body)
        counts[normalized] += 1
        if normalized not in samples:
            samples[normalized] = line

    top = [
        {"message": msg, "count": cnt, "sample": samples[msg]}
        for msg, cnt in counts.most_common(max_groups)
    ]
    return {
        "total_lines": total_lines,
        "unique_count": len(counts),
        "top_errors": top,
    }


def collect_journal_errors(
    runner: CommandRunner = run_readonly,
    *,
    config: JanitorConfig | None = None,
) -> CheckResult:
    t0 = time.monotonic()
    cfg = config or JanitorConfig()
    res = runner(
        ["journalctl", "-b", "-p", "err", "--no-pager", "-o", "short-iso", "-n", "500"],
        timeout=6.0,
    )
    ms = int((time.monotonic() - t0) * 1000)

    if res.not_found:
        return CheckResult(
            id="system.journal_errors",
            category="system",
            title="Boot Journal Errors",
            severity=Severity.YELLOW,
            summary="`journalctl` not available",
            details={"error": res.stderr},
            duration_ms=ms,
        )

    if not res.ok:
        return CheckResult(
            id="system.journal_errors",
            category="system",
            title="Boot Journal Errors",
            severity=Severity.YELLOW,
            summary="Could not read boot journal errors",
            details={"stderr": res.stderr.strip()[:250]},
            duration_ms=ms,
        )

    parsed = parse_journal_errors(res.stdout)
    total_lines = int(parsed["total_lines"])  # type: ignore[arg-type]
    unique_count = int(parsed["unique_count"])  # type: ignore[arg-type]

    if total_lines == 0:
        return CheckResult(
            id="system.journal_errors",
            category="system",
            title="Boot Journal Errors",
            severity=Severity.GREEN,
            summary="No error-level journal entries since boot",
            details=parsed,
            duration_ms=ms,
        )

    if unique_count >= cfg.journal_err_crit_unique:
        severity = Severity.RED
    elif unique_count >= cfg.journal_err_warn_unique:
        severity = Severity.YELLOW
    else:
        severity = Severity.GREEN

    summary = (
        f"{total_lines} error line{'s' if total_lines != 1 else ''} "
        f"({unique_count} unique) since boot"
    )
    remediations: list[RemediationAction] = []
    if severity != Severity.GREEN:
        remediations.append(
            RemediationAction(
                id="system-inspect-journal-errors",
                title="View Full Boot Error Log",
                description="Opens `journalctl -b -p err` in a terminal to inspect full context.",
                commands=["journalctl -b -p err --no-pager"],
                requires_root=False,
                requires_snapper_checkpoint=False,
                interactive_only=True,
                category="system",
            )
        )

    return CheckResult(
        id="system.journal_errors",
        category="system",
        title="Boot Journal Errors",
        severity=severity,
        summary=summary,
        details=parsed,
        remediations=remediations,
        duration_ms=ms,
    )


def collect_system_category(
    *,
    runner: CommandRunner = run_readonly,
    config: JanitorConfig | None = None,
) -> CategorySummary:
    checks = [
        collect_failed_units(runner),
        collect_journal_errors(runner, config=config),
    ]
    return CategorySummary.from_checks("system", "System & Logs", checks)
