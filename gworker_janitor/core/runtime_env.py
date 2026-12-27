"""Reader for /var/lib/gworker/runtime.env and systemd unit LoadState fallback checks."""

from __future__ import annotations

from pathlib import Path

from gworker_janitor.core.command import CommandRunner, run_readonly

RUNTIME_ENV_PATH = Path("/var/lib/gworker/runtime.env")

OPTIONAL_SERVICE_FLAGS: tuple[str, ...] = (
    "GWORKER_INSTALL_DOCKER",
    "GWORKER_INSTALL_PORTAINER",
    "GWORKER_ENABLE_HEADLESS_RDP",
    "GWORKER_ENABLE_XCHANGE_SHARE",
    "GWORKER_INSTALL_LOCAL_LLM",
    "GWORKER_INSTALL_APPIMA",
    "GWORKER_INSTALL_GOOGLE_CHROME",
)


def parse_runtime_env(text: str) -> dict[str, str]:
    """Parse bash-style KEY=\"value\" assignments from /var/lib/gworker/runtime.env."""
    env: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        env[key] = val
    return env


def load_runtime_env(path: str | Path = RUNTIME_ENV_PATH) -> dict[str, str]:
    """Read /var/lib/gworker/runtime.env if present; return empty dict otherwise."""
    p = Path(path)
    if not p.is_file():
        return {}
    try:
        return parse_runtime_env(p.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return {}


def is_feature_disabled(env: dict[str, str] | None, key: str) -> bool:
    """Return True only when `key` is explicitly set to 'false' (or '0'/'no') in runtime.env."""
    if not env or key not in env:
        return False
    return env[key].strip().lower() in ("false", "0", "no")


def is_feature_enabled(env: dict[str, str] | None, key: str) -> bool:
    """Return True only when `key` is explicitly set to 'true' (or '1'/'yes') in runtime.env."""
    if not env or key not in env:
        return False
    return env[key].strip().lower() in ("true", "1", "yes")


def unit_load_state(
    runner: CommandRunner = run_readonly,
    unit: str = "",
    *,
    user: bool = False,
) -> str | None:
    """Query `systemctl [--user] show -p LoadState --value <unit>`."""
    if not unit:
        return None
    cmd = ["systemctl"]
    if user:
        cmd.append("--user")
    cmd.extend(["show", "-p", "LoadState", "--value", unit])
    res = runner(cmd, timeout=5.0)
    if not res.ok:
        return None
    state = res.stdout.strip().splitlines()[0].strip() if res.stdout.strip() else ""
    return state or None


def is_unit_missing(
    runner: CommandRunner = run_readonly,
    unit: str = "",
    *,
    user: bool = False,
) -> bool:
    """Return True when systemd reports LoadState == 'not-found' for the unit."""
    return unit_load_state(runner, unit, user=user) == "not-found"
