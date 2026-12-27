"""Layer 1 Collector: gWorker Workstation Stack.

Checks:
  1. KRDP (`app-org.kde.krdpserver.service`) & `ufw.service` firewall status
  2. Docker daemon & Portainer CE container status
  3. `gworker-update.timer` & last update status
  4. Google Chrome installed version vs. latest Linux stable release
  5. `appima` managed apps & upstream update check
"""

from __future__ import annotations

import json
import re
import shutil
import time
import urllib.error
from collections.abc import Callable
from pathlib import Path

from gworker_janitor.collectors.arch import default_http_get
from gworker_janitor.core.command import CommandRunner, run_readonly
from gworker_janitor.core.config import JanitorConfig
from gworker_janitor.core.models import (
    CategorySummary,
    CheckResult,
    RemediationAction,
    Severity,
)
from gworker_janitor.core.runtime_env import (
    is_feature_disabled,
    is_feature_enabled,
    is_unit_missing,
    load_runtime_env,
)

CHROME_VERSION_API_URL = (
    "https://versionhistory.googleapis.com/v1/chrome/platforms/linux/"
    "channels/stable/versions?pageSize=1"
)


def _version_tuple(ver: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", ver)
    return tuple(int(n) for n in nums)


def collect_krdp_and_ufw(
    runner: CommandRunner = run_readonly,
    *,
    runtime_env: dict[str, str] | None = None,
) -> CheckResult | None:
    t0 = time.monotonic()
    ufw_missing = is_unit_missing(runner, "ufw.service")
    krdp_disabled = is_feature_disabled(runtime_env, "GWORKER_ENABLE_HEADLESS_RDP")
    krdp_missing = krdp_disabled or is_unit_missing(
        runner, "app-org.kde.krdpserver.service", user=True
    )

    if ufw_missing and krdp_missing:
        return None

    ufw_state = "not-found"
    ufw_en = "not-found"
    if not ufw_missing:
        ufw_active = runner(["systemctl", "is-active", "ufw.service"], timeout=5.0)
        ufw_enabled = runner(["systemctl", "is-enabled", "ufw.service"], timeout=5.0)
        ufw_state = ufw_active.stdout.strip() or "unknown"
        ufw_en = ufw_enabled.stdout.strip() or "unknown"

    krdp_state = "disabled" if krdp_disabled else "not-found"
    krdp_en = "disabled" if krdp_disabled else "not-found"
    if not krdp_missing:
        krdp_active = runner(
            ["systemctl", "--user", "is-active", "app-org.kde.krdpserver.service"],
            timeout=5.0,
        )
        krdp_enabled = runner(
            ["systemctl", "--user", "is-enabled", "app-org.kde.krdpserver.service"],
            timeout=5.0,
        )
        krdp_state = krdp_active.stdout.strip() or "unknown"
        krdp_en = krdp_enabled.stdout.strip() or "unknown"

    ms = int((time.monotonic() - t0) * 1000)

    remediations: list[RemediationAction] = []
    if not ufw_missing and ufw_state != "active":
        severity = Severity.RED
        krdp_suffix = "" if krdp_missing else f" (KRDP: {krdp_state})"
        summary = f"Firewall ufw.service is {ufw_state}{krdp_suffix}"
        remediations.append(
            RemediationAction(
                id="gworker-enable-ufw",
                title="Enable & Start UFW Firewall",
                description="Re-enables ufw.service and ensures the firewall is active.",
                commands=["systemctl enable --now ufw.service", "ufw status verbose"],
                requires_root=True,
                requires_snapper_checkpoint=True,
                interactive_only=True,
                category="gworker",
            )
        )
    elif not krdp_missing and krdp_state == "failed":
        severity = Severity.RED
        summary = f"KRDP server failed (ufw: {ufw_state})"
        remediations.append(
            RemediationAction(
                id="gworker-restart-krdp",
                title="Restart KDE KRDP Server",
                description="Restarts the user-level KRDP remote desktop service.",
                commands=[
                    "systemctl --user restart app-org.kde.krdpserver.service",
                    "systemctl --user status --no-pager app-org.kde.krdpserver.service",
                ],
                requires_root=False,
                requires_snapper_checkpoint=False,
                interactive_only=True,
                category="gworker",
            )
        )
    elif not krdp_missing and krdp_en == "enabled" and krdp_state != "active":
        severity = Severity.YELLOW
        summary = f"ufw {ufw_state}; KRDP enabled but currently {krdp_state}"
    else:
        severity = Severity.GREEN
        if krdp_missing:
            summary = f"ufw {ufw_state} ({ufw_en})"
        elif ufw_missing:
            summary = f"KRDP {krdp_state} ({krdp_en})"
        else:
            summary = f"ufw {ufw_state} ({ufw_en}), KRDP {krdp_state} ({krdp_en})"

    title = "Firewall (UFW)" if krdp_missing else "KRDP & Firewall (UFW)"
    return CheckResult(
        id="gworker.krdp_ufw",
        category="gworker",
        title=title,
        severity=severity,
        summary=summary,
        details={
            "ufw_active": ufw_state,
            "ufw_enabled": ufw_en,
            "ufw_skipped": ufw_missing,
            "krdp_active": krdp_state,
            "krdp_enabled": krdp_en,
            "krdp_skipped": krdp_missing,
            "ufw_rules_note": "Detailed ufw rules require root (non-root Layer 1 checks service state).",
        },
        remediations=remediations,
        duration_ms=ms,
    )


def collect_docker_portainer(
    runner: CommandRunner = run_readonly,
    *,
    runtime_env: dict[str, str] | None = None,
) -> CheckResult | None:
    if is_feature_disabled(runtime_env, "GWORKER_INSTALL_DOCKER"):
        return None
    if is_unit_missing(runner, "docker.service"):
        return None

    t0 = time.monotonic()
    portainer_disabled = is_feature_disabled(runtime_env, "GWORKER_INSTALL_PORTAINER")
    svc = runner(["systemctl", "is-active", "docker.service"], timeout=5.0)
    docker_state = svc.stdout.strip() or "unknown"

    if docker_state != "active":
        ms = int((time.monotonic() - t0) * 1000)
        return CheckResult(
            id="gworker.docker_portainer",
            category="gworker",
            title="Docker" if portainer_disabled else "Docker & Portainer CE",
            severity=Severity.YELLOW,
            summary=f"docker.service is {docker_state}",
            details={
                "docker_service": docker_state,
                "portainer": None,
                "portainer_skipped": portainer_disabled,
            },
            remediations=[
                RemediationAction(
                    id="gworker-start-docker",
                    title="Start Docker Service",
                    description="Starts docker.service so containers can run.",
                    commands=["systemctl start docker.service"],
                    requires_root=True,
                    requires_snapper_checkpoint=False,
                    category="gworker",
                )
            ],
            duration_ms=ms,
        )

    if portainer_disabled:
        ms = int((time.monotonic() - t0) * 1000)
        return CheckResult(
            id="gworker.docker_portainer",
            category="gworker",
            title="Docker",
            severity=Severity.GREEN,
            summary="Docker active (Portainer disabled)",
            details={
                "docker_service": docker_state,
                "portainer": None,
                "portainer_skipped": True,
            },
            duration_ms=ms,
        )

    ps = runner(
        [
            "docker",
            "ps",
            "-a",
            "--filter",
            "name=^/portainer$",
            "--format",
            "{{.Names}}\t{{.Image}}\t{{.State}}\t{{.Status}}",
        ],
        timeout=6.0,
    )
    ms = int((time.monotonic() - t0) * 1000)

    if not ps.ok:
        return CheckResult(
            id="gworker.docker_portainer",
            category="gworker",
            title="Docker & Portainer CE",
            severity=Severity.YELLOW,
            summary="Docker active, but `docker ps` failed (check docker group membership)",
            details={"docker_service": docker_state, "stderr": ps.stderr.strip()[:250]},
            duration_ms=ms,
        )

    line = ps.stdout.strip().splitlines()[0] if ps.stdout.strip() else ""
    if not line:
        return CheckResult(
            id="gworker.docker_portainer",
            category="gworker",
            title="Docker & Portainer CE",
            severity=Severity.YELLOW,
            summary="Docker active; Portainer container not found",
            details={"docker_service": docker_state, "portainer": None},
            duration_ms=ms,
        )

    parts = line.split("\t")
    p_name = parts[0] if len(parts) > 0 else "portainer"
    p_image = parts[1] if len(parts) > 1 else ""
    p_state = parts[2] if len(parts) > 2 else "unknown"
    p_status = parts[3] if len(parts) > 3 else ""

    if p_state.lower() == "running":
        severity = Severity.GREEN
        summary = f"Docker active; Portainer running ({p_status})"
        rems: list[RemediationAction] = []
    else:
        severity = Severity.YELLOW
        summary = f"Docker active; Portainer is {p_state} ({p_status})"
        rems = [
            RemediationAction(
                id="gworker-start-portainer",
                title="Start Portainer Container",
                description="Starts the existing Portainer CE container.",
                commands=["docker start portainer"],
                requires_root=False,
                requires_snapper_checkpoint=False,
                category="gworker",
            )
        ]

    return CheckResult(
        id="gworker.docker_portainer",
        category="gworker",
        title="Docker & Portainer CE",
        severity=severity,
        summary=summary,
        details={
            "docker_service": docker_state,
            "portainer": {
                "name": p_name,
                "image": p_image,
                "state": p_state,
                "status": p_status,
            },
        },
        remediations=rems,
        duration_ms=ms,
    )


def _collect_optional_systemd_service(
    runner: CommandRunner,
    *,
    runtime_env: dict[str, str] | None,
    flag_key: str,
    unit: str,
    check_id: str,
    title: str,
    remediation_id: str,
    remediation_title: str,
    remediation_desc: str,
) -> CheckResult | None:
    """Monitor an optional gWorker systemd service only when enabled in runtime.env or loaded."""
    if is_feature_disabled(runtime_env, flag_key):
        return None
    if is_unit_missing(runner, unit):
        return None

    explicitly_enabled = is_feature_enabled(runtime_env, flag_key)
    t0 = time.monotonic()
    act_res = runner(["systemctl", "is-active", unit], timeout=5.0)
    en_res = runner(["systemctl", "is-enabled", unit], timeout=5.0)
    ms = int((time.monotonic() - t0) * 1000)

    active_state = act_res.stdout.strip() or "unknown"
    enabled_state = en_res.stdout.strip() or "unknown"

    # If runtime.env didn't opt into this feature, skip unless the unit is actively enabled/running
    if not explicitly_enabled and active_state != "active" and enabled_state != "enabled":
        return None

    remediations: list[RemediationAction] = []
    if active_state == "active":
        severity = Severity.GREEN
        summary = f"{unit} active ({enabled_state})"
    elif active_state == "failed":
        severity = Severity.RED
        summary = f"{unit} failed ({enabled_state})"
        remediations.append(
            RemediationAction(
                id=remediation_id,
                title=remediation_title,
                description=remediation_desc,
                commands=[f"systemctl restart {unit}", f"systemctl status --no-pager {unit}"],
                requires_root=True,
                requires_snapper_checkpoint=False,
                interactive_only=True,
                category="gworker",
            )
        )
    else:
        severity = Severity.YELLOW
        summary = f"{unit} is {active_state} ({enabled_state})"
        remediations.append(
            RemediationAction(
                id=remediation_id,
                title=remediation_title,
                description=remediation_desc,
                commands=[f"systemctl enable --now {unit}"],
                requires_root=True,
                requires_snapper_checkpoint=False,
                category="gworker",
            )
        )

    return CheckResult(
        id=check_id,
        category="gworker",
        title=title,
        severity=severity,
        summary=summary,
        details={
            "unit": unit,
            "active": active_state,
            "enabled": enabled_state,
            "flag": flag_key,
        },
        remediations=remediations,
        duration_ms=ms,
    )


def collect_xchange_share(
    runner: CommandRunner = run_readonly,
    *,
    runtime_env: dict[str, str] | None = None,
) -> CheckResult | None:
    return _collect_optional_systemd_service(
        runner,
        runtime_env=runtime_env,
        flag_key="GWORKER_ENABLE_XCHANGE_SHARE",
        unit="smb.service",
        check_id="gworker.xchange_share",
        title="Xchange LAN Share (SMB)",
        remediation_id="gworker-start-smb",
        remediation_title="Start Samba (smb.service)",
        remediation_desc="Starts Samba so the ~/xchange LAN share is reachable.",
    )


def collect_local_llm(
    runner: CommandRunner = run_readonly,
    *,
    runtime_env: dict[str, str] | None = None,
) -> CheckResult | None:
    return _collect_optional_systemd_service(
        runner,
        runtime_env=runtime_env,
        flag_key="GWORKER_INSTALL_LOCAL_LLM",
        unit="ollama.service",
        check_id="gworker.local_llm",
        title="Local LLM (Ollama)",
        remediation_id="gworker-start-ollama",
        remediation_title="Start Ollama Service",
        remediation_desc="Starts ollama.service for local LLM inference.",
    )


def collect_gworker_update_timer(
    runner: CommandRunner = run_readonly,
    *,
    log_path: str | Path = "/var/log/gworker-update.log",
) -> CheckResult | None:
    if is_unit_missing(runner, "gworker-update.timer"):
        return None
    t0 = time.monotonic()
    t_active = runner(["systemctl", "is-active", "gworker-update.timer"], timeout=5.0)
    t_enabled = runner(["systemctl", "is-enabled", "gworker-update.timer"], timeout=5.0)
    svc_show = runner(
        [
            "systemctl",
            "show",
            "gworker-update.service",
            "-p",
            "Result",
            "-p",
            "ExecMainStatus",
            "-p",
            "ExecMainExitTimestamp",
        ],
        timeout=5.0,
    )
    ms = int((time.monotonic() - t0) * 1000)

    timer_active = t_active.stdout.strip() or "unknown"
    timer_enabled = t_enabled.stdout.strip() or "unknown"

    props: dict[str, str] = {}
    for line in svc_show.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            props[k.strip()] = v.strip()

    last_result = props.get("Result", "")
    last_exit = props.get("ExecMainExitTimestamp", "")

    log_tail: list[str] = []
    lp = Path(log_path)
    if lp.is_file():
        try:
            lines = lp.read_text(encoding="utf-8", errors="replace").splitlines()
            log_tail = lines[-8:]
        except OSError:
            pass

    remediations: list[RemediationAction] = []
    if timer_active != "active":
        severity = Severity.YELLOW
        summary = f"gworker-update.timer is {timer_active} ({timer_enabled})"
        remediations.append(
            RemediationAction(
                id="gworker-enable-update-timer",
                title="Enable gworker-update.timer",
                description="Re-enables the automated gWorker workstation update timer.",
                commands=["systemctl enable --now gworker-update.timer"],
                requires_root=True,
                requires_snapper_checkpoint=False,
                category="gworker",
            )
        )
    elif last_result not in ("", "success"):
        severity = Severity.RED
        summary = f"gworker-update.timer active, but last service result was '{last_result}'"
    else:
        severity = Severity.GREEN
        extra = f" (last run: {last_exit})" if last_exit else ""
        summary = f"gworker-update.timer active ({timer_enabled}){extra}"

    return CheckResult(
        id="gworker.update_timer",
        category="gworker",
        title="gWorker Update Timer",
        severity=severity,
        summary=summary,
        details={
            "timer_active": timer_active,
            "timer_enabled": timer_enabled,
            "last_result": last_result,
            "last_exit_timestamp": last_exit,
            "log_tail": log_tail,
        },
        remediations=remediations,
        duration_ms=ms,
    )


def parse_chrome_latest_version(json_text: str) -> str | None:
    """Parse Google's versionhistory API JSON response."""
    data = json.loads(json_text)
    versions = data.get("versions", [])
    if versions and isinstance(versions, list):
        ver = versions[0].get("version")
        if isinstance(ver, str) and ver.strip():
            return ver.strip()
    return None


def collect_chrome_version(
    runner: CommandRunner = run_readonly,
    *,
    offline: bool = False,
    fetch_fn: Callable[[str], str] = default_http_get,
    runtime_env: dict[str, str] | None = None,
) -> CheckResult | None:
    if is_feature_disabled(runtime_env, "GWORKER_INSTALL_GOOGLE_CHROME"):
        return None
    t0 = time.monotonic()

    installed: str | None = None
    pkg_res = runner(["pacman", "-Q", "google-chrome"], timeout=5.0)
    if pkg_res.ok and pkg_res.stdout.strip():
        parts = pkg_res.stdout.strip().split()
        if len(parts) >= 2:
            installed = parts[1].split("-", 1)[0]
    else:
        bin_res = runner(["google-chrome-stable", "--version"], timeout=5.0)
        if bin_res.ok:
            m = re.search(r"(\d+\.\d+\.\d+\.\d+)", bin_res.stdout)
            if m:
                installed = m.group(1)

    if not installed:
        return CheckResult(
            id="gworker.chrome",
            category="gworker",
            title="Google Chrome",
            severity=Severity.GREEN,
            summary="Google Chrome not installed",
            details={"installed": None},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    if offline:
        return CheckResult(
            id="gworker.chrome",
            category="gworker",
            title="Google Chrome",
            severity=Severity.GREEN,
            summary=f"Installed {installed} (upstream check skipped offline)",
            details={"installed": installed, "latest": None, "skipped": True},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    try:
        latest = parse_chrome_latest_version(fetch_fn(CHROME_VERSION_API_URL))
    except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
        return CheckResult(
            id="gworker.chrome",
            category="gworker",
            title="Google Chrome",
            severity=Severity.YELLOW,
            summary=f"Installed {installed} (could not query latest version)",
            details={"installed": installed, "error": str(exc)[:200]},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    ms = int((time.monotonic() - t0) * 1000)
    if not latest:
        return CheckResult(
            id="gworker.chrome",
            category="gworker",
            title="Google Chrome",
            severity=Severity.GREEN,
            summary=f"Installed {installed}",
            details={"installed": installed, "latest": None},
            duration_ms=ms,
        )

    if _version_tuple(latest) > _version_tuple(installed):
        remediation = RemediationAction(
            id="gworker-update-chrome",
            title=f"Update Google Chrome to {latest}",
            description="Builds and installs the official Chrome package via gworker-update-chrome.",
            commands=["gworker-update-chrome --if-needed"],
            requires_root=True,
            requires_snapper_checkpoint=True,
            interactive_only=True,
            category="gworker",
        )
        return CheckResult(
            id="gworker.chrome",
            category="gworker",
            title="Google Chrome",
            severity=Severity.YELLOW,
            summary=f"Update available: {installed} -> {latest}",
            details={"installed": installed, "latest": latest, "outdated": True},
            remediations=[remediation],
            duration_ms=ms,
        )

    return CheckResult(
        id="gworker.chrome",
        category="gworker",
        title="Google Chrome",
        severity=Severity.GREEN,
        summary=f"Up to date ({installed})",
        details={"installed": installed, "latest": latest, "outdated": False},
        duration_ms=ms,
    )


def find_appima_binary(apps_dir: Path | None = None) -> str | None:
    """Locate `appima` on PATH or inside ~/Apps/appima*.AppImage."""
    on_path = shutil.which("appima")
    if on_path:
        return on_path
    base = apps_dir or (Path.home() / "Apps")
    if base.is_dir():
        candidates = sorted(base.glob("appima*.AppImage"))
        for cand in candidates:
            if cand.is_file():
                return str(cand)
    return None


def parse_appima_check_output(stdout: str) -> list[str]:
    """Extract lines describing available updates from `appima check`."""
    updates: list[str] = []
    for raw in stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        lower = line.lower()
        if "->" in line or "update available" in lower or "available:" in lower:
            if "no updates" not in lower and "up to date" not in lower:
                updates.append(line)
    return updates


def collect_appima_status(
    runner: CommandRunner = run_readonly,
    *,
    offline: bool = False,
    appima_bin: str | None = None,
    runtime_env: dict[str, str] | None = None,
) -> CheckResult | None:
    if is_feature_disabled(runtime_env, "GWORKER_INSTALL_APPIMA"):
        return None
    t0 = time.monotonic()
    binary = appima_bin if appima_bin is not None else find_appima_binary()
    if not binary:
        return CheckResult(
            id="gworker.appima",
            category="gworker",
            title="appima Portable Apps",
            severity=Severity.GREEN,
            summary="appima not found in PATH or ~/Apps",
            details={"available": False},
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    list_res = runner([binary, "list"], timeout=8.0)
    managed_lines = [
        line.strip()
        for line in list_res.stdout.splitlines()
        if line.strip() and not line.lower().startswith("no apps")
    ]

    if offline:
        return CheckResult(
            id="gworker.appima",
            category="gworker",
            title="appima Portable Apps",
            severity=Severity.GREEN,
            summary=f"{len(managed_lines)} managed app{'s' if len(managed_lines) != 1 else ''} (update check skipped offline)",
            details={
                "binary": binary,
                "managed_count": len(managed_lines),
                "apps": managed_lines,
                "skipped": True,
            },
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    chk_res = runner([binary, "check"], timeout=15.0)
    ms = int((time.monotonic() - t0) * 1000)

    if not chk_res.ok and not chk_res.stdout.strip():
        return CheckResult(
            id="gworker.appima",
            category="gworker",
            title="appima Portable Apps",
            severity=Severity.YELLOW,
            summary=f"{len(managed_lines)} managed apps; `appima check` failed",
            details={
                "binary": binary,
                "managed_count": len(managed_lines),
                "stderr": chk_res.stderr.strip()[:250],
            },
            duration_ms=ms,
        )

    updates = parse_appima_check_output(chk_res.stdout)
    if updates:
        remediation = RemediationAction(
            id="gworker-appima-update",
            title=f"Update {len(updates)} appima App{'s' if len(updates) != 1 else ''}",
            description="Updates all outdated AppImages/portable apps managed in ~/Apps.",
            commands=[f'"{binary}" update --all'],
            requires_root=False,
            requires_snapper_checkpoint=False,
            interactive_only=True,
            category="gworker",
        )
        return CheckResult(
            id="gworker.appima",
            category="gworker",
            title="appima Portable Apps",
            severity=Severity.YELLOW,
            summary=f"{len(updates)} update{'s' if len(updates) != 1 else ''} available ({len(managed_lines)} managed)",
            details={
                "binary": binary,
                "managed_count": len(managed_lines),
                "updates": updates,
            },
            remediations=[remediation],
            duration_ms=ms,
        )

    return CheckResult(
        id="gworker.appima",
        category="gworker",
        title="appima Portable Apps",
        severity=Severity.GREEN,
        summary=f"{len(managed_lines)} managed app{'s' if len(managed_lines) != 1 else ''}, all up to date",
        details={
            "binary": binary,
            "managed_count": len(managed_lines),
            "updates": [],
        },
        duration_ms=ms,
    )


def collect_gworker_category(
    *,
    runner: CommandRunner = run_readonly,
    offline: bool = False,
    config: JanitorConfig | None = None,
    runtime_env: dict[str, str] | None = None,
) -> CategorySummary:
    _ = config
    env = runtime_env if runtime_env is not None else load_runtime_env()
    raw_checks: list[CheckResult | None] = [
        collect_krdp_and_ufw(runner, runtime_env=env),
        collect_docker_portainer(runner, runtime_env=env),
        collect_xchange_share(runner, runtime_env=env),
        collect_local_llm(runner, runtime_env=env),
        collect_gworker_update_timer(runner),
        collect_chrome_version(runner, offline=offline, runtime_env=env),
        collect_appima_status(runner, offline=offline, runtime_env=env),
    ]
    checks = [c for c in raw_checks if c is not None]
    return CategorySummary.from_checks("gworker", "gWorker Stack", checks)
