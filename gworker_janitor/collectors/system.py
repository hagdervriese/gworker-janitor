"""Layer 1 Collector: System & Logs.

Checks:
  1. Failed systemd system and user units (`systemctl --failed`)
  2. High-severity errors since last boot (`journalctl -b -p err`)
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timezone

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


def matches_ignore_pattern(message: str, patterns: Sequence[str]) -> bool:
    """Return True if a normalized journal error message matches any user ignore rule.

    Rules are case-insensitive substrings by default, or regexes when prefixed with `re:`.
    """
    low_msg = message.lower()
    for raw_pat in patterns:
        pat = raw_pat.strip()
        if not pat:
            continue
        if pat.lower().startswith("re:"):
            expr = pat[3:].strip()
            if not expr:
                continue
            try:
                if re.search(expr, message, re.IGNORECASE):
                    return True
            except re.error:
                continue
        elif pat.lower() in low_msg:
            return True
    return False


def _decode_journal_field(value: object) -> str:
    """Safely decode a journalctl JSON field (string, byte-array, or None)."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        raw = bytes(b for b in value if isinstance(b, int) and 0 <= b <= 255)
        return raw.decode("utf-8", errors="replace")
    return str(value)


def _format_realtime_usec(value: object) -> str:
    """Format journald `__REALTIME_TIMESTAMP` (microseconds since epoch) as ISO-8601."""
    try:
        usec = int(str(value))
        dt = datetime.fromtimestamp(usec / 1_000_000, tz=timezone.utc).astimezone()
        return dt.isoformat(timespec="seconds")
    except (ValueError, OSError, OverflowError):
        return ""


def _extract_stack_frames(message: str, *, max_frames: int = 6) -> list[str]:
    """Extract top stack trace frames from a systemd-coredump MESSAGE."""
    frames: list[str] = []
    for raw in message.splitlines():
        line = raw.strip()
        if line.startswith("#") and len(line) > 2 and line[1].isdigit():
            frames.append(line[:180])
            if len(frames) >= max_frames:
                break
    return frames


def _parse_journal_json_entry(obj: dict[str, object]) -> tuple[str, str, dict[str, object] | None] | None:
    """Convert one `journalctl -o json` object into (normalized_msg, sample_line, extra_meta)."""
    ident = _decode_journal_field(obj.get("SYSLOG_IDENTIFIER") or obj.get("_COMM")).strip() or "system"
    raw_msg = _decode_journal_field(obj.get("MESSAGE"))
    first_line = next((ln.strip() for ln in raw_msg.splitlines() if ln.strip()), "")
    ts = _format_realtime_usec(obj.get("__REALTIME_TIMESTAMP"))

    cd_comm = _decode_journal_field(obj.get("COREDUMP_COMM")).strip()
    cd_exe = _decode_journal_field(obj.get("COREDUMP_EXE")).strip()
    cd_cmd = " ".join(_decode_journal_field(obj.get("COREDUMP_CMDLINE")).split())
    is_coredump = ident == "systemd-coredump" or bool(cd_comm or cd_cmd)

    if is_coredump:
        headline = (
            re.sub(r"\bProcess\s+\d+\b", "Process *", first_line)
            if first_line
            else f"{cd_comm or 'process'} dumped core"
        )
        context = cd_cmd[:140] if cd_cmd else cd_exe
        suffix = f" [{context}]" if context else ""
        normalized = f"{ident}[*]: {headline}{suffix}"
        sample = f"{ts} {ident}: {first_line or headline}{suffix}".strip()

        extra: dict[str, object] = {}
        if cd_comm:
            extra["comm"] = cd_comm
        if cd_exe:
            extra["exe"] = cd_exe
        if cd_cmd:
            extra["cmdline"] = cd_cmd[:300]
        frames = _extract_stack_frames(raw_msg)
        if frames:
            extra["stack_frames"] = frames
        return normalized, sample, (extra or None)

    if not first_line:
        return None

    prefix = "kernel:" if ident == "kernel" else f"{ident}[*]:"
    normalized = f"{prefix} {first_line}"
    normalized = re.sub(r"\[\d+\]:", "[*]:", normalized)
    sample = f"{ts} {ident}: {first_line}".strip()
    return normalized, sample, None


