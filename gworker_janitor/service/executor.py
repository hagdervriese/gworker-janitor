"""Safe, reviewable remediation executor with optional Snapper checkpoints.

Non-negotiable guardrails:
  - Nothing is ever executed automatically without explicit user review & confirmation.
  - Every command is rendered verbatim into a human-readable ExecutionPlan first.
  - System-level fixes default to creating a named Snapper checkpoint (`pre-janitor: ...`)
    so changes remain 100% reversible from GRUB.
  - Root elevation uses `pkexec` (for non-interactive actions) or interactive `konsole`
    with `sudo` / `pkexec` so the user sees every step live.
"""

from __future__ import annotations

import shlex
import shutil
import subprocess
from dataclasses import dataclass, field

from gworker_janitor.core.models import RemediationAction


@dataclass(slots=True)
class ExecutionPlan:
    """Explicit shell plan reviewed by the user before any remediation runs."""

    actions: list[RemediationAction]
    commands: list[str]
    requires_root: bool
    interactive_only: bool
    snapper_checkpoint_command: str | None = None
    warnings: list[str] = field(default_factory=list)

    def render_preview(self) -> str:
        lines: list[str] = ["set -e"]
        if self.snapper_checkpoint_command:
            lines.append("# 1. Create reversible Snapper checkpoint")
            lines.append(self.snapper_checkpoint_command)
            lines.append("")
        lines.append("# 2. Selected remediation commands")
        lines.extend(self.commands)
        return "\n".join(lines)


@dataclass(slots=True)
class ExecutionResult:
    ok: bool
    returncode: int
    stdout: str = ""
    stderr: str = ""
    launched_in_konsole: bool = False


def build_execution_plan(
    actions: list[RemediationAction],
    *,
    create_snapper_checkpoint: bool = True,
    snapper_config: str = "root",
) -> ExecutionPlan:
    """Compile selected RemediationActions into a reviewable, explicit command plan."""
    if not actions:
        return ExecutionPlan(
            actions=[],
            commands=[],
            requires_root=False,
            interactive_only=False,
        )

    requires_root = any(a.requires_root for a in actions)
    interactive_only = any(a.interactive_only for a in actions)
    needs_snapper = any(a.requires_snapper_checkpoint for a in actions)

    commands: list[str] = []
    for action in actions:
        commands.extend(action.commands)

    snapper_cmd: str | None = None
    if create_snapper_checkpoint and needs_snapper:
        short_titles = ", ".join(a.title for a in actions[:3])
        if len(actions) > 3:
            short_titles += f" (+{len(actions) - 3} more)"
        desc = f"pre-janitor: {short_titles}"[:90]
        snapper_cmd = (
            f"snapper -c {shlex.quote(snapper_config)} create "
            f"--cleanup-algorithm number -d {shlex.quote(desc)}"
        )
        requires_root = True

    return ExecutionPlan(
        actions=list(actions),
        commands=commands,
        requires_root=requires_root,
        interactive_only=interactive_only,
        snapper_checkpoint_command=snapper_cmd,
    )


def render_konsole_script(plan: ExecutionPlan) -> str:
    """Render the bash script executed inside an interactive Konsole session."""
    script_lines = [
        "set -e",
        "echo '=== gWorker Janitor — Reviewable Remediation Session ==='",
        "echo ''",
    ]
    if plan.snapper_checkpoint_command:
        prefix = "sudo " if plan.requires_root else ""
        script_lines.append("echo '[Checkpoint] Creating Snapper snapshot...'")
        script_lines.append(f"{prefix}{plan.snapper_checkpoint_command}")
        script_lines.append("echo ''")

    for cmd in plan.commands:
        needs_sudo = plan.requires_root and not cmd.lstrip().startswith(
            ("sudo ", "systemctl --user", "docker ", '"')
        )
        run_line = f"sudo {cmd}" if needs_sudo else cmd
        script_lines.append(f"printf '%s\\n' {shlex.quote('+ ' + run_line)}")
        script_lines.append(run_line)

    script_lines.extend(
        [
            "echo ''",
            "echo '=== Done. Close this Konsole window when finished. ==='",
        ]
    )
    return "\n".join(script_lines)


def execute_in_konsole(plan: ExecutionPlan) -> ExecutionResult:
    """Launch the reviewed ExecutionPlan inside an interactive Konsole window."""
    if not plan.commands:
        return ExecutionResult(ok=False, returncode=1, stderr="No commands selected.")

    konsole = shutil.which("konsole")
    if not konsole:
        return ExecutionResult(ok=False, returncode=127, stderr="`konsole` not found in PATH.")

    full_script = render_konsole_script(plan)

    try:
        subprocess.Popen(  # noqa: S603
            [konsole, "--hold", "-e", "bash", "-c", full_script],
            start_new_session=True,
        )
        return ExecutionResult(
            ok=True,
            returncode=0,
            stdout="Launched remediation session in Konsole.",
            launched_in_konsole=True,
        )
    except OSError as exc:
        return ExecutionResult(ok=False, returncode=1, stderr=f"Failed to launch Konsole: {exc}")


def execute_plan(
    plan: ExecutionPlan,
    *,
    confirmed: bool = False,
    prefer_konsole: bool = False,
) -> ExecutionResult:
    """Execute a reviewed plan ONLY when `confirmed=True`."""
    if not confirmed:
        return ExecutionResult(
            ok=False,
            returncode=1,
            stderr="Execution refused: explicit user confirmation is required.",
        )

    if not plan.commands:
        return ExecutionResult(ok=False, returncode=1, stderr="No commands in execution plan.")

    if prefer_konsole or plan.interactive_only:
        return execute_in_konsole(plan)

    script = plan.render_preview()
    if plan.requires_root:
        pkexec = shutil.which("pkexec")
        if not pkexec:
            return execute_in_konsole(plan)
        cmd = [pkexec, "bash", "-ec", script]
    else:
        cmd = ["bash", "-ec", script]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
        return ExecutionResult(
            ok=proc.returncode == 0,
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )
    except OSError as exc:
        return ExecutionResult(ok=False, returncode=1, stderr=str(exc))
