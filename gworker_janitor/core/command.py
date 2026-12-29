"""Safe, locale-independent read-only command execution and size parsing helpers."""

from __future__ import annotations

import os
import re
import subprocess
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


_PROC_LOCK = threading.Lock()
_ACTIVE_READONLY_PROCS: dict[int, set[subprocess.Popen[str]]] = {}


def cancel_active_readonly_commands(thread_id: int | None = None) -> int:
    """Terminate in-flight read-only subprocesses for one thread (or all threads if None).

    Used during GUI dialog/window shutdown so background QThread workers unblock
    immediately and exit cleanly instead of hitting Qt's running-thread abort.
    """
    procs: list[subprocess.Popen[str]] = []
    with _PROC_LOCK:
        if thread_id is None:
            for group in _ACTIVE_READONLY_PROCS.values():
                procs.extend(group)
        else:
            procs.extend(_ACTIVE_READONLY_PROCS.get(thread_id, ()))

    terminated = 0
    for proc in procs:
        if proc.poll() is not None:
            continue
        try:
            proc.terminate()
            terminated += 1
        except OSError:
            pass
    return terminated


@dataclass(slots=True)
class CommandResult:
    """Result of executing an external read-only command."""

    args: list[str]
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    not_found: bool = False

    @property
    def ok(self) -> bool:
        return not self.timed_out and not self.not_found and self.returncode == 0


class CommandRunner(Protocol):
    """Callable protocol allowing collectors to be unit-tested with mocked commands."""

    def __call__(
        self,
        args: Sequence[str],
        *,
        timeout: float = 8.0,
        env_extra: dict[str, str] | None = None,
    ) -> CommandResult: ...


def run_readonly(
    args: Sequence[str],
    *,
    timeout: float = 8.0,
    env_extra: dict[str, str] | None = None,
) -> CommandResult:
    """Run a read-only subprocess with LC_ALL=C and no shell expansion."""
    cmd = [str(a) for a in args]
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    env["NO_COLOR"] = "1"
    # Ensure ~/.local/bin is discoverable when launched from GUI / systemd user units
    local_bin = os.path.expanduser("~/.local/bin")
    current_path = env.get("PATH", "")
    if local_bin not in current_path.split(os.pathsep):
        env["PATH"] = f"{local_bin}{os.pathsep}{current_path}" if current_path else local_bin
    if env_extra:
        env.update(env_extra)

    tid = threading.get_ident()
    proc: subprocess.Popen[str] | None = None
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        with _PROC_LOCK:
            _ACTIVE_READONLY_PROCS.setdefault(tid, set()).add(proc)
        stdout, stderr = proc.communicate(timeout=timeout)
        return CommandResult(
            args=cmd,
            returncode=proc.returncode if proc.returncode is not None else 1,
            stdout=stdout or "",
            stderr=stderr or "",
        )
    except FileNotFoundError:
        return CommandResult(
            args=cmd,
            returncode=127,
            stdout="",
            stderr=f"Command not found: {cmd[0]}",
            not_found=True,
        )
    except subprocess.TimeoutExpired:
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                out, err = proc.communicate(timeout=1.0)
            except (subprocess.TimeoutExpired, OSError):
                out, err = "", ""
        else:
            out, err = "", ""
        return CommandResult(
            args=cmd,
            returncode=124,
            stdout=out or "",
            stderr=err or f"Timed out after {timeout}s",
            timed_out=True,
        )
    finally:
        if proc is not None:
            with _PROC_LOCK:
                group = _ACTIVE_READONLY_PROCS.get(tid)
                if group is not None:
                    group.discard(proc)
                    if not group:
                        _ACTIVE_READONLY_PROCS.pop(tid, None)


_SIZE_RE = re.compile(
    r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGTPE]?i?B|[KMGTPE]|B)?\s*$",
    re.IGNORECASE,
)

_UNIT_MULTIPLIERS: dict[str, int] = {
    "": 1,
    "b": 1,
    "k": 1024,
    "kb": 1000,
    "kib": 1024,
    "m": 1024**2,
    "mb": 1000**2,
    "mib": 1024**2,
    "g": 1024**3,
    "gb": 1000**3,
    "gib": 1024**3,
    "t": 1024**4,
    "tb": 1000**4,
    "tib": 1024**4,
    "p": 1024**5,
    "pb": 1000**5,
    "pib": 1024**5,
}


def parse_size_to_bytes(text: str) -> int | None:
    """Parse human-readable sizes (e.g. '32M', '201.2MB', '12.02GiB', '0B') into bytes."""
    match = _SIZE_RE.match(text.strip())
    if not match:
        return None
    value = float(match.group(1))
    unit = (match.group(2) or "").lower()
    mult = _UNIT_MULTIPLIERS.get(unit)
    if mult is None:
        return None
    return int(round(value * mult))


def format_bytes(num_bytes: int | float) -> str:
    """Format byte counts into concise binary units (B, KiB, MiB, GiB, TiB)."""
    value = float(max(0, num_bytes))
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024.0 or unit == "TiB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}" if value >= 10 else f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{int(num_bytes)} B"
