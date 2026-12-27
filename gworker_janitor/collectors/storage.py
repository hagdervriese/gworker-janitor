"""Layer 1 Collector: Storage, Btrfs & Snapper.

Checks:
  1. Filesystem usage on `/boot`, `/`, `/home`
  2. Btrfs allocation & metadata usage on `/`
  3. Snapper snapshot count & timeline health
  4. Journald disk usage (`journalctl --disk-usage`)
  5. Docker reclaimable space (`docker system df`)
"""

from __future__ import annotations

import json
import os
import re
import shlex
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from gworker_janitor.core.command import (
    CommandRunner,
    format_bytes,
    parse_size_to_bytes,
    run_readonly,
)
from gworker_janitor.core.config import JanitorConfig
from gworker_janitor.core.models import (
    CategorySummary,
    CheckResult,
    RemediationAction,
    Severity,
)
from gworker_janitor.core.runtime_env import (
    is_feature_disabled,
    is_unit_missing,
    load_runtime_env,
)


def collect_disk_usage(
    mounts: Sequence[str] = ("/boot", "/", "/home"),
    *,
    config: JanitorConfig | None = None,
    statvfs_fn: Callable[[str], os.statvfs_result] = os.statvfs,
) -> CheckResult:
    t0 = time.monotonic()
    cfg = config or JanitorConfig()
    results: list[dict[str, object]] = []
    worst = Severity.GREEN

    for mount in mounts:
        if not Path(mount).exists():
            continue
        try:
            st = statvfs_fn(mount)
        except OSError:
            continue
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        used = max(0, total - (st.f_bfree * st.f_frsize))
        pct = round((used / total) * 100, 1) if total > 0 else 0.0

        warn_pct = cfg.boot_warn_percent if mount == "/boot" else cfg.disk_warn_percent
        crit_pct = cfg.boot_crit_percent if mount == "/boot" else cfg.disk_crit_percent

        if pct >= crit_pct:
            sev = Severity.RED
        elif pct >= warn_pct:
            sev = Severity.YELLOW
        else:
            sev = Severity.GREEN
        worst = Severity.worst([worst, sev])

        results.append(
            {
                "mount": mount,
                "used_bytes": used,
                "free_bytes": free,
                "total_bytes": total,
                "used_human": format_bytes(used),
                "free_human": format_bytes(free),
                "total_human": format_bytes(total),
                "used_percent": pct,
                "severity": sev.value,
            }
        )

    ms = int((time.monotonic() - t0) * 1000)
    summary_parts = [f"{r['mount']} {r['used_percent']}%" for r in results]
    summary = ", ".join(summary_parts) if summary_parts else "No target mounts found"

    return CheckResult(
        id="storage.disks",
        category="storage",
        title="Filesystem Usage",
        severity=worst,
        summary=summary,
        details={"mounts": results},
        duration_ms=ms,
    )


def parse_btrfs_usage(stdout: str) -> dict[str, object]:
    """Parse `btrfs filesystem usage /` output (works with or without -b)."""
    data: dict[str, object] = {}
    patterns = {
        "device_size": r"Device size:\s+([0-9.]+\s*[A-Za-z]*)",
        "device_allocated": r"Device allocated:\s+([0-9.]+\s*[A-Za-z]*)",
        "device_unallocated": r"Device unallocated:\s+([0-9.]+\s*[A-Za-z]*)",
        "used": r"^\s+Used:\s+([0-9.]+\s*[A-Za-z]*)",
        "free_estimated": r"Free \(estimated\):\s+([0-9.]+\s*[A-Za-z]*)",
    }
    for key, pat in patterns.items():
        m = re.search(pat, stdout, re.MULTILINE)
        if m:
            raw = m.group(1).strip()
            parsed = parse_size_to_bytes(raw)
            data[f"{key}_bytes"] = parsed
            data[f"{key}_human"] = format_bytes(parsed) if parsed is not None else raw

    # Metadata profile usage percentage, e.g. "Metadata,DUP: Size:1.00GiB, Used:238.23MiB (23.27%)"
    meta_m = re.search(r"Metadata,[^:]+:\s+Size:[^,]+,\s+Used:[^(]+\(([0-9.]+)%\)", stdout)
    if meta_m:
        data["metadata_used_percent"] = float(meta_m.group(1))

    data_m = re.search(r"Data,[^:]+:\s+Size:[^,]+,\s+Used:[^(]+\(([0-9.]+)%\)", stdout)
    if data_m:
        data["data_used_percent"] = float(data_m.group(1))

    size_b = data.get("device_size_bytes")
    alloc_b = data.get("device_allocated_bytes")
    if isinstance(size_b, int) and isinstance(alloc_b, int) and size_b > 0:
        data["allocated_percent"] = round((alloc_b / size_b) * 100, 1)

    return data


