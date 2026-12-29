"""Layer 2 Co-Pilot: Antigravity CLI (`agy`) discovery, headless triage, and Konsole handoff.

Uses official supported `agy` CLI flags verified against `agy 1.5.25` and
https://antigravity.google/docs/cli/reference.md + headless.md:
  - `agy -p <prompt> --output-format json --json-schema <schema> --disable-slash-commands --print-timeout <N>s`
  - `agy --conversation <id>` or `agy -i <prompt>` inside Konsole for interactive troubleshooting.
"""

from __future__ import annotations

import difflib
import json
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gworker_janitor.core.command import CommandRunner, run_readonly
from gworker_janitor.core.config import JanitorConfig
from gworker_janitor.core.i18n import tr
from gworker_janitor.core.models import HealthReport, RemediationAction, Severity

AGY_INSTALL_CMD = "curl -fsSL https://antigravity.google/cli/install.sh | bash"

TRIAGE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "headline": {
            "type": "string",
            "description": "One-sentence overall health verdict for the workstation.",
        },
        "overall_assessment": {
            "type": "string",
            "description": "Concise plain-English triage summary (2-4 sentences).",
        },
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "check_id": {"type": "string"},
                    "severity": {"type": "string", "enum": ["green", "yellow", "red"]},
                    "explanation": {"type": "string"},
                    "recommendation": {"type": "string"},
                },
                "required": ["check_id", "severity", "explanation", "recommendation"],
            },
        },
        "proposed_fixes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "commands": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "requires_root": {"type": "boolean"},
                    "requires_snapper_checkpoint": {"type": "boolean"},
                    "interactive_only": {"type": "boolean"},
                },
                "required": [
                    "title",
                    "description",
                    "commands",
                    "requires_root",
                    "requires_snapper_checkpoint",
                ],
            },
        },
    },
    "required": ["headline", "overall_assessment", "findings", "proposed_fixes"],
}


@dataclass(slots=True)
class AgyStatus:
    available: bool
    binary_path: str | None = None
    version: str | None = None
    authenticated: bool | None = None  # True=signed in, False=not signed in, None=unknown/offline
    install_hint: str = (
        f"Install Antigravity CLI with `{AGY_INSTALL_CMD}`, then run `agy` once to sign in."
    )


@dataclass(slots=True)
class TriageFinding:
    check_id: str
    severity: Severity
    explanation: str
    recommendation: str


@dataclass(slots=True)
class TriageResult:
    ok: bool
    headline: str = ""
    overall_assessment: str = ""
    findings: list[TriageFinding] = field(default_factory=list)
    proposed_fixes: list[RemediationAction] = field(default_factory=list)
    raw_response: str = ""
    conversation_id: str | None = None
    duration_seconds: float | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    auth_required: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "headline": self.headline,
            "overall_assessment": self.overall_assessment,
            "findings": [
                {
                    "check_id": f.check_id,
                    "severity": f.severity.value,
                    "explanation": f.explanation,
                    "recommendation": f.recommendation,
                }
                for f in self.findings
            ],
            "proposed_fixes": [a.to_dict() for a in self.proposed_fixes],
            "conversation_id": self.conversation_id,
            "duration_seconds": self.duration_seconds,
            "usage": self.usage,
            "error": self.error,
            "auth_required": self.auth_required,
        }


_AUTH_ERROR_PHRASES = (
    "please sign in",
    "authentication required",
    "not authenticated",
    "not logged in",
    "launch the cli without arguments to sign in",
    "sign in to view account usage",
    "unauthorized",
)


def is_auth_error_text(text: str) -> bool:
    """Return True if `agy` output/stderr indicates the user is not signed in."""
    low = text.lower()
    return any(phrase in low for phrase in _AUTH_ERROR_PHRASES)


