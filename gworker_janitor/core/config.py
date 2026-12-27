"""User configuration management for gworker-janitor."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path


def config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "gworker-janitor"


def config_path() -> Path:
    return config_dir() / "config.json"


@dataclass(slots=True)
class JanitorConfig:
    """Configurable thresholds and runtime options."""

    # Schema version for safe default threshold migrations
    config_version: int = 2

    # UI / CLI / agy language: "auto", "en", or "de"
    language: str = "auto"

    # Watcher cadence: "off", "daily", or "weekly"
    watcher_schedule: str = "off"

    # Arch & storage thresholds
    pacman_cache_warn_gib: float = 4.0
    pacman_cache_crit_gib: float = 8.0
    pacman_cache_reclaim_warn_mib: float = 500.0
    disk_warn_percent: int = 80
    disk_crit_percent: int = 90
    boot_warn_percent: int = 80
    boot_crit_percent: int = 92
    btrfs_alloc_warn_percent: int = 85
    btrfs_alloc_crit_percent: int = 95
    snapper_warn_count: int = 60
    snapper_crit_count: int = 100
    journal_warn_mib: float = 500.0
    journal_crit_mib: float = 1500.0
    docker_reclaim_warn_gib: float = 2.0
    docker_reclaim_crit_gib: float = 8.0
    arch_news_lookback_days: int = 45

    # Journald error thresholds (unique messages since boot) & user ignore patterns
    journal_err_warn_unique: int = 1
    journal_err_crit_unique: int = 25
    journal_ignore_patterns: list[str] = field(default_factory=list)

    # Thermal fallbacks when sensor hardware thresholds are absent (°C)
    cpu_temp_warn_c: float = 80.0
    cpu_temp_crit_c: float = 92.0
    gpu_temp_warn_c: float = 80.0
    gpu_temp_crit_c: float = 92.0
    nvme_temp_warn_c: float = 65.0
    nvme_temp_crit_c: float = 78.0

    # Antigravity CLI (`agy`) Layer 2 settings
    agy_binary: str = ""  # Empty = auto-detect
    agy_model: str = ""  # Empty = use agy default model
    agy_effort: str = "medium"
    agy_timeout_seconds: int = 120

    # Snapper config name for pre-janitor checkpoints
    snapper_config: str = "root"

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def load_config(path: Path | None = None) -> JanitorConfig:
    target = path or config_path()
    if not target.exists():
        return JanitorConfig()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return JanitorConfig()
        valid_keys = JanitorConfig.__dataclass_fields__.keys()
        filtered = {k: v for k, v in raw.items() if k in valid_keys}
        if "journal_ignore_patterns" in filtered:
            raw_pats = filtered["journal_ignore_patterns"]
            if isinstance(raw_pats, list):
                filtered["journal_ignore_patterns"] = [
                    str(p).strip() for p in raw_pats if str(p).strip()
                ]
            else:
                filtered["journal_ignore_patterns"] = []
        # Gently migrate untouched v0.1 defaults (2/5 GiB cache, 40/80 snapper) to v0.2 defaults
        if int(raw.get("config_version", 1)) < 2:
            if filtered.get("pacman_cache_warn_gib") == 2.0:
                filtered["pacman_cache_warn_gib"] = 4.0
            if filtered.get("pacman_cache_crit_gib") == 5.0:
                filtered["pacman_cache_crit_gib"] = 8.0
            if filtered.get("snapper_warn_count") == 40:
                filtered["snapper_warn_count"] = 60
            if filtered.get("snapper_crit_count") == 80:
                filtered["snapper_crit_count"] = 100
            filtered["config_version"] = 2
        return JanitorConfig(**filtered)
    except (OSError, ValueError, TypeError):
        return JanitorConfig()


def save_config(cfg: JanitorConfig, path: Path | None = None) -> Path:
    target = path or config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(cfg.to_dict(), indent=2) + "\n", encoding="utf-8")
    return target