def collect_btrfs_usage(
    runner: CommandRunner = run_readonly,
    *,
    mount: str = "/",
    config: JanitorConfig | None = None,
) -> CheckResult:
    t0 = time.monotonic()
    cfg = config or JanitorConfig()
    res = runner(["btrfs", "filesystem", "usage", mount], timeout=8.0)
    ms = int((time.monotonic() - t0) * 1000)

    if res.not_found:
        return CheckResult(
            id="storage.btrfs",
            category="storage",
            title="Btrfs Allocation",
            severity=Severity.GREEN,
            summary="`btrfs` tools not installed",
            details={"available": False},
            duration_ms=ms,
        )

    if not res.ok:
        return CheckResult(
            id="storage.btrfs",
            category="storage",
            title="Btrfs Allocation",
            severity=Severity.YELLOW,
            summary=f"Could not read Btrfs usage on {mount}",
            details={"stderr": res.stderr.strip()[:250]},
            duration_ms=ms,
        )

    parsed = parse_btrfs_usage(res.stdout)
    alloc_pct = float(parsed.get("allocated_percent", 0.0))  # type: ignore[arg-type]
    unalloc_bytes = parsed.get("device_unallocated_bytes")
    meta_pct = float(parsed.get("metadata_used_percent", 0.0))  # type: ignore[arg-type]

    if alloc_pct >= cfg.btrfs_alloc_crit_percent or (
        isinstance(unalloc_bytes, int) and unalloc_bytes < 2 * 1024**3
    ):
        severity = Severity.RED
    elif alloc_pct >= cfg.btrfs_alloc_warn_percent or meta_pct >= 80.0:
        severity = Severity.YELLOW
    else:
        severity = Severity.GREEN

    alloc_h = parsed.get("device_allocated_human", "?")
    size_h = parsed.get("device_size_human", "?")
    unalloc_h = parsed.get("device_unallocated_human", "?")
    summary = f"{alloc_h} / {size_h} allocated ({alloc_pct}%), {unalloc_h} unallocated"

    return CheckResult(
        id="storage.btrfs",
        category="storage",
        title="Btrfs Allocation",
        severity=severity,
        summary=summary,
        details=parsed,
        duration_ms=ms,
    )


def parse_snapper_list(stdout: str) -> list[dict[str, str]]:
    """Parse `snapper -c root list` table output (skipping header & #0 current)."""
    snapshots: list[dict[str, str]] = []
    for raw in stdout.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        if "|" not in line and "│" not in line:
            continue
        sep = "|" if "|" in line else "│"
        cols = [c.strip() for c in line.split(sep)]
        if not cols or not cols[0].isdigit():
            continue
        snap_id = cols[0]
        if snap_id == "0":
            continue
        snapshots.append(
            {
                "id": snap_id,
                "type": cols[1] if len(cols) > 1 else "",
                "pre_id": cols[2] if len(cols) > 2 else "",
                "date": cols[3] if len(cols) > 3 else "",
                "user": cols[4] if len(cols) > 4 else "",
                "cleanup": cols[5] if len(cols) > 5 else "",
                "description": cols[6] if len(cols) > 6 else "",
            }
        )
    return snapshots


def parse_snapper_config(stdout: str) -> dict[str, str]:
    """Parse `snapper -c <cfg> get-config` key/value table."""
    cfg_map: dict[str, str] = {}
    for raw in stdout.splitlines():
        line = raw.strip()
        if not line or ("|" not in line and "│" not in line):
            continue
        sep = "|" if "|" in line else "│"
        parts = [p.strip() for p in line.split(sep, 1)]
        if len(parts) == 2 and parts[0] and parts[0] != "Key":
            cfg_map[parts[0]] = parts[1]
    return cfg_map