def check_agy_auth(
    status: AgyStatus,
    *,
    runner: CommandRunner = run_readonly,
) -> AgyStatus:
    """Check whether an installed `agy` binary is connected to a user account (0 AI tokens).

    Returns a copy of `AgyStatus` with `authenticated` set to:
      - True  when `agy usage --json` succeeds
      - False when `agy` explicitly reports sign-in / authentication is required
      - None  when offline or a transient network/timeout error occurs (never nags offline)
    """
    if not status.available or not status.binary_path:
        return status

    res = runner([status.binary_path, "usage", "--json"], timeout=6.0)
    combined = f"{res.stdout}\n{res.stderr}"
    if is_auth_error_text(combined):
        return AgyStatus(
            available=True,
            binary_path=status.binary_path,
            version=status.version,
            authenticated=False,
            install_hint=status.install_hint,
        )
    if res.ok:
        return AgyStatus(
            available=True,
            binary_path=status.binary_path,
            version=status.version,
            authenticated=True,
            install_hint=status.install_hint,
        )
    return AgyStatus(
        available=True,
        binary_path=status.binary_path,
        version=status.version,
        authenticated=None,
        install_hint=status.install_hint,
    )


def detect_agy(
    *,
    custom_binary: str = "",
    runner: CommandRunner = run_readonly,
) -> AgyStatus:
    """Locate the `agy` CLI binary and verify its version."""
    candidates: list[str] = []
    if custom_binary.strip():
        candidates.append(os.path.expanduser(custom_binary.strip()))
    on_path = shutil.which("agy")
    if on_path:
        candidates.append(on_path)
    local_bin = str(Path.home() / ".local" / "bin" / "agy")
    if local_bin not in candidates:
        candidates.append(local_bin)

    binary: str | None = None
    for cand in candidates:
        p = Path(cand)
        if p.is_file() and os.access(p, os.X_OK):
            binary = str(p)
            break

    if not binary:
        return AgyStatus(available=False)

    res = runner([binary, "--version"], timeout=5.0)
    version = res.stdout.strip().splitlines()[0] if res.ok and res.stdout.strip() else None
    return AgyStatus(available=True, binary_path=binary, version=version)


def collect_pacnew_diff(pacnew_path: str | Path, *, max_lines: int = 120) -> str:
    """Return a compact unified diff between an active `/etc/...` config and its `.pacnew` file."""
    p = Path(pacnew_path)
    if not p.name.endswith(".pacnew") or not p.is_file():
        return f"[Unable to read {p}]"
    base = p.with_name(p.name[: -len(".pacnew")])
    try:
        new_lines = p.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        old_lines = (
            base.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            if base.is_file()
            else []
        )
    except OSError as exc:
        return f"[Permission/read error diffing {p}: {exc}]"

    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=str(base),
            tofile=str(p),
            n=2,
        )
    )
    if not diff_lines:
        return f"[{p} is identical to {base}]"
    if len(diff_lines) > max_lines:
        diff_lines = diff_lines[:max_lines] + [f"\n... (truncated at {max_lines} lines)\n"]
    return "".join(diff_lines)


def build_triage_prompt(
    report: HealthReport,
    *,
    extra_context: str | None = None,
    user_question: str | None = None,
    language: str | None = None,
) -> str:
    """Build a token-efficient sysadmin triage prompt using ONLY the compact JSON report."""
    sections = [
        "You are an expert Arch Linux & gWorker workstation sysadmin co-pilot.",
        "Workstation profile: Arch Linux (linux-lts), KDE Plasma 6 Wayland, Btrfs + Snapper + grub-btrfs, "
        "Docker + Portainer CE, KRDP, ufw, Google Chrome (via gworker-update-chrome), and ~/Apps via appima.",
        "STRICT RULES:",
        "- Do NOT run any shell commands or modify any files; analyze only the data provided below.",
        "- Be concise, practical, and prioritize genuine issues over harmless noise.",
        "- Remember `journalctl -b -p err` entries are historical from earlier in the current boot: "
        "files, units, or rules mentioned in them may already have been deleted or fixed.",
        "- Make every proposed file inspection or cleanup command idempotent and guarded so an "
        "already-removed file never causes an error (e.g. `[ -f /path ] && cat /path || echo 'Not present (already removed)'`).",
        "- For any proposed system-level command (pacman, .pacnew, systemd, ufw), set "
        "`requires_snapper_checkpoint: true` and `requires_root: true` as appropriate.",
        f"- {tr('agy.lang_instruction', lang=language)}",
        "- Return JSON matching the requested schema.",
        "",
        "COMPACT_HEALTH_REPORT_JSON:",
        report.to_compact_json(),
    ]
    if extra_context and extra_context.strip():
        sections.extend(["", "ON_DEMAND_EXTRA_CONTEXT:", extra_context.strip()[:4000]])
    if user_question and user_question.strip():
        sections.extend(["", "USER_QUESTION:", user_question.strip()])
    return "\n".join(sections)


