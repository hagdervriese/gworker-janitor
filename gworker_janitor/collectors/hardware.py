"""Layer 1 Collector: Hardware & Cooling.

Checks:
  1. CPU, GPU, and NVMe temperatures & fan telemetry (`sensors -j`)
  2. NVMe / SSD presence and health (`/sys/class/nvme` + optional `nvme`/`smartctl`)
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from gworker_janitor.core.command import CommandRunner, run_readonly
from gworker_janitor.core.config import JanitorConfig
from gworker_janitor.core.models import CategorySummary, CheckResult, Severity


def _classify_chip(chip_name: str) -> str:
    low = chip_name.lower()
    if any(k in low for k in ("k10temp", "coretemp", "zenpower", "cpu")):
        return "cpu"
    if any(k in low for k in ("amdgpu", "nouveau", "nvidia", "radeon", "i915")):
        return "gpu"
    if "nvme" in low:
        return "nvme"
    return "other"


def _sane_threshold(value: float | None) -> float | None:
    """Filter bogus firmware thresholds like 65261.85°C or -273.15°C."""
    if value is None:
        return None
    if 30.0 <= value <= 130.0:
        return value
    return None


def parse_sensors_json(
    stdout: str,
    *,
    config: JanitorConfig | None = None,
) -> tuple[Severity, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse `sensors -j` output into structured thermal & fan readings."""
    cfg = config or JanitorConfig()
    raw = json.loads(stdout)
    readings: list[dict[str, Any]] = []
    fans: list[dict[str, Any]] = []
    worst = Severity.GREEN

    for chip_name, chip_data in raw.items():
        if not isinstance(chip_data, dict):
            continue
        kind = _classify_chip(chip_name)

        for feature_name, feature_data in chip_data.items():
            if not isinstance(feature_data, dict):
                continue

            # Fan speeds
            for key, val in feature_data.items():
                if key.startswith("fan") and key.endswith("_input") and isinstance(val, (int, float)):
                    fans.append(
                        {
                            "chip": chip_name,
                            "label": feature_name,
                            "rpm": int(round(val)),
                        }
                    )

            # Temperature inputs
            temp_input: float | None = None
            temp_max: float | None = None
            temp_crit: float | None = None
            for key, val in feature_data.items():
                if not isinstance(val, (int, float)):
                    continue
                if key.startswith("temp") and key.endswith("_input"):
                    temp_input = float(val)
                elif key.startswith("temp") and key.endswith("_max"):
                    temp_max = _sane_threshold(float(val))
                elif key.startswith("temp") and key.endswith("_crit"):
                    temp_crit = _sane_threshold(float(val))

            if temp_input is None:
                continue

            # Determine thresholds
            if kind == "cpu":
                default_warn, default_crit = cfg.cpu_temp_warn_c, cfg.cpu_temp_crit_c
            elif kind == "gpu":
                default_warn, default_crit = cfg.gpu_temp_warn_c, cfg.gpu_temp_crit_c
            elif kind == "nvme":
                default_warn, default_crit = cfg.nvme_temp_warn_c, cfg.nvme_temp_crit_c
            else:
                default_warn, default_crit = 80.0, 95.0

            crit_c = temp_crit if temp_crit is not None else default_crit
            warn_c = temp_max if temp_max is not None else min(default_warn, crit_c - 8.0)
            if warn_c >= crit_c:
                warn_c = crit_c - 5.0

            if temp_input >= crit_c:
                sev = Severity.RED
            elif temp_input >= warn_c:
                sev = Severity.YELLOW
            else:
                sev = Severity.GREEN

            worst = Severity.worst([worst, sev])
            readings.append(
                {
                    "chip": chip_name,
                    "kind": kind,
                    "label": feature_name,
                    "temp_c": round(temp_input, 1),
                    "warn_c": round(warn_c, 1),
                    "crit_c": round(crit_c, 1),
                    "severity": sev.value,
                }
            )

    return worst, readings, fans