def _snapper_retention_ceiling(cfg_map: dict[str, str]) -> int | None:
    """Compute Snapper's steady-state snapshot ceiling from its configured limits."""
    limit_keys = (
        "NUMBER_LIMIT",
        "NUMBER_LIMIT_IMPORTANT",
        "TIMELINE_LIMIT_HOURLY",
        "TIMELINE_LIMIT_DAILY",
        "TIMELINE_LIMIT_WEEKLY",
        "TIMELINE_LIMIT_MONTHLY",
        "TIMELINE_LIMIT_QUARTERLY",
        "TIMELINE_LIMIT_YEARLY",
    )
    total = 0
    found_any = False
    for key in limit_keys:
        val = cfg_map.get(key, "")
        if not val:
            continue
        # Handle range syntax like "5-15" -> take upper bound
        m = re.findall(r"\d+", val)
        if m:
            total += int(m[-1])
            found_any = True
    return total if found_any else None


def collect_snapper_status(
    runner: CommandRunner = run_readonly,
    *,
    config: JanitorConfig | None = None,
) -> CheckResult:
    t0 = time.monotonic()
    cfg = config or JanitorConfig()
    res = runner(["snapper", "-c", cfg.snapper_config, "list"], timeout=8.0)

    if res.not_found:
        return CheckResult(
            id="storage.snapper",
            category="storage",
            title="Snapper Snapshots",
            severity=Severity.YELLOW,
            summary="`snapper` not installed",
            details={"available": False},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    if not res.ok:
        return CheckResult(
            id="storage.snapper",
            category="storage",
            title="Snapper Snapshots",
            severity=Severity.RED,
            summary=f"Snapper config '{cfg.snapper_config}' unavailable",
            details={"stderr": res.stderr.strip()[:250]},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    snaps = parse_snapper_list(res.stdout)
    count = len(snaps)

    # Inspect live Snapper retention config so normal retention never triggers false warnings
    cfg_res = runner(["snapper", "-c", cfg.snapper_config, "get-config"], timeout=5.0)
    snapper_cfg_map = parse_snapper_config(cfg_res.stdout) if cfg_res.ok else {}
    configured_ceiling = _snapper_retention_ceiling(snapper_cfg_map)

    effective_warn = cfg.snapper_warn_count
    effective_crit = cfg.snapper_crit_count
    if configured_ceiling is not None:
        effective_warn = max(effective_warn, configured_ceiling + 15)
        effective_crit = max(effective_crit, effective_warn + 30)

    # Detect legacy pre-janitor checkpoints created without a cleanup algorithm
    unmanaged_janitor = [
        s
        for s in snaps
        if not s.get("cleanup") and s.get("description", "").startswith("pre-janitor:")
    ]
    unmanaged_janitor_ids = [s["id"] for s in unmanaged_janitor]

    ms = int((time.monotonic() - t0) * 1000)

    if count >= effective_crit:
        severity = Severity.RED
    elif count >= effective_warn or len(unmanaged_janitor_ids) >= 5:
        severity = Severity.YELLOW
    else:
        severity = Severity.GREEN

    newest_date = snaps[-1]["date"] if snaps else ""
    oldest_date = snaps[0]["date"] if snaps else ""

    remediations: list[RemediationAction] = []
    safe_cfg = shlex.quote(cfg.snapper_config)

    if len(unmanaged_janitor_ids) >= 5:
        id_list = " ".join(unmanaged_janitor_ids)
        modify_cmd = (
            f"bash -c 'for id in {id_list}; do "
            f"snapper -c {safe_cfg} modify --cleanup-algorithm number \"$id\"; done'"
        )
        remediations.append(
            RemediationAction(
                id="storage-snapper-migrate-prejanitor",
                title=(
                    f"Enable Auto-Rotation on {len(unmanaged_janitor_ids)} Old "
                    "pre-janitor Snapshots & Prune"
                ),
                description=(
                    "Assigns Snapper's `number` cleanup algorithm to legacy unmanaged "
                    "`pre-janitor:` snapshots (leaving your initial baseline snapshot untouched) "
                    "and runs Snapper cleanup."
                ),
                commands=[
                    modify_cmd,
                    f"snapper -c {safe_cfg} cleanup number",
                    f"snapper -c {safe_cfg} cleanup timeline",
                ],
                requires_root=True,
                requires_snapper_checkpoint=False,
                category="storage",
            )
        )
    elif severity != Severity.GREEN:
        remediations.append(
            RemediationAction(
                id="storage-snapper-cleanup",
                title="Run Snapper Timeline & Number Cleanup",
                description="Applies configured Snapper retention rules to prune old snapshots.",
                commands=[
                    f"snapper -c {safe_cfg} cleanup timeline",
                    f"snapper -c {safe_cfg} cleanup number",
                ],
                requires_root=True,
                requires_snapper_checkpoint=False,
                category="storage",
            )
        )

    summary = f"{count} snapshot{'s' if count != 1 else ''} in '{cfg.snapper_config}'"
    if unmanaged_janitor_ids:
        summary += f" ({len(unmanaged_janitor_ids)} unmanaged pre-janitor)"

    return CheckResult(
        id="storage.snapper",
        category="storage",
        title="Snapper Snapshots",
        severity=severity,
        summary=summary,
        details={
            "config": cfg.snapper_config,
            "count": count,
            "configured_ceiling": configured_ceiling,
            "effective_warn_threshold": effective_warn,
            "unmanaged_pre_janitor_count": len(unmanaged_janitor_ids),
            "unmanaged_pre_janitor_ids": unmanaged_janitor_ids,
            "oldest_date": oldest_date,
            "newest_date": newest_date,
            "recent": snaps[-5:],
        },
        remediations=remediations,
        duration_ms=ms,
    )


def parse_journal_disk_usage(stdout: str) -> int | None:
    """Parse `journalctl --disk-usage` -> bytes."""
    m = re.search(r"take up\s+([0-9.]+\s*[KMGTPE]?i?B|[0-9.]+\s*[KMGTPEB])", stdout, re.IGNORECASE)
    if not m:
        return None
    return parse_size_to_bytes(m.group(1))


def collect_journal_disk_usage(
    runner: CommandRunner = run_readonly,
    *,
    config: JanitorConfig | None = None,
) -> CheckResult:
    t0 = time.monotonic()
    cfg = config or JanitorConfig()
    res = runner(["journalctl", "--disk-usage"], timeout=6.0)
    ms = int((time.monotonic() - t0) * 1000)

    if res.not_found or not res.ok:
        return CheckResult(
            id="storage.journal",
            category="storage",
            title="Journald Disk Usage",
            severity=Severity.YELLOW,
            summary="Could not check journald disk usage",
            details={"stderr": res.stderr.strip()[:250]},
            duration_ms=ms,
        )

    used_bytes = parse_journal_disk_usage(res.stdout)
    if used_bytes is None:
        return CheckResult(
            id="storage.journal",
            category="storage",
            title="Journald Disk Usage",
            severity=Severity.YELLOW,
            summary="Could not parse journald usage output",
            details={"raw": res.stdout.strip()},
            duration_ms=ms,
        )

    used_mib = used_bytes / (1024**2)
    if used_mib >= cfg.journal_crit_mib:
        severity = Severity.RED
    elif used_mib >= cfg.journal_warn_mib:
        severity = Severity.YELLOW
    else:
        severity = Severity.GREEN

    remediations: list[RemediationAction] = []
    if severity != Severity.GREEN:
        remediations.append(
            RemediationAction(
                id="storage-vacuum-journal",
                title="Vacuum Systemd Journal to 200 MiB",
                description="Removes archived journal logs until total size is under 200 MiB.",
                commands=["journalctl --vacuum-size=200M"],
                requires_root=True,
                requires_snapper_checkpoint=False,
                category="storage",
            )
        )

    return CheckResult(
        id="storage.journal",
        category="storage",
        title="Journald Disk Usage",
        severity=severity,
        summary=f"Journals occupy {format_bytes(used_bytes)}",
        details={"bytes": used_bytes, "human": format_bytes(used_bytes)},
        remediations=remediations,
        duration_ms=ms,
    )


def parse_docker_df_json(stdout: str) -> list[dict[str, object]]:
    """Parse NDJSON output of `docker system df --format '{{json .}}'`."""
    rows: list[dict[str, object]] = []
    for raw in stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        obj = json.loads(line)
        size_raw = str(obj.get("Size", "0B"))
        reclaim_raw = str(obj.get("Reclaimable", "0B")).split()[0]
        rows.append(
            {
                "type": str(obj.get("Type", "")),
                "total": str(obj.get("TotalCount", "0")),
                "active": str(obj.get("Active", "0")),
                "size_raw": size_raw,
                "size_bytes": parse_size_to_bytes(size_raw) or 0,
                "reclaimable_raw": str(obj.get("Reclaimable", "0B")),
                "reclaimable_bytes": parse_size_to_bytes(reclaim_raw) or 0,
            }
        )
    return rows


def collect_docker_storage(
    runner: CommandRunner = run_readonly,
    *,
    config: JanitorConfig | None = None,
    runtime_env: dict[str, str] | None = None,
) -> CheckResult | None:
    if is_feature_disabled(runtime_env, "GWORKER_INSTALL_DOCKER"):
        return None
    if is_unit_missing(runner, "docker.service"):
        return None

    t0 = time.monotonic()
    cfg = config or JanitorConfig()
    res = runner(["docker", "system", "df", "--format", "{{json .}}"], timeout=8.0)
    ms = int((time.monotonic() - t0) * 1000)

    if res.not_found:
        return CheckResult(
            id="storage.docker",
            category="storage",
            title="Docker Storage",
            severity=Severity.GREEN,
            summary="Docker not installed",
            details={"available": False},
            duration_ms=ms,
        )

    if not res.ok:
        return CheckResult(
            id="storage.docker",
            category="storage",
            title="Docker Storage",
            severity=Severity.YELLOW,
            summary="Docker daemon unreachable or permission denied",
            details={"stderr": res.stderr.strip()[:250]},
            duration_ms=ms,
        )

    try:
        rows = parse_docker_df_json(res.stdout)
    except ValueError as exc:
        return CheckResult(
            id="storage.docker",
            category="storage",
            title="Docker Storage",
            severity=Severity.YELLOW,
            summary="Could not parse `docker system df` output",
            details={"error": str(exc)},
            duration_ms=ms,
        )

    total_bytes = sum(int(r["size_bytes"]) for r in rows)  # type: ignore[arg-type]
    reclaim_bytes = sum(int(r["reclaimable_bytes"]) for r in rows)  # type: ignore[arg-type]
    reclaim_gib = reclaim_bytes / (1024**3)

    if reclaim_gib >= cfg.docker_reclaim_crit_gib:
        severity = Severity.RED
    elif reclaim_gib >= cfg.docker_reclaim_warn_gib:
        severity = Severity.YELLOW
    else:
        severity = Severity.GREEN

    remediations: list[RemediationAction] = []
    if severity != Severity.GREEN:
        remediations.append(
            RemediationAction(
                id="storage-docker-prune",
                title="Prune Unused Docker Images & Cache",
                description="Removes dangling/unused images, stopped containers, and build cache (preserves volumes).",
                commands=["docker system prune -a"],
                requires_root=False,
                requires_snapper_checkpoint=False,
                interactive_only=True,
                category="storage",
            )
        )

    return CheckResult(
        id="storage.docker",
        category="storage",
        title="Docker Storage",
        severity=severity,
        summary=f"{format_bytes(total_bytes)} used, {format_bytes(reclaim_bytes)} reclaimable",
        details={
            "total_bytes": total_bytes,
            "reclaimable_bytes": reclaim_bytes,
            "total_human": format_bytes(total_bytes),
            "reclaimable_human": format_bytes(reclaim_bytes),
            "breakdown": rows,
        },
        remediations=remediations,
        duration_ms=ms,
    )


def collect_storage_category(
    *,
    runner: CommandRunner = run_readonly,
    config: JanitorConfig | None = None,
    runtime_env: dict[str, str] | None = None,
) -> CategorySummary:
    env = runtime_env if runtime_env is not None else load_runtime_env()
    raw_checks: list[CheckResult | None] = [
        collect_disk_usage(config=config),
        collect_btrfs_usage(runner, config=config),
        collect_snapper_status(runner, config=config),
        collect_journal_disk_usage(runner, config=config),
        collect_docker_storage(runner, config=config, runtime_env=env),
    ]
    checks = [c for c in raw_checks if c is not None]
    return CategorySummary.from_checks("storage", "Storage, Btrfs & Snapper", checks)
