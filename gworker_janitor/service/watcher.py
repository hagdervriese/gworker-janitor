"""Quiet background watcher: systemd --user timer + KDE desktop notifications.

Guarantees:
  - Zero idle RAM (oneshot service invoked by systemd user timer: off / daily / weekly).
  - Runs ONLY the fast, zero-token Layer 1 read-only collector.
  - Sends a native KDE notification (`notify-send`) ONLY when Yellow or Red issues exist
    (100% silent when everything is Green).
"""

from __future__ import annotations

import os
import shlex
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from gworker_janitor.core.command import CommandRunner, run_readonly
from gworker_janitor.core.config import load_config, save_config
from gworker_janitor.core.i18n import tr, tr_check, tr_check_summary
from gworker_janitor.core.models import HealthReport, Severity

SERVICE_NAME = "gworker-janitor-watch.service"
TIMER_NAME = "gworker-janitor-watch.timer"
VALID_SCHEDULES = ("off", "daily", "weekly")

_CALENDAR_MAP = {
    "daily": "daily",
    "weekly": "weekly",
}


@dataclass(slots=True)
class WatcherStatus:
    schedule: str  # "off" | "daily" | "weekly"
    timer_enabled: bool
    timer_active: bool
    next_trigger: str = ""
    unit_dir: str = ""


def user_systemd_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "systemd" / "user"


def resolve_exec_command() -> str:
    """Determine the safest ExecStart command (AppImage-aware, just like `appima`)."""
    appimage = os.environ.get("APPIMAGE")
    if appimage and Path(appimage).is_file():
        return f"{shlex.quote(appimage)} watch --notify"

    installed = shutil.which("gworker-janitor")
    if installed:
        return f"{shlex.quote(installed)} watch --notify"

    return f"{shlex.quote(sys.executable)} -m gworker_janitor watch --notify"


def render_service_unit(exec_start: str | None = None) -> str:
    cmd = exec_start or resolve_exec_command()
    return (
        "[Unit]\n"
        "Description=gWorker Janitor Read-Only Health Check (Zero AI Tokens)\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={cmd}\n"
        "Nice=15\n"
        "IOSchedulingClass=idle\n"
    )


def render_timer_unit(schedule: str) -> str:
    if schedule not in _CALENDAR_MAP:
        raise ValueError(f"Unsupported schedule '{schedule}'. Use 'daily' or 'weekly'.")
    return (
        "[Unit]\n"
        f"Description=gWorker Janitor Quiet Watcher ({schedule})\n"
        "\n"
        "[Timer]\n"
        f"OnCalendar={_CALENDAR_MAP[schedule]}\n"
        "Persistent=true\n"
        "RandomizedDelaySec=15m\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def enable_watcher(
    schedule: str,
    *,
    unit_dir: Path | None = None,
    exec_start: str | None = None,
    runner: CommandRunner = run_readonly,
) -> tuple[bool, str]:
    """Install and enable the systemd --user watcher timer (`daily` or `weekly`)."""
    if schedule == "off":
        return disable_watcher(unit_dir=unit_dir, runner=runner)
    if schedule not in _CALENDAR_MAP:
        return False, f"Invalid schedule '{schedule}'. Choose from: off, daily, weekly."

    target_dir = unit_dir or user_systemd_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / SERVICE_NAME).write_text(render_service_unit(exec_start), encoding="utf-8")
    (target_dir / TIMER_NAME).write_text(render_timer_unit(schedule), encoding="utf-8")

    reload_res = runner(["systemctl", "--user", "daemon-reload"], timeout=8.0)
    if not reload_res.ok:
        return False, f"systemd daemon-reload failed: {reload_res.stderr.strip()}"

    enable_res = runner(["systemctl", "--user", "enable", "--now", TIMER_NAME], timeout=8.0)
    if not enable_res.ok:
        return False, f"Failed to enable {TIMER_NAME}: {enable_res.stderr.strip()}"

    cfg = load_config()
    cfg.watcher_schedule = schedule
    save_config(cfg)
    sched_label = tr(f"gui.watcher_{schedule}")
    return True, tr("cli.watcher_enabled", schedule=sched_label)


def disable_watcher(
    *,
    unit_dir: Path | None = None,
    runner: CommandRunner = run_readonly,
) -> tuple[bool, str]:
    """Disable and remove the systemd --user watcher timer."""
    target_dir = unit_dir or user_systemd_dir()
    runner(["systemctl", "--user", "disable", "--now", TIMER_NAME], timeout=8.0)

    for fname in (TIMER_NAME, SERVICE_NAME):
        fpath = target_dir / fname
        if fpath.exists():
            try:
                fpath.unlink()
            except OSError:
                pass

    runner(["systemctl", "--user", "daemon-reload"], timeout=8.0)
    cfg = load_config()
    cfg.watcher_schedule = "off"
    save_config(cfg)
    return True, tr("cli.watcher_disabled")


def get_watcher_status(
    *,
    unit_dir: Path | None = None,
    runner: CommandRunner = run_readonly,
) -> WatcherStatus:
    target_dir = unit_dir or user_systemd_dir()
    timer_file = target_dir / TIMER_NAME

    en_res = runner(["systemctl", "--user", "is-enabled", TIMER_NAME], timeout=5.0)
    act_res = runner(["systemctl", "--user", "is-active", TIMER_NAME], timeout=5.0)
    enabled = en_res.ok and en_res.stdout.strip() == "enabled"
    active = act_res.ok and act_res.stdout.strip() == "active"

    schedule = "off"
    if timer_file.is_file():
        content = timer_file.read_text(encoding="utf-8", errors="replace")
        if "OnCalendar=weekly" in content:
            schedule = "weekly"
        elif "OnCalendar=daily" in content:
            schedule = "daily"
    if not enabled and not active:
        schedule = "off"

    next_trigger = ""
    if active:
        show_res = runner(
            ["systemctl", "--user", "show", TIMER_NAME, "-p", "NextElapseUSecRealtime"],
            timeout=5.0,
        )
        if show_res.ok and "=" in show_res.stdout:
            next_trigger = show_res.stdout.strip().split("=", 1)[1].strip()

    return WatcherStatus(
        schedule=schedule,
        timer_enabled=enabled,
        timer_active=active,
        next_trigger=next_trigger,
        unit_dir=str(target_dir),
    )


def send_health_notification(
    report: HealthReport,
    *,
    runner: CommandRunner = run_readonly,
) -> bool:
    """Send a KDE desktop notification ONLY when Yellow or Red issues exist.

    Returns True if a notification was sent, False if silent (Green) or unavailable.
    """
    if report.overall_severity == Severity.GREEN:
        return False

    issues = report.issues()
    counts = report.counts()
    if report.overall_severity == Severity.RED:
        urgency = "critical"
        icon = "dialog-error"
        title = tr("notify.title_red", red=counts["red"], yellow=counts["yellow"])
    else:
        urgency = "normal"
        icon = "dialog-warning"
        if counts["yellow"] == 1:
            title = tr("notify.title_yellow_one")
        else:
            title = tr("notify.title_yellow_many", yellow=counts["yellow"])

    lines = [f"• {tr_check(c.id, c.title)}: {tr_check_summary(c)}" for c in issues[:4]]
    if len(issues) > 4:
        lines.append(tr("notify.more", count=len(issues) - 4))
    body = "\n".join(lines)

    res = runner(
        [
            "notify-send",
            "--app-name=gWorker Janitor",
            f"--urgency={urgency}",
            f"--icon={icon}",
            title,
            body,
        ],
        timeout=5.0,
    )
    return res.ok