def parse_journal_errors(
    stdout: str,
    *,
    max_groups: int = 25,
    ignore_patterns: Sequence[str] = (),
) -> dict[str, object]:
    """Group and deduplicate entries from `journalctl -b -p err` (NDJSON or short-iso)."""
    total_lines = 0
    ignored_lines = 0
    counts: Counter[str] = Counter()
    ignored_counts: Counter[str] = Counter()
    samples: dict[str, str] = {}
    coredump_meta: dict[str, dict[str, object]] = {}

    for raw in stdout.splitlines():
        line = raw.strip()
        if not line or line.startswith("-- "):
            continue

        extra: dict[str, object] | None = None
        if line.startswith("{"):
            try:
                obj = json.loads(line)
            except ValueError:
                obj = None
            if isinstance(obj, dict):
                parsed_entry = _parse_journal_json_entry(obj)
                if parsed_entry is None:
                    continue
                normalized, sample, extra = parsed_entry
            else:
                continue
        else:
            match = _JOURNAL_PREFIX_RE.match(line)
            body = match.group(1) if match else line
            normalized = re.sub(r"\[\d+\]:", "[*]:", body)
            sample = line

        if ignore_patterns and matches_ignore_pattern(normalized, ignore_patterns):
            ignored_lines += 1
            ignored_counts[normalized] += 1
            continue

        total_lines += 1
        counts[normalized] += 1
        if normalized not in samples:
            samples[normalized] = sample
        if extra and (
            normalized not in coredump_meta
            or ("stack_frames" in extra and "stack_frames" not in coredump_meta[normalized])
        ):
            coredump_meta[normalized] = extra

    top: list[dict[str, object]] = []
    for msg, cnt in counts.most_common(max_groups):
        entry: dict[str, object] = {
            "message": msg,
            "count": cnt,
            "sample": samples[msg],
        }
        if msg in coredump_meta:
            entry["coredump"] = coredump_meta[msg]
        top.append(entry)

    return {
        "total_lines": total_lines,
        "unique_count": len(counts),
        "ignored_lines": ignored_lines,
        "ignored_unique_count": len(ignored_counts),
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
        ["journalctl", "-b", "-p", "err", "--no-pager", "-o", "json", "-n", "500"],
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

    parsed = parse_journal_errors(
        res.stdout,
        ignore_patterns=cfg.journal_ignore_patterns,
    )
    total_lines = int(parsed["total_lines"])  # type: ignore[arg-type]
    unique_count = int(parsed["unique_count"])  # type: ignore[arg-type]
    ignored_lines = int(parsed["ignored_lines"])  # type: ignore[arg-type]

    if total_lines == 0:
        if ignored_lines > 0:
            summary = f"No active journal errors since boot ({ignored_lines} ignored)"
        else:
            summary = "No error-level journal entries since boot"
        return CheckResult(
            id="system.journal_errors",
            category="system",
            title="Boot Journal Errors",
            severity=Severity.GREEN,
            summary=summary,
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
    if ignored_lines > 0:
        summary += f" ({ignored_lines} ignored)"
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


def format_journal_errors_txt(
    active_errors: Sequence[dict[str, object]],
    *,
    hostname: str = "",
    kernel: str = "",
    timestamp: str | None = None,
) -> str:
    """Format active deduplicated boot journal errors as a clean plain-text report."""
    ts = timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds")
    total_occurrences = sum(int(item.get("count", 1)) for item in active_errors)
    header_host = f" — {hostname} ({kernel})" if hostname and kernel else (f" — {hostname}" if hostname else "")
    lines = [
        f"gWorker Janitor — Active Boot Journal Errors{header_host}",
        f"Exported: {ts}",
        f"Summary : {len(active_errors)} unique error(s), {total_occurrences} total line(s)",
        "=" * 78,
        "",
    ]
    for idx, item in enumerate(active_errors, start=1):
        cnt = int(item.get("count", 1))
        msg = str(item.get("message", "")).strip()
        sample = str(item.get("sample", "")).strip()
        lines.append(f"[{idx}] ({cnt}x) {msg}")
        if sample and sample != msg:
            lines.append(f"    Sample: {sample}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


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
