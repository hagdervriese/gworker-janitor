"""Layer 1 Collector: Arch Linux Maintenance.

Checks:
  1. Pending official package updates (`checkupdates`)
  2. Arch News RSS manual-intervention warnings
  3. Orphan packages (`pacman -Qdtq`)
  4. `.pacnew` / `.pacsave` files under `/etc`
  5. Pacman package cache size (`/var/cache/pacman/pkg`)
  6. Running vs. installed `linux-lts` kernel mismatch (reboot required)
"""

from __future__ import annotations

import email.utils
import os
import platform
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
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

ARCH_NEWS_RSS_URL = "https://archlinux.org/feeds/news/"

_INTERVENTION_RE = re.compile(
    r"manual\s+intervention|intervention\s+required|action\s+required|"
    r"requires?\s+manual|breaking\s+change|before\s+upgrading|before\s+updating",
    re.IGNORECASE,
)


def default_http_get(url: str, timeout: float = 6.0) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "gworker-janitor/0.1 (+https://github.com/hagdervriese/gworker-janitor)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return resp.read().decode("utf-8", errors="replace")


def parse_checkupdates_output(stdout: str) -> list[dict[str, str]]:
    """Parse lines like 'linux-lts 6.18.66-1 -> 6.18.67-1'."""
    updates: list[dict[str, str]] = []
    for raw in stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) >= 4 and parts[2] == "->":
            updates.append({"package": parts[0], "old": parts[1], "new": parts[3]})
        else:
            updates.append({"package": parts[0], "old": "", "new": ""})
    return updates


