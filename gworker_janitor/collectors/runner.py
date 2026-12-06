"""Concurrent Layer 1 scan orchestrator (completes in ~1-2s, zero AI tokens)."""

from __future__ import annotations

import platform
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from gworker_janitor import __version__
from gworker_janitor.collectors.arch import collect_arch_category
from gworker_janitor.collectors.gworker import collect_gworker_category
from gworker_janitor.collectors.hardware import collect_hardware_category
from gworker_janitor.collectors.storage import collect_storage_category
from gworker_janitor.collectors.system import collect_system_category
from gworker_janitor.core.command import CommandRunner, run_readonly
from gworker_janitor.core.config import JanitorConfig, load_config
from gworker_janitor.core.models import CategorySummary, HealthReport, Severity


def run_full_scan(
    *,
    offline: bool = False,
    config: JanitorConfig | None = None,
    runner: CommandRunner = run_readonly,
) -> HealthReport:
    """Execute all 5 Layer 1 health collector categories in parallel."""
    t0 = time.monotonic()
    cfg = config or load_config()

    tasks = [
        lambda: collect_arch_category(runner=runner, offline=offline, config=cfg),
        lambda: collect_system_category(runner=runner, config=cfg),
        lambda: collect_storage_category(runner=runner, config=cfg),
        lambda: collect_gworker_category(runner=runner, offline=offline, config=cfg),
        lambda: collect_hardware_category(runner=runner, config=cfg),
    ]

    categories: list[CategorySummary]
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futures = [pool.submit(fn) for fn in tasks]
        categories = [f.result() for f in futures]

    duration_ms = int((time.monotonic() - t0) * 1000)
    overall = Severity.worst([c.severity for c in categories])

    return HealthReport(
        schema_version="1.0",
        app_version=__version__,
        timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        hostname=socket.gethostname(),
        kernel=platform.release(),
        offline=offline,
        scan_duration_ms=duration_ms,
        overall_severity=overall,
        categories=categories,
    )