def collect_sensors(
    runner: CommandRunner = run_readonly,
    *,
    config: JanitorConfig | None = None,
) -> CheckResult:
    t0 = time.monotonic()
    res = runner(["sensors", "-j"], timeout=5.0)
    ms = int((time.monotonic() - t0) * 1000)

    if res.not_found:
        return CheckResult(
            id="hardware.sensors",
            category="hardware",
            title="CPU / GPU / NVMe Thermals",
            severity=Severity.YELLOW,
            summary="`lm_sensors` (`sensors`) not installed",
            details={"available": False},
            duration_ms=ms,
        )

    if not res.ok:
        return CheckResult(
            id="hardware.sensors",
            category="hardware",
            title="CPU / GPU / NVMe Thermals",
            severity=Severity.YELLOW,
            summary="Could not read hardware sensors",
            details={"stderr": res.stderr.strip()[:250]},
            duration_ms=ms,
        )

    try:
        severity, readings, fans = parse_sensors_json(res.stdout, config=config)
    except (ValueError, TypeError) as exc:
        return CheckResult(
            id="hardware.sensors",
            category="hardware",
            title="CPU / GPU / NVMe Thermals",
            severity=Severity.YELLOW,
            summary="Could not parse `sensors -j` output",
            details={"error": str(exc)},
            duration_ms=ms,
        )

    if not readings:
        return CheckResult(
            id="hardware.sensors",
            category="hardware",
            title="CPU / GPU / NVMe Thermals",
            severity=Severity.GREEN,
            summary="No thermal sensors reported",
            details={"readings": [], "fans": fans},
            duration_ms=ms,
        )

    # Summarize peak temperature per hardware class
    peaks: dict[str, float] = {}
    for r in readings:
        kind = str(r["kind"])
        if kind in ("cpu", "gpu", "nvme"):
            temp = float(r["temp_c"])
            if kind not in peaks or temp > peaks[kind]:
                peaks[kind] = temp

    parts = []
    for key, label in (("cpu", "CPU"), ("gpu", "GPU"), ("nvme", "NVMe")):
        if key in peaks:
            parts.append(f"{label} {peaks[key]:.1f}°C")
    summary = ", ".join(parts) if parts else f"{len(readings)} sensors nominal"
    if fans:
        summary += f" · Fan {fans[0]['rpm']} RPM"

    return CheckResult(
        id="hardware.sensors",
        category="hardware",
        title="CPU / GPU / NVMe Thermals",
        severity=severity,
        summary=summary,
        details={"peaks_c": peaks, "readings": readings, "fans": fans},
        duration_ms=ms,
    )


def collect_nvme_health(
    runner: CommandRunner = run_readonly,
    *,
    sys_nvme_dir: str | Path = "/sys/class/nvme",
) -> CheckResult:
    t0 = time.monotonic()
    base = Path(sys_nvme_dir)
    devices: list[dict[str, object]] = []
    worst = Severity.GREEN

    if base.is_dir():
        for entry in sorted(base.iterdir()):
            if not entry.name.startswith("nvme"):
                continue
            model = _read_sysfs(entry / "model")
            firmware = _read_sysfs(entry / "firmware_rev")
            state = _read_sysfs(entry / "state")
            dev_info: dict[str, object] = {
                "device": entry.name,
                "model": model,
                "firmware": firmware,
                "state": state or "unknown",
            }
            if state and state.lower() != "live":
                worst = Severity.RED

            # Optional SMART check if `nvme` CLI is installed and accessible non-root
            smart_res = runner(["nvme", "smart-log", f"/dev/{entry.name}", "-o", "json"], timeout=5.0)
            if smart_res.ok and smart_res.stdout.strip():
                try:
                    smart = json.loads(smart_res.stdout)
                    crit_warn = int(smart.get("critical_warning", 0))
                    pct_used = int(smart.get("percentage_used", 0))
                    media_errs = int(smart.get("media_errors", 0))
                    dev_info["smart"] = {
                        "critical_warning": crit_warn,
                        "percentage_used": pct_used,
                        "media_errors": media_errs,
                    }
                    if crit_warn > 0 or media_errs > 0 or pct_used >= 95:
                        worst = Severity.RED
                    elif pct_used >= 80:
                        worst = Severity.worst([worst, Severity.YELLOW])
                except (ValueError, TypeError):
                    pass

            devices.append(dev_info)

    ms = int((time.monotonic() - t0) * 1000)

    if not devices:
        return CheckResult(
            id="hardware.nvme",
            category="hardware",
            title="NVMe / SSD Health",
            severity=Severity.GREEN,
            summary="No NVMe controllers detected in /sys/class/nvme",
            details={"devices": []},
            duration_ms=ms,
        )

    labels = [
        f"{d['device']} ({d['model'] or 'NVMe'}: {d['state']})"
        for d in devices
    ]
    return CheckResult(
        id="hardware.nvme",
        category="hardware",
        title="NVMe / SSD Health",
        severity=worst,
        summary="; ".join(labels),
        details={"devices": devices},
        duration_ms=ms,
    )


def _read_sysfs(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def collect_hardware_category(
    *,
    runner: CommandRunner = run_readonly,
    config: JanitorConfig | None = None,
) -> CategorySummary:
    checks = [
        collect_sensors(runner, config=config),
        collect_nvme_health(runner),
    ]
    return CategorySummary.from_checks("hardware", "Hardware & Cooling", checks)