def parse_agy_envelope(stdout: str, stderr: str = "") -> TriageResult:
    """Parse the JSON envelope emitted by `agy -p ... --output-format json`."""
    text = stdout.strip()
    if not text:
        msg = stderr.strip() or "Empty output from `agy`."
        if is_auth_error_text(msg):
            return TriageResult(
                ok=False,
                error="Antigravity CLI is not authenticated yet. Run `agy` once in a terminal to sign in.",
                auth_required=True,
            )
        return TriageResult(ok=False, error=msg)

    try:
        envelope = json.loads(text)
    except ValueError:
        if is_auth_error_text(text) or is_auth_error_text(stderr):
            return TriageResult(
                ok=False,
                error="Antigravity CLI is not authenticated yet. Run `agy` once in a terminal to sign in.",
                auth_required=True,
            )
        # Non-JSON plain text fallback
        return TriageResult(
            ok=True,
            headline="Antigravity CLI Triage",
            overall_assessment=text,
            raw_response=text,
        )

    status = str(envelope.get("status", "")).upper()
    conv_id = envelope.get("conversation_id")
    duration = envelope.get("duration_seconds")
    usage = envelope.get("usage") if isinstance(envelope.get("usage"), dict) else {}
    raw_resp = str(envelope.get("response", ""))
    err_msg = envelope.get("error")

    if err_msg or (status and status not in ("SUCCESS", "OK")):
        err_str = str(err_msg or f"agy returned status: {status}")
        auth_req = is_auth_error_text(err_str) or is_auth_error_text(stderr)
        return TriageResult(
            ok=False,
            raw_response=raw_resp,
            conversation_id=str(conv_id) if conv_id else None,
            duration_seconds=float(duration) if isinstance(duration, (int, float)) else None,
            usage=usage,
            error=err_str,
            auth_required=auth_req,
        )

    structured = envelope.get("structured_output")
    if not isinstance(structured, dict) and raw_resp.strip().startswith("{"):
        try:
            structured = json.loads(raw_resp)
        except ValueError:
            structured = None

    if not isinstance(structured, dict):
        return TriageResult(
            ok=True,
            headline="Antigravity CLI Triage",
            overall_assessment=raw_resp.strip(),
            raw_response=raw_resp,
            conversation_id=str(conv_id) if conv_id else None,
            duration_seconds=float(duration) if isinstance(duration, (int, float)) else None,
            usage=usage,
        )

    findings: list[TriageFinding] = []
    for item in structured.get("findings", []):
        if not isinstance(item, dict):
            continue
        sev_raw = str(item.get("severity", "yellow")).lower()
        sev = Severity(sev_raw) if sev_raw in ("green", "yellow", "red") else Severity.YELLOW
        findings.append(
            TriageFinding(
                check_id=str(item.get("check_id", "")),
                severity=sev,
                explanation=str(item.get("explanation", "")),
                recommendation=str(item.get("recommendation", "")),
            )
        )

    proposed_fixes: list[RemediationAction] = []
    for idx, fix in enumerate(structured.get("proposed_fixes", []), start=1):
        if not isinstance(fix, dict):
            continue
        cmds = [str(c).strip() for c in fix.get("commands", []) if str(c).strip()]
        if not cmds:
            continue
        proposed_fixes.append(
            RemediationAction(
                id=f"agy-fix-{idx}",
                title=str(fix.get("title", f"Proposed Fix #{idx}")),
                description=str(fix.get("description", "")),
                commands=cmds,
                requires_root=bool(fix.get("requires_root", False)),
                requires_snapper_checkpoint=bool(fix.get("requires_snapper_checkpoint", False)),
                interactive_only=bool(fix.get("interactive_only", True)),
                category="agy",
                source="agy",
            )
        )

    return TriageResult(
        ok=True,
        headline=str(structured.get("headline", "Workstation Triage Complete")),
        overall_assessment=str(structured.get("overall_assessment", "")),
        findings=findings,
        proposed_fixes=proposed_fixes,
        raw_response=raw_resp,
        conversation_id=str(conv_id) if conv_id else None,
        duration_seconds=float(duration) if isinstance(duration, (int, float)) else None,
        usage=usage,
    )


