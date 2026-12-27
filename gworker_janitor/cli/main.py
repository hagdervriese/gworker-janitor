"""Command-line interface for gworker-janitor.

Subcommands:
  gui       Launch the Qt 6 Command Center GUI (default when launched with a display)
  scan      Run fast, read-only Layer 1 health checks (zero AI tokens)
  triage    Run Layer 1 scan + Layer 2 Antigravity CLI (`agy`) plain-English triage
  open-agy  Open an interactive `agy` troubleshooting session in Konsole
  watch     Run Layer 1 health check and notify via KDE only on Yellow/Red issues
  service   Manage the quiet systemd --user background watcher (off / daily / weekly)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence

from gworker_janitor import __app_name__, __app_title__, __version__
from gworker_janitor.ai.agy_client import (
    collect_pacnew_diff,
    detect_agy,
    launch_agy_in_konsole,
    run_agy_triage,
)
from gworker_janitor.collectors.runner import run_full_scan
from gworker_janitor.core.config import load_config, save_config
from gworker_janitor.core.i18n import (
    VALID_LANGUAGE_PREFS,
    set_language,
    tr,
    tr_category,
    tr_check,
    tr_check_summary,
    tr_severity,
)
from gworker_janitor.core.models import HealthReport, Severity
from gworker_janitor.service.watcher import (
    disable_watcher,
    enable_watcher,
    get_watcher_status,
    send_health_notification,
)

_USE_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")

_ANSI = {
    Severity.GREEN: "\033[32m",
    Severity.YELLOW: "\033[33m",
    Severity.RED: "\033[31m",
}
_RESET = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[2m"


def _badge(sev: Severity) -> str:
    tag = f"[{tr_severity(sev.value):4s}]"
    if not _USE_COLOR:
        return tag
    return f"{_BOLD}{_ANSI[sev]}{tag}{_RESET}"


def _dim(text: str) -> str:
    return f"{_DIM}{text}{_RESET}" if _USE_COLOR else text


def _bold(text: str) -> str:
    return f"{_BOLD}{text}{_RESET}" if _USE_COLOR else text


def format_report_text(report: HealthReport) -> str:
    counts = report.counts()
    lines = [
        f"{_bold(__app_title__)} v{report.app_version} — {report.hostname} ({report.kernel})",
        f"{tr('cli.overall')} {_badge(report.overall_severity)}  "
        f"{tr('cli.counts', green=counts['green'], yellow=counts['yellow'], red=counts['red'])}  "
        f"{_dim(f'{report.scan_duration_ms} ms')}",
        "",
    ]
    for cat in report.categories:
        lines.append(f"{_badge(cat.severity)} {_bold(tr_category(cat.id, cat.title))}")
        for chk in cat.checks:
            lines.append(
                f"  {_badge(chk.severity)} {tr_check(chk.id, chk.title)}: {tr_check_summary(chk)}"
            )
        lines.append("")

    rems = report.all_remediations()
    if rems:
        lines.append(_bold(tr("cli.remediations_header")))
        for idx, rem in enumerate(rems, start=1):
            flags = []
            if rem.requires_root:
                flags.append(tr("rem.tag_root"))
            if rem.requires_snapper_checkpoint:
                flags.append(tr("rem.tag_snapper"))
            if rem.interactive_only:
                flags.append(tr("rem.tag_konsole"))
            meta = f" ({', '.join(flags)})" if flags else ""
            lines.append(f"  {idx}. {rem.title}{_dim(meta)}")
            for cmd in rem.commands:
                lines.append(f"       $ {cmd}")
        lines.append("")

    return "\n".join(lines).rstrip()


def _cmd_scan(args: argparse.Namespace) -> int:
    cfg = load_config()
    report = run_full_scan(offline=args.offline, config=cfg)

    if args.compact:
        print(report.to_compact_json())
    elif args.json:
        print(report.to_json(indent=2))
    else:
        print(format_report_text(report))

    if args.exit_code:
        if report.overall_severity == Severity.RED:
            return 20
        if report.overall_severity == Severity.YELLOW:
            return 10
    return 0


def _cmd_triage(args: argparse.Namespace) -> int:
    cfg = load_config()
    agy_status = detect_agy(custom_binary=cfg.agy_binary)
    if not agy_status.available:
        print(f"Error: `agy` CLI not found.\n{agy_status.install_hint}", file=sys.stderr)
        return 1

    if not args.json:
        print(tr("cli.scanning_layer1"), file=sys.stderr)
    report = run_full_scan(offline=args.offline, config=cfg)

    extra_parts: list[str] = []
    for pacnew in args.pacnew or []:
        extra_parts.append(collect_pacnew_diff(pacnew))
    extra_ctx = "\n\n".join(extra_parts) if extra_parts else None

    if not args.json:
        ver_str = f" v{agy_status.version}" if agy_status.version else ""
        print(
            tr("cli.sending_to_agy", bytes=len(report.to_compact_json()), ver=ver_str),
            file=sys.stderr,
        )

    result = run_agy_triage(
        report,
        config=cfg,
        extra_context=extra_ctx,
        user_question=args.ask,
        model=args.model,
        effort=args.effort,
    )

    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
        return 0 if result.ok else 1

    if not result.ok:
        print(tr("cli.triage_failed", err=result.error), file=sys.stderr)
        return 1

    print()
    print(_bold(result.headline))
    print(result.overall_assessment)
    print()

    if result.findings:
        print(_bold(tr("cli.findings_header")))
        for f in result.findings:
            print(f"  {_badge(f.severity)} [{f.check_id}] {f.explanation}")
            print(f"      -> {f.recommendation}")
        print()

    if result.proposed_fixes:
        print(_bold(tr("cli.fixes_header")))
        for idx, fix in enumerate(result.proposed_fixes, start=1):
            snap = tr("cli.snapper_recommended") if fix.requires_snapper_checkpoint else ""
            print(f"  {idx}. {fix.title}{snap}")
            if fix.description:
                print(f"     {fix.description}")
            for cmd in fix.commands:
                print(f"       $ {cmd}")
        print()

    meta_parts: list[str] = []
    if result.duration_seconds is not None:
        meta_parts.append(f"{result.duration_seconds:.1f}s")
    total_tok = result.usage.get("total_tokens")
    if total_tok is not None:
        meta_parts.append(f"{total_tok} tokens")
    if result.conversation_id:
        meta_parts.append(f"resume: agy --conversation {result.conversation_id}")
    if meta_parts:
        print(_dim(" · ".join(meta_parts)))
    return 0


def _cmd_open_agy(args: argparse.Namespace) -> int:
    cfg = load_config()
    report = None if args.conversation else run_full_scan(offline=args.offline, config=cfg)
    ok, msg = launch_agy_in_konsole(
        report,
        conversation_id=args.conversation,
        focus_note=args.focus,
        agy_binary=cfg.agy_binary,
    )
    stream = sys.stdout if ok else sys.stderr
    print(msg, file=stream)
    return 0 if ok else 1


def _cmd_watch(args: argparse.Namespace) -> int:
    cfg = load_config()
    report = run_full_scan(offline=args.offline, config=cfg)
    if args.notify:
        sent = send_health_notification(report)
        if report.overall_severity == Severity.GREEN:
            return 0
        if not sent:
            print(format_report_text(report), file=sys.stderr)
    else:
        print(format_report_text(report))
    return 0


def _cmd_service(args: argparse.Namespace) -> int:
    action = args.service_action
    if action == "status":
        st = get_watcher_status()
        print(f"{tr('cli.service_schedule'):12s}: {st.schedule}")
        print(f"{tr('cli.service_enabled'):12s}: {st.timer_enabled}")
        print(f"{tr('cli.service_active'):12s}: {st.timer_active}")
        if st.next_trigger:
            print(f"{tr('cli.service_next'):12s}: {st.next_trigger}")
        print(f"{tr('cli.service_unit_dir'):12s}: {st.unit_dir}")
        return 0
    if action == "enable":
        ok, msg = enable_watcher(args.schedule)
        print(msg, file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1
    if action == "disable":
        ok, msg = disable_watcher()
        print(msg, file=sys.stdout if ok else sys.stderr)
        return 0 if ok else 1
    return 1


def _cmd_ignore(args: argparse.Namespace) -> int:
    cfg = load_config()
    action = args.ignore_action
    if action == "list":
        if not cfg.journal_ignore_patterns:
            print(tr("cli.ignore_empty"))
            return 0
        for idx, pat in enumerate(cfg.journal_ignore_patterns, start=1):
            print(f"  {idx}. {pat}")
        return 0
    if action == "add":
        pat = args.pattern.strip()
        if not pat:
            return 1
        if pat in cfg.journal_ignore_patterns:
            print(tr("cli.ignore_exists", pattern=pat))
            return 0
        cfg.journal_ignore_patterns.append(pat)
        save_config(cfg)
        print(tr("cli.ignore_added", pattern=pat))
        return 0
    if action == "remove":
        target = args.target.strip()
        removed: str | None = None
        if target.isdigit():
            idx = int(target) - 1
            if 0 <= idx < len(cfg.journal_ignore_patterns):
                removed = cfg.journal_ignore_patterns.pop(idx)
        elif target in cfg.journal_ignore_patterns:
            cfg.journal_ignore_patterns.remove(target)
            removed = target
        if removed is None:
            print(tr("cli.ignore_not_found", pattern=target), file=sys.stderr)
            return 1
        save_config(cfg)
        print(tr("cli.ignore_removed", pattern=removed))
        return 0
    return 1


def _cmd_gui(_args: argparse.Namespace) -> int:
    try:
        from gworker_janitor.gui.app import main as gui_main
    except ImportError as exc:
        print(
            "Qt 6 GUI requires PySide6 (`PySide6-Essentials` or Arch package `pyside6`).\n"
            f"Import error: {exc}\n"
            "You can still use the zero-dependency CLI: `gworker-janitor scan` or `gworker-janitor triage`.",
            file=sys.stderr,
        )
        return 1
    return gui_main()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=__app_name__,
        description="Minimalist Arch Linux System Janitor & Health Command Center for gWorker.",
    )
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    parser.add_argument(
        "--lang",
        choices=list(VALID_LANGUAGE_PREFS),
        default=None,
        help="UI/CLI/agy language override: auto, en, or de",
    )

    sub = parser.add_subparsers(dest="command")

    # gui
    sub.add_parser("gui", help="Launch the Qt 6 Command Center GUI")

    # scan
    p_scan = sub.add_parser("scan", help="Run fast read-only Layer 1 health checks (zero tokens)")
    p_scan.add_argument("--json", action="store_true", help="Output full structured JSON report")
    p_scan.add_argument("--compact", action="store_true", help="Output compact AI-ready JSON report")
    p_scan.add_argument("--offline", action="store_true", help="Skip network checks (Arch News, Chrome API, appima)")
    p_scan.add_argument(
        "--exit-code",
        action="store_true",
        help="Exit 0 for Green, 10 for Yellow, 20 for Red",
    )

    # triage
    p_triage = sub.add_parser("triage", help="Run Layer 1 scan + Layer 2 `agy` AI triage")
    p_triage.add_argument("--offline", action="store_true", help="Skip Layer 1 network checks")
    p_triage.add_argument("--model", default=None, help="Override `agy --model` for this run")
    p_triage.add_argument("--effort", default=None, help="Override `agy --effort` (low|medium|high)")
    p_triage.add_argument(
        "--pacnew",
        action="append",
        help="Include a compact diff of a specific /etc/*.pacnew file on demand",
    )
    p_triage.add_argument("--ask", default=None, help="Optional specific question for `agy`")
    p_triage.add_argument("--json", action="store_true", help="Output triage result as JSON")

    # open-agy
    p_open = sub.add_parser("open-agy", help="Open interactive `agy` troubleshooting in Konsole")
    p_open.add_argument("--offline", action="store_true", help="Skip Layer 1 network checks")
    p_open.add_argument("--conversation", default=None, help="Resume an existing `agy` conversation ID")
    p_open.add_argument("--focus", default=None, help="Optional issue focus note")

    # watch
    p_watch = sub.add_parser("watch", help="Run Layer 1 read-only check for background watcher")
    p_watch.add_argument(
        "--notify",
        action="store_true",
        help="Send KDE notification only when Yellow/Red issues are found (silent on Green)",
    )
    p_watch.add_argument("--offline", action="store_true", help="Skip network checks")

    # service
    p_svc = sub.add_parser("service", help="Manage the quiet systemd --user background watcher")
    svc_sub = p_svc.add_subparsers(dest="service_action", required=True)
    svc_sub.add_parser("status", help="Show watcher timer status")
    p_en = svc_sub.add_parser("enable", help="Enable background watcher timer")
    p_en.add_argument("schedule", choices=["daily", "weekly"], default="daily", nargs="?")
    svc_sub.add_parser("disable", help="Disable and remove background watcher timer")

    # ignore
    p_ign = sub.add_parser("ignore", help="Manage ignored boot journal error patterns")
    ign_sub = p_ign.add_subparsers(dest="ignore_action", required=True)
    ign_sub.add_parser("list", help="List configured journal ignore patterns")
    p_ign_add = ign_sub.add_parser("add", help="Add a substring (or re:<regex>) ignore pattern")
    p_ign_add.add_argument("pattern", help="Substring or re:<regex> to ignore")
    p_ign_rm = ign_sub.add_parser("remove", help="Remove an ignore pattern by number or exact text")
    p_ign_rm.add_argument("target", help="1-based index from `ignore list` or exact pattern")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    cfg = load_config()
    set_language(args.lang or cfg.language)

    if args.command is None:
        # Mirror appima: launch GUI by default when a graphical session is active & PySide6 exists
        has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        if has_display:
            try:
                import PySide6  # noqa: F401
            except ImportError:
                pass
            else:
                return _cmd_gui(args)
        # Headless fallback: run fast Layer 1 scan
        args.json = False
        args.compact = False
        args.offline = False
        args.exit_code = False
        return _cmd_scan(args)

    dispatch = {
        "gui": _cmd_gui,
        "scan": _cmd_scan,
        "triage": _cmd_triage,
        "open-agy": _cmd_open_agy,
        "watch": _cmd_watch,
        "service": _cmd_service,
        "ignore": _cmd_ignore,
    }
    return dispatch[args.command](args)