def collect_pending_updates(
    runner: CommandRunner = run_readonly,
    *,
    offline: bool = False,
) -> CheckResult:
    t0 = time.monotonic()
    if offline:
        return CheckResult(
            id="arch.updates",
            category="arch",
            title="Pending Arch Updates",
            severity=Severity.GREEN,
            summary="Skipped in offline mode",
            details={"skipped": True, "reason": "offline"},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    res = runner(["checkupdates"], timeout=15.0)
    ms = int((time.monotonic() - t0) * 1000)

    if res.not_found:
        return CheckResult(
            id="arch.updates",
            category="arch",
            title="Pending Arch Updates",
            severity=Severity.YELLOW,
            summary="`checkupdates` (pacman-contrib) not installed",
            details={"error": res.stderr},
            duration_ms=ms,
        )

    # checkupdates exits 2 when there are 0 updates
    if res.returncode == 2 and not res.stdout.strip():
        return CheckResult(
            id="arch.updates",
            category="arch",
            title="Pending Arch Updates",
            severity=Severity.GREEN,
            summary="System packages are up to date",
            details={"count": 0, "packages": []},
            duration_ms=ms,
        )

    if res.returncode != 0:
        return CheckResult(
            id="arch.updates",
            category="arch",
            title="Pending Arch Updates",
            severity=Severity.YELLOW,
            summary="Could not check upstream updates (network or mirror error)",
            details={"returncode": res.returncode, "stderr": res.stderr.strip()[:300]},
            duration_ms=ms,
        )

    updates = parse_checkupdates_output(res.stdout)
    count = len(updates)
    if count == 0:
        return CheckResult(
            id="arch.updates",
            category="arch",
            title="Pending Arch Updates",
            severity=Severity.GREEN,
            summary="System packages are up to date",
            details={"count": 0, "packages": []},
            duration_ms=ms,
        )

    kernel_pending = any(u["package"].startswith("linux") for u in updates)
    summary = f"{count} package update{'s' if count != 1 else ''} available"
    if kernel_pending:
        summary += " (includes kernel)"

    remediation = RemediationAction(
        id="arch-run-gworker-update",
        title="Run gWorker Unified Update",
        description="Updates Arch packages (protected by Snapper), Chrome, Portainer, and appima apps.",
        commands=["gworker-update"],
        requires_root=True,
        requires_snapper_checkpoint=True,
        interactive_only=True,
        category="arch",
    )
    return CheckResult(
        id="arch.updates",
        category="arch",
        title="Pending Arch Updates",
        severity=Severity.YELLOW,
        summary=summary,
        details={
            "count": count,
            "kernel_pending": kernel_pending,
            "packages": updates[:50],
            "truncated": count > 50,
        },
        remediations=[remediation],
        duration_ms=ms,
    )


def parse_arch_news_rss(
    xml_text: str,
    *,
    now: datetime | None = None,
    lookback_days: int = 45,
) -> list[dict[str, object]]:
    """Parse Arch News RSS and return recent items with intervention flags."""
    now_dt = now or datetime.now(timezone.utc)
    cutoff = now_dt - timedelta(days=lookback_days)
    items: list[dict[str, object]] = []

    root = ET.fromstring(xml_text)
    for item in root.findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        desc = (item.findtext("description") or "").strip()
        # Strip simple HTML tags for clean matching
        desc_plain = re.sub(r"<[^>]+>", " ", desc)

        pub_dt: datetime | None = None
        if pub_raw:
            try:
                pub_dt = email.utils.parsedate_to_datetime(pub_raw)
                if pub_dt.tzinfo is None:
                    pub_dt = pub_dt.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                pub_dt = None

        if pub_dt is not None and pub_dt < cutoff:
            continue

        haystack = f"{title}\n{desc_plain}"
        manual = bool(_INTERVENTION_RE.search(haystack))
        age_days = int((now_dt - pub_dt).total_seconds() // 86400) if pub_dt else None

        items.append(
            {
                "title": title,
                "link": link,
                "published": pub_dt.isoformat() if pub_dt else pub_raw,
                "age_days": age_days,
                "manual_intervention": manual,
            }
        )
    return items


def collect_arch_news(
    *,
    offline: bool = False,
    config: JanitorConfig | None = None,
    fetch_fn: Callable[[str], str] = default_http_get,
    now: datetime | None = None,
) -> CheckResult:
    t0 = time.monotonic()
    cfg = config or JanitorConfig()
    if offline:
        return CheckResult(
            id="arch.news",
            category="arch",
            title="Arch Linux News",
            severity=Severity.GREEN,
            summary="Skipped in offline mode",
            details={"skipped": True, "reason": "offline"},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    try:
        xml_text = fetch_fn(ARCH_NEWS_RSS_URL)
        recent = parse_arch_news_rss(
            xml_text,
            now=now,
            lookback_days=cfg.arch_news_lookback_days,
        )
    except (urllib.error.URLError, OSError, ET.ParseError, TimeoutError) as exc:
        return CheckResult(
            id="arch.news",
            category="arch",
            title="Arch Linux News",
            severity=Severity.YELLOW,
            summary="Could not fetch Arch News RSS",
            details={"error": str(exc)[:250]},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    interventions = [i for i in recent if i["manual_intervention"]]
    ms = int((time.monotonic() - t0) * 1000)

    if not interventions:
        return CheckResult(
            id="arch.news",
            category="arch",
            title="Arch Linux News",
            severity=Severity.GREEN,
            summary=f"No manual-intervention advisories in the last {cfg.arch_news_lookback_days} days",
            details={"recent_count": len(recent), "interventions": []},
            duration_ms=ms,
        )

    newest_age = min(
        (i["age_days"] for i in interventions if isinstance(i["age_days"], int)),
        default=999,
    )
    severity = Severity.RED if newest_age <= 14 else Severity.YELLOW
    first_title = str(interventions[0]["title"])
    summary = (
        f"{len(interventions)} manual-intervention advisory"
        f"{'ies' if len(interventions) != 1 else ''}: {first_title}"
    )
    return CheckResult(
        id="arch.news",
        category="arch",
        title="Arch Linux News",
        severity=severity,
        summary=summary,
        details={"interventions": interventions[:10], "recent_count": len(recent)},
        duration_ms=ms,
    )


def collect_orphans(runner: CommandRunner = run_readonly) -> CheckResult:
    t0 = time.monotonic()
    res = runner(["pacman", "-Qdtq"], timeout=8.0)
    ms = int((time.monotonic() - t0) * 1000)

    if res.not_found:
        return CheckResult(
            id="arch.orphans",
            category="arch",
            title="Orphan Packages",
            severity=Severity.YELLOW,
            summary="`pacman` not found",
            details={"error": res.stderr},
            duration_ms=ms,
        )

    orphans = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    # pacman -Qdtq returns exit code 1 with empty stdout when no orphans exist
    if not orphans and res.returncode in (0, 1):
        return CheckResult(
            id="arch.orphans",
            category="arch",
            title="Orphan Packages",
            severity=Severity.GREEN,
            summary="No orphan packages",
            details={"count": 0, "packages": []},
            duration_ms=ms,
        )

    if res.returncode != 0:
        return CheckResult(
            id="arch.orphans",
            category="arch",
            title="Orphan Packages",
            severity=Severity.YELLOW,
            summary="Failed to query orphan packages",
            details={"stderr": res.stderr.strip()[:250]},
            duration_ms=ms,
        )

    pkg_list = " ".join(orphans)
    remediation = RemediationAction(
        id="arch-remove-orphans",
        title=f"Remove {len(orphans)} Orphan Package{'s' if len(orphans) != 1 else ''}",
        description="Removes unneeded dependency packages no longer required by any installed package.",
        commands=[f"pacman -Rns {pkg_list}"],
        requires_root=True,
        requires_snapper_checkpoint=True,
        interactive_only=True,
        category="arch",
    )
    return CheckResult(
        id="arch.orphans",
        category="arch",
        title="Orphan Packages",
        severity=Severity.YELLOW,
        summary=f"{len(orphans)} orphan package{'s' if len(orphans) != 1 else ''} found",
        details={"count": len(orphans), "packages": orphans},
        remediations=[remediation],
        duration_ms=ms,
    )


def collect_pacnew_files(etc_root: str | Path = "/etc") -> CheckResult:
    t0 = time.monotonic()
    pacnew: list[str] = []
    pacsave: list[str] = []

    root_path = Path(etc_root)
    if root_path.exists():
        for dirpath, _dirnames, filenames in os.walk(root_path, onerror=lambda _e: None):
            for fname in filenames:
                if fname.endswith(".pacnew"):
                    pacnew.append(os.path.join(dirpath, fname))
                elif fname.endswith(".pacsave"):
                    pacsave.append(os.path.join(dirpath, fname))

    pacnew.sort()
    pacsave.sort()
    ms = int((time.monotonic() - t0) * 1000)

    total = len(pacnew) + len(pacsave)
    if total == 0:
        return CheckResult(
            id="arch.pacnew",
            category="arch",
            title="Pacnew / Pacsave Files",
            severity=Severity.GREEN,
            summary="No .pacnew or .pacsave files under /etc",
            details={"pacnew": [], "pacsave": []},
            duration_ms=ms,
        )

    parts = []
    if pacnew:
        parts.append(f"{len(pacnew)} .pacnew")
    if pacsave:
        parts.append(f"{len(pacsave)} .pacsave")

    remediation = RemediationAction(
        id="arch-review-pacnew",
        title="Review & Merge .pacnew / .pacsave Files",
        description="Opens an interactive `pacdiff` session so you can inspect diffs and merge safely.",
        commands=["DIFFPROG='diff -u' pacdiff"],
        requires_root=True,
        requires_snapper_checkpoint=True,
        interactive_only=True,
        category="arch",
    )
    return CheckResult(
        id="arch.pacnew",
        category="arch",
        title="Pacnew / Pacsave Files",
        severity=Severity.YELLOW,
        summary=f"Found {', '.join(parts)} file{'s' if total != 1 else ''} needing review",
        details={"pacnew": pacnew, "pacsave": pacsave},
        remediations=[remediation],
        duration_ms=ms,
    )


_PACCACHE_SAVED_RE = re.compile(
    r"(\d+)\s+candidates?\s+\(disk space saved:\s+([0-9.]+\s*[KMGTPE]?i?B)\)",
    re.IGNORECASE,
)


def parse_paccache_dry_run(stdout: str) -> tuple[int, int]:
    """Parse `paccache -d...` output into (candidate_count, saved_bytes)."""
    match = _PACCACHE_SAVED_RE.search(stdout)
    if not match:
        return 0, 0
    count = int(match.group(1))
    saved = parse_size_to_bytes(match.group(2)) or 0
    return count, saved


def collect_pacman_cache(
    cache_dir: str | Path = "/var/cache/pacman/pkg",
    *,
    runner: CommandRunner | None = None,
    config: JanitorConfig | None = None,
) -> CheckResult:
    t0 = time.monotonic()
    cfg = config or JanitorConfig()
    path = Path(cache_dir)

    total_bytes = 0
    file_count = 0
    skipped_entries = 0

    if not path.exists():
        return CheckResult(
            id="arch.cache",
            category="arch",
            title="Pacman Cache",
            severity=Severity.GREEN,
            summary="Pacman cache directory not present",
            details={"path": str(path), "bytes": 0, "files": 0},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if entry.is_file(follow_symlinks=False):
                        total_bytes += entry.stat(follow_symlinks=False).st_size
                        file_count += 1
                except OSError:
                    skipped_entries += 1
    except OSError as exc:
        return CheckResult(
            id="arch.cache",
            category="arch",
            title="Pacman Cache",
            severity=Severity.YELLOW,
            summary=f"Could not inspect {path}",
            details={"error": str(exc)},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    # Read-only paccache dry runs (only when scanning the real cache or an explicit runner is given)
    k2_candidates, k2_saved = 0, 0
    u0_candidates, u0_saved = 0, 0
    k1_candidates, k1_saved = 0, 0
    dry_run_checked = False

    cmd_runner = runner
    if cmd_runner is None and str(path) == "/var/cache/pacman/pkg":
        cmd_runner = run_readonly

    if cmd_runner is not None:
        r_k2 = cmd_runner(["paccache", "-dk2"], timeout=8.0)
        r_u0 = cmd_runner(["paccache", "-duk0"], timeout=8.0)
        if r_k2.ok:
            dry_run_checked = True
            k2_candidates, k2_saved = parse_paccache_dry_run(r_k2.stdout)
        if r_u0.ok:
            u0_candidates, u0_saved = parse_paccache_dry_run(r_u0.stdout)

    reclaim_k2_bytes = k2_saved + u0_saved
    reclaim_k2_candidates = k2_candidates + u0_candidates

    gib = total_bytes / (1024**3)
    reclaim_k2_mib = reclaim_k2_bytes / (1024**2)

    # Check keep-1 dry run only if total cache exceeds threshold and keep-2 has nothing to prune
    if cmd_runner is not None and gib >= cfg.pacman_cache_warn_gib and reclaim_k2_bytes == 0:
        r_k1 = cmd_runner(["paccache", "-dk1"], timeout=8.0)
        if r_k1.ok:
            k1_candidates, k1_saved = parse_paccache_dry_run(r_k1.stdout)

    ms = int((time.monotonic() - t0) * 1000)

    if gib >= cfg.pacman_cache_crit_gib:
        severity = Severity.RED
    elif reclaim_k2_mib >= cfg.pacman_cache_reclaim_warn_mib:
        severity = Severity.YELLOW
    elif gib >= cfg.pacman_cache_warn_gib and (
        not dry_run_checked or reclaim_k2_bytes > 0 or k1_saved > 0
    ):
        severity = Severity.YELLOW
    else:
        severity = Severity.GREEN

    remediations: list[RemediationAction] = []
    if severity != Severity.GREEN:
        if not dry_run_checked or reclaim_k2_bytes > 0:
            est = f" (~{format_bytes(reclaim_k2_bytes)} reclaimable)" if reclaim_k2_bytes > 0 else ""
            remediations.append(
                RemediationAction(
                    id="arch-clean-pacman-cache",
                    title=f"Prune Pacman Cache (Keep Last 2 Versions){est}",
                    description="Reclaims disk space in /var/cache/pacman/pkg while keeping 2 rollback versions.",
                    commands=["paccache -rk2", "paccache -ruk0"],
                    requires_root=True,
                    requires_snapper_checkpoint=False,
                    category="arch",
                )
            )
        elif k1_saved > 0:
            remediations.append(
                RemediationAction(
                    id="arch-clean-pacman-cache-k1",
                    title=f"Prune Pacman Cache (Keep Last 1 Version, saves ~{format_bytes(k1_saved)})",
                    description="Keep-2 cache has no prunable packages; keeping only the current version frees space.",
                    commands=["paccache -rk1", "paccache -ruk0"],
                    requires_root=True,
                    requires_snapper_checkpoint=False,
                    category="arch",
                )
            )

    summary = f"{format_bytes(total_bytes)} across {file_count} cached files"
    if dry_run_checked and reclaim_k2_bytes > 0:
        summary += f" ({format_bytes(reclaim_k2_bytes)} reclaimable at keep-2)"
    elif dry_run_checked and k1_saved > 0 and severity != Severity.GREEN:
        summary += f" (keep-2 clean; {format_bytes(k1_saved)} reclaimable at keep-1)"

    return CheckResult(
        id="arch.cache",
        category="arch",
        title="Pacman Cache",
        severity=severity,
        summary=summary,
        details={
            "path": str(path),
            "bytes": total_bytes,
            "human": format_bytes(total_bytes),
            "files": file_count,
            "skipped_entries": skipped_entries,
            "reclaimable_keep2_bytes": reclaim_k2_bytes,
            "reclaimable_keep2_human": format_bytes(reclaim_k2_bytes),
            "reclaimable_keep2_candidates": reclaim_k2_candidates,
            "reclaimable_keep1_bytes": k1_saved,
            "reclaimable_keep1_human": format_bytes(k1_saved),
            "reclaimable_keep1_candidates": k1_candidates,
            "dry_run_checked": dry_run_checked,
        },
        remediations=remediations,
        duration_ms=ms,
    )


def collect_kernel_match(
    runner: CommandRunner = run_readonly,
    *,
    running_release: str | None = None,
    modules_dir: str | Path = "/usr/lib/modules",
) -> CheckResult:
    t0 = time.monotonic()
    running = running_release or platform.release()
    modules_path = Path(modules_dir) / running
    modules_present = modules_path.is_dir()

    # Check installed linux-lts (or linux if linux-lts isn't installed)
    installed_pkg = ""
    installed_ver = ""
    for pkg in ("linux-lts", "linux", "linux-zen", "linux-hardened"):
        res = runner(["pacman", "-Q", pkg], timeout=5.0)
        if res.ok and res.stdout.strip():
            parts = res.stdout.strip().split()
            installed_pkg = parts[0]
            installed_ver = parts[1] if len(parts) > 1 else ""
            break

    ms = int((time.monotonic() - t0) * 1000)

    # Compare running version prefix vs installed package version if available
    version_mismatch = False
    if installed_ver:
        # e.g., installed '6.18.66-1' vs running '6.18.66-1-lts'
        running_norm = running.replace("-lts", "").replace("-zen", "").replace("-hardened", "").replace("-arch", ".arch")
        if installed_ver not in running and running_norm != installed_ver:
            version_mismatch = True

    reboot_needed = (not modules_present) or version_mismatch

    if not reboot_needed:
        return CheckResult(
            id="arch.kernel",
            category="arch",
            title="Kernel Sync",
            severity=Severity.GREEN,
            summary=f"Running {running} (matches installed {installed_pkg or 'kernel'})",
            details={
                "running": running,
                "installed_package": installed_pkg,
                "installed_version": installed_ver,
                "modules_present": modules_present,
                "reboot_required": False,
            },
            duration_ms=ms,
        )

    remediation = RemediationAction(
        id="arch-reboot-kernel",
        title="Reboot to Activate Updated Kernel",
        description=f"Running {running}, while {installed_pkg} {installed_ver} is installed on disk.",
        commands=["systemctl reboot"],
        requires_root=False,
        requires_snapper_checkpoint=False,
        interactive_only=True,
        category="arch",
    )
    return CheckResult(
        id="arch.kernel",
        category="arch",
        title="Kernel Sync",
        severity=Severity.YELLOW,
        summary=f"Reboot needed: running {running}, installed {installed_pkg} {installed_ver}",
        details={
            "running": running,
            "installed_package": installed_pkg,
            "installed_version": installed_ver,
            "modules_present": modules_present,
            "reboot_required": True,
        },
        remediations=[remediation],
        duration_ms=ms,
    )


def collect_arch_category(
    *,
    runner: CommandRunner = run_readonly,
    offline: bool = False,
    config: JanitorConfig | None = None,
) -> CategorySummary:
    checks = [
        collect_pending_updates(runner, offline=offline),
        collect_arch_news(offline=offline, config=config),
        collect_orphans(runner),
        collect_pacnew_files(),
        collect_pacman_cache(runner=runner, config=config),
        collect_kernel_match(runner),
    ]
    return CategorySummary.from_checks("arch", "Arch Maintenance", checks)