def run_agy_triage(
    report: HealthReport,
    *,
    config: JanitorConfig | None = None,
    extra_context: str | None = None,
    user_question: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    language: str | None = None,
    runner: CommandRunner = run_readonly,
) -> TriageResult:
    """Run headless `agy` triage on the compact Layer 1 JSON health report."""
    cfg = config or JanitorConfig()
    status = detect_agy(custom_binary=cfg.agy_binary, runner=runner)
    if not status.available or not status.binary_path:
        return TriageResult(
            ok=False,
            error=f"`agy` CLI not found. {status.install_hint}",
        )

    prompt = build_triage_prompt(
        report,
        extra_context=extra_context,
        user_question=user_question,
        language=language,
    )
    timeout_sec = max(15, int(cfg.agy_timeout_seconds))
    cmd = [
        status.binary_path,
        "-p",
        prompt,
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(TRIAGE_JSON_SCHEMA, separators=(",", ":")),
        "--disable-slash-commands",
        "--print-timeout",
        f"{timeout_sec}s",
    ]

    chosen_model = (model if model is not None else cfg.agy_model).strip()
    if chosen_model:
        cmd.extend(["--model", chosen_model])

    chosen_effort = (effort if effort is not None else cfg.agy_effort).strip()
    if chosen_effort:
        cmd.extend(["--effort", chosen_effort])

    res = runner(cmd, timeout=float(timeout_sec + 15))
    if res.timed_out:
        return TriageResult(ok=False, error=f"`agy` triage timed out after {timeout_sec}s.")
    if res.not_found:
        return TriageResult(ok=False, error=f"`agy` binary not found: {status.binary_path}")

    parsed = parse_agy_envelope(res.stdout, res.stderr)
    if not parsed.ok and res.returncode != 0 and not parsed.error:
        parsed.error = res.stderr.strip() or f"`agy` exited with code {res.returncode}"
    return parsed


def build_konsole_handoff_command(
    report: HealthReport | None = None,
    *,
    conversation_id: str | None = None,
    focus_note: str | None = None,
    agy_binary: str | None = None,
    konsole_binary: str | None = None,
    language: str | None = None,
) -> list[str]:
    """Build the command to launch an interactive `agy` troubleshooting session in Konsole."""
    konsole = konsole_binary or shutil.which("konsole") or "konsole"
    agy = agy_binary or detect_agy().binary_path or "agy"

    if conversation_id:
        return [konsole, "--workdir", str(Path.home()), "-e", agy, "--conversation", conversation_id]

    intro_parts = [tr("agy.konsole_intro", lang=language)]
    if focus_note:
        intro_parts.append(f"Focus: {focus_note}")
    if report is not None:
        intro_parts.append(f"Compact health report JSON:\n{report.to_compact_json()}")

    return [konsole, "--workdir", str(Path.home()), "-e", agy, "-i", "\n\n".join(intro_parts)]


def build_agy_login_konsole_command(
    *,
    agy_binary: str | None = None,
    konsole_binary: str | None = None,
    language: str | None = None,
) -> list[str]:
    """Build a clean Konsole command that opens bare `agy` for one-time account sign-in."""
    konsole = konsole_binary or shutil.which("konsole") or "konsole"
    agy = agy_binary or detect_agy().binary_path or "agy"
    banner = tr("agy.login_banner", lang=language)
    script = f"printf '%s\\n\\n' {shlex.quote(banner)}; exec {shlex.quote(agy)}"
    return [konsole, "--workdir", str(Path.home()), "-e", "bash", "-c", script]


def launch_agy_in_konsole(
    report: HealthReport | None = None,
    *,
    conversation_id: str | None = None,
    focus_note: str | None = None,
    agy_binary: str | None = None,
) -> tuple[bool, str]:
    """Launch Konsole with an interactive `agy` session (non-blocking)."""
    konsole = shutil.which("konsole")
    if not konsole:
        return False, "`konsole` was not found in PATH."

    status = detect_agy(custom_binary=agy_binary or "")
    if not status.available or not status.binary_path:
        return False, f"`agy` CLI not found. {status.install_hint}"

    cmd = build_konsole_handoff_command(
        report,
        conversation_id=conversation_id,
        focus_note=focus_note,
        agy_binary=status.binary_path,
        konsole_binary=konsole,
    )
    try:
        subprocess.Popen(cmd, start_new_session=True)  # noqa: S603
        return True, tr("agy.konsole_opened")
    except OSError as exc:
        return False, f"Failed to launch Konsole: {exc}"
