"""Lightweight, zero-dependency multi-language (i18n) support for gworker-janitor.

Currently supports English (`en`) and German (`de`), with automatic system locale
detection (`auto`) and live language switching in the Qt 6 GUI.
"""

from __future__ import annotations

import locale
import os
from typing import Any

SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "de")
VALID_LANGUAGE_PREFS: tuple[str, ...] = ("auto", "en", "de")

_ACTIVE_LANGUAGE: str = "en"


def detect_system_language() -> str:
    """Detect preferred supported language from environment / OS locale."""
    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        val = os.environ.get(env_key, "").strip()
        if not val:
            continue
        # Handle colon-separated LANGUAGE like "de_DE:de:en"
        first = val.split(":")[0].lower()
        if first.startswith("de"):
            return "de"
        if first.startswith("en"):
            return "en"
    try:
        loc = locale.getlocale()[0] or ""
        if loc.lower().startswith("de"):
            return "de"
    except ValueError:
        pass
    return "en"


def resolve_language(pref: str = "auto") -> str:
    """Resolve 'auto' or an explicit language code to a supported code ('en' or 'de')."""
    low = (pref or "auto").strip().lower()
    if low in SUPPORTED_LANGUAGES:
        return low
    return detect_system_language()


def set_language(pref: str = "auto") -> str:
    """Set the process-wide active UI/CLI language and return the resolved code."""
    global _ACTIVE_LANGUAGE
    _ACTIVE_LANGUAGE = resolve_language(pref)
    return _ACTIVE_LANGUAGE


def get_language() -> str:
    return _ACTIVE_LANGUAGE


def language_display_name(code: str) -> str:
    return {"auto": "Auto", "en": "English", "de": "Deutsch"}.get(code, code)


# ---------------------------------------------------------------------------
# Translation Catalogs (English fallback + German)
# ---------------------------------------------------------------------------

_CATALOG: dict[str, dict[str, str]] = {
    "en": {
        # Severity badges
        "sev.green": "OK",
        "sev.yellow": "WARN",
        "sev.red": "CRIT",
        "sev.scanning": "SCANNING...",
        "sev.error": "ERROR",
        # Category titles (keyed by category.id)
        "cat.arch": "Arch Maintenance",
        "cat.system": "System & Logs",
        "cat.storage": "Storage, Btrfs & Snapper",
        "cat.gworker": "gWorker Stack",
        "cat.hardware": "Hardware & Cooling",
        # Check titles (keyed by check.id)
        "chk.arch.updates": "Pending Arch Updates",
        "chk.arch.news": "Arch Linux News",
        "chk.arch.orphans": "Orphan Packages",
        "chk.arch.pacnew": "Pacnew / Pacsave Files",
        "chk.arch.cache": "Pacman Cache",
        "chk.arch.kernel": "Kernel Sync",
        "chk.system.failed_units": "Failed Systemd Units",
        "chk.system.journal_errors": "Boot Journal Errors",
        "chk.storage.disks": "Filesystem Usage",
        "chk.storage.btrfs": "Btrfs Allocation",
        "chk.storage.snapper": "Snapper Snapshots",
        "chk.storage.journal": "Journald Disk Usage",
        "chk.storage.docker": "Docker Storage",
        "chk.gworker.krdp_ufw": "KRDP & Firewall (UFW)",
        "chk.gworker.docker_portainer": "Docker & Portainer CE",
        "chk.gworker.xchange_share": "Xchange LAN Share (SMB)",
        "chk.gworker.local_llm": "Local LLM (Ollama)",
        "chk.gworker.update_timer": "gWorker Update Timer",
        "chk.gworker.chrome": "Google Chrome",
        "chk.gworker.appima": "appima Portable Apps",
        "chk.hardware.sensors": "CPU / GPU / NVMe Thermals",
        "chk.hardware.nvme": "NVMe / SSD Health",
        # GUI Top Banner & Controls
        "gui.subtitle_initial": "Read-only Layer 1 collector (zero AI tokens)",
        "gui.subtitle_report": "{hostname} · {kernel} · OK {green} · Warn {yellow} · Crit {red} · {ms} ms",
        "gui.watcher_label": "Watcher:",
        "gui.watcher_tooltip": "Quiet systemd --user timer (zero idle RAM, zero AI tokens; notifies only on Yellow/Red)",
        "gui.watcher_off": "Off",
        "gui.watcher_daily": "Daily",
        "gui.watcher_weekly": "Weekly",
        "gui.lang_label": "Language:",
        "gui.lang_auto": "Auto",
        "gui.offline": "Offline",
        "gui.offline_tooltip": "Skip network checks (Arch News, Chrome API, appima check)",
        "gui.scan_now": "Scan Now",
        "gui.apps_btn": "Apps…",
        "gui.apps_tooltip": "Review installed graphical apps (least used first) and remove unwanted ones",
        "gui.review_fixes": "Review Fixes ({count})",
        # Installed Apps Dialog
        "apps.title": "Installed Apps — gWorker Janitor",
        "apps.intro": (
            "Your installed graphical applications, sorted with the least-used apps at the top. "
            "Review and remove apps you no longer need. Core desktop and system packages are hidden."
        ),
        "apps.filter_placeholder": "Filter apps…",
        "apps.loading": "Loading installed graphical apps…",
        "apps.empty": "No removable graphical applications found.",
        "apps.no_matches": "No apps match your filter.",
        "apps.uninstall_btn": "Uninstall",
        "apps.refresh_btn": "Refresh",
        "apps.close_btn": "Close",
        "apps.status_count": "{count} graphical app(s) — least used at top",
        "apps.status_launched": "Opened uninstall for {name} in Konsole. Click Refresh after it completes.",
        "apps.status_rescan": "App changes detected — refreshing system health scan…",
        "gui.details_show": "Details",
        "gui.details_hide": "Hide",
        "gui.click_for_details": "Click to expand details",
        "gui.no_extra_details": "No additional details for this check.",
        "gui.manage_ignores": "Manage Ignored Errors…",
        # Journal Ignore Dialog
        "ign.title": "Journal Error Ignore List — gWorker Janitor",
        "ign.intro": (
            "Ignore known harmless boot journal messages so they do not trigger Yellow/Red alerts. "
            "Ignored lines are still counted in the summary. Patterns match case-insensitive substrings "
            "(or regex when prefixed with `re:`)."
        ),
        "ign.active_heading": "Active Boot Errors (click an entry to pre-fill pattern):",
        "ign.active_empty": "No active boot journal errors right now.",
        "ign.pattern_label": "Pattern to ignore:",
        "ign.pattern_placeholder": "e.g. Unsupported screen format RA24  or  p5-droid-install-",
        "ign.add_btn": "Add Pattern",
        "ign.saved_heading": "Saved Ignore Patterns:",
        "ign.saved_empty": "No ignore patterns configured yet.",
        "ign.remove_btn": "Remove Selected",
        "ign.export_btn": "Export Active Errors…",
        "ign.export_title": "Export Active Boot Journal Errors",
        "ign.export_filter": "Text Files (*.txt);;All Files (*)",
        "ign.export_ok_title": "Export Complete",
        "ign.export_ok_body": "Exported {count} active error group(s) to:\n{path}",
        "ign.export_err_title": "Export Failed",
        "ign.export_err_body": "Could not write file:\n{err}",
        "ign.close_btn": "Save & Close",
        "ign.status_updated": "Updated journal ignore list ({count} pattern(s)). Re-scanning...",
        # CLI ignore messages
        "cli.ignore_empty": "No journal ignore patterns configured.",
        "cli.ignore_added": "Added journal ignore pattern: {pattern}",
        "cli.ignore_exists": "Pattern already in ignore list: {pattern}",
        "cli.ignore_removed": "Removed journal ignore pattern: {pattern}",
        "cli.ignore_not_found": "Pattern not found: {pattern}",
        # GUI Co-Pilot Panel
        "gui.copilot_title": "Janitor Co-Pilot (agy)",
        "gui.agy_ready": "agy ready",
        "gui.agy_missing": "agy not installed",
        "gui.agy_signin_needed": "agy: sign in optional",
        "gui.agy_auth_title": "Antigravity CLI (agy) is not connected yet",
        "gui.agy_auth_body": (
            "All local health checks work normally without an account. "
            "Sign in once in Konsole whenever you want AI Janitor Reports."
        ),
        "gui.agy_connect_btn": "Connect agy in Konsole",
        "gui.agy_recheck_btn": "Re-check",
        "gui.agy_auth_dlg_title": "Connect Antigravity CLI (agy)",
        "gui.agy_auth_dlg_body": (
            "Antigravity CLI (`agy`) is installed, but not signed in to your account yet.\n\n"
            "All local health checks work without signing in. Would you like to open `agy` in "
            "Konsole now to connect your account so AI Janitor Reports can run?"
        ),
        "gui.status_agy_login_opened": "Opened `agy` in Konsole for sign-in. Status will refresh when you close it.",
        "gui.status_agy_checking": "Checking `agy` account connection...",
        "gui.status_agy_connected": "Antigravity CLI (`agy`) is connected and ready.",
        "gui.status_agy_not_connected": "Antigravity CLI (`agy`) is not connected yet (optional).",
        "gui.copilot_hint": "Feeds only the compact Layer 1 JSON health report into `agy` on demand for plain-English triage.",
        "gui.question_label": "Custom Question (optional)",
        "gui.question_placeholder": "Ask about a specific warning, log line, or package (e.g. 'Are these journal errors harmless?')",
        "gui.pacnew_attach": "Attach .pacnew diff:",
        "gui.none": "None",
        "gui.ask_janitor": "Build Janitor Report",
        "gui.asking_agy": "Building report...",
        "gui.open_konsole": "Open in agy (Konsole)",
        "gui.copy_json": "Copy Compact JSON",
        "gui.triage_placeholder": (
            "Click 'Build Janitor Report' after a scan to get plain-language triage, "
            "explanations, and reviewable Arch / gWorker remediation proposals.\n\n"
            "Zero AI tokens are used until you click Build Janitor Report."
        ),
        "gui.triage_running_meta": "Running headless `agy` triage...",
        "gui.triage_failed_meta": "Triage failed",
        "gui.triage_findings_heading": "Prioritized Findings",
        "gui.triage_recommendation": "Recommendation:",
        "gui.triage_fixes_heading": "Proposed Safe Fixes (click 'Review Fixes' to inspect & apply)",
        "gui.triage_snapper_tag": " (Snapper checkpoint)",
        "gui.triage_konsole_ready": "Konsole resume ready",
        "gui.tokens": "{count} tokens",
        # GUI Status Bar & Dialogs
        "gui.status_ready": "Ready",
        "gui.status_scanning": "Running read-only Layer 1 health checks...",
        "gui.status_scan_done": "Scan complete in {ms} ms ({ts})",
        "gui.status_scan_failed": "Scan failed: {err}",
        "gui.status_triage_start": "Contacting Antigravity CLI (`agy`) with compact JSON report...",
        "gui.status_triage_done": "Antigravity CLI triage complete.",
        "gui.status_triage_err": "agy triage error: {err}",
        "gui.status_copied_json": "Copied compact JSON health report to clipboard.",
        "gui.status_exec_launching": "Launching reviewed remediation plan...",
        "gui.status_exec_konsole": "Opened remediation session in Konsole. Click 'Scan Now' when done.",
        "gui.status_exec_done": "Remediation completed. Refreshing health scan...",
        "gui.status_exec_err": "Remediation exited with an error.",
        "gui.dlg_scan_err_title": "Scan Error",
        "gui.dlg_scan_err_body": "Health scan failed:\n{err}",
        "gui.dlg_agy_missing_title": "Antigravity CLI (`agy`) Not Found",
        "gui.dlg_exec_err_title": "Remediation Failed",
        "gui.dlg_watcher_title": "Watcher Timer",
        # Remediation Dialog
        "rem.title": "Review & Apply Selected Fixes — gWorker Janitor",
        "rem.intro": "Select the remediation actions you want to run. Every command is shown verbatim below before execution.",
        "rem.empty": "No pending remediation actions for this scan.",
        "rem.tag_agy": "agy proposal",
        "rem.tag_root": "root",
        "rem.tag_snapper": "Snapper checkpoint",
        "rem.tag_konsole": "Konsole",
        "rem.snapper_cb": "Create auto-rotated Snapper checkpoint (`snapper -c {cfg} create --cleanup-algorithm number -d \"pre-janitor: ...\"`)",
        "rem.konsole_cb": "Run interactively in Konsole (recommended so you can watch output & confirm prompts)",
        "rem.preview_label": "Exact Commands Preview:",
        "rem.preview_empty": "# Select one or more actions above to preview commands.",
        "rem.confirm_btn": "Confirm & Run Selected",
        # CLI
        "cli.overall": "Overall:",
        "cli.counts": "(OK: {green}, Warn: {yellow}, Crit: {red})",
        "cli.remediations_header": "Reviewable Remediation Proposals (read-only; nothing was executed):",
        "cli.scanning_layer1": "Running fast Layer 1 health scan (zero tokens)...",
        "cli.sending_to_agy": "Sending compact JSON report ({bytes} bytes) to `agy`{ver}...",
        "cli.triage_failed": "Triage failed: {err}",
        "cli.findings_header": "Prioritized Findings:",
        "cli.fixes_header": "Proposed Safe Fixes (review before running):",
        "cli.snapper_recommended": " [Snapper checkpoint recommended]",
        "cli.service_schedule": "Schedule",
        "cli.service_enabled": "Enabled",
        "cli.service_active": "Active",
        "cli.service_next": "Next run",
        "cli.service_unit_dir": "Unit dir",
        "cli.watcher_enabled": "Quiet background watcher enabled ({schedule}).",
        "cli.watcher_disabled": "Quiet background watcher disabled.",
        # KDE Notifications
        "notify.title_red": "gWorker Janitor: {red} Critical, {yellow} Warning",
        "notify.title_yellow_one": "gWorker Janitor: 1 Warning",
        "notify.title_yellow_many": "gWorker Janitor: {yellow} Warnings",
        "notify.more": "… and {count} more. Open gWorker Janitor to inspect.",
        # agy language directive
        "agy.lang_instruction": "Write all human-readable text fields (headline, overall_assessment, explanations, recommendations, fix titles and descriptions) in concise English. Keep shell commands exact.",
        "agy.konsole_intro": "Help me troubleshoot my gWorker Arch Linux workstation (read-only first; always explain commands and offer a Snapper checkpoint before changing the system).",
        "agy.konsole_opened": "Opened interactive `agy` session in Konsole.",
        "agy.login_banner": (
            "=== gWorker Janitor — Connect Antigravity CLI (agy) ===\n"
            "Follow the prompts below to sign in once.\n"
            "When finished, type /exit (or close this window) to return to gWorker Janitor."
        ),
    },
    "de": {
        # Severity badges
        "sev.green": "OK",
        "sev.yellow": "WARN",
        "sev.red": "KRIT",
        "sev.scanning": "SCANT...",
        "sev.error": "FEHLER",
        # Category titles
        "cat.arch": "Arch-Wartung",
        "cat.system": "System & Protokolle",
        "cat.storage": "Speicher, Btrfs & Snapper",
        "cat.gworker": "gWorker-Stack",
        "cat.hardware": "Hardware & Kühlung",
        # Check titles
        "chk.arch.updates": "Ausstehende Arch-Updates",
        "chk.arch.news": "Arch-Linux-News",
        "chk.arch.orphans": "Verwaiste Pakete",
        "chk.arch.pacnew": "Pacnew- / Pacsave-Dateien",
        "chk.arch.cache": "Pacman-Cache",
        "chk.arch.kernel": "Kernel-Abgleich",
        "chk.system.failed_units": "Fehlgeschlagene Systemd-Units",
        "chk.system.journal_errors": "Journal-Fehler seit Systemstart",
        "chk.storage.disks": "Dateisystem-Auslastung",
        "chk.storage.btrfs": "Btrfs-Belegung",
        "chk.storage.snapper": "Snapper-Snapshots",
        "chk.storage.journal": "Journald-Speicherbedarf",
        "chk.storage.docker": "Docker-Speicher",
        "chk.gworker.krdp_ufw": "KRDP & Firewall (UFW)",
        "chk.gworker.docker_portainer": "Docker & Portainer CE",
        "chk.gworker.xchange_share": "Xchange-LAN-Freigabe (SMB)",
        "chk.gworker.local_llm": "Lokales LLM (Ollama)",
        "chk.gworker.update_timer": "gWorker-Update-Timer",
        "chk.gworker.chrome": "Google Chrome",
        "chk.gworker.appima": "appima Portable Apps",
        "chk.hardware.sensors": "CPU- / GPU- / NVMe-Temperaturen",
        "chk.hardware.nvme": "NVMe- / SSD-Zustand",
        # GUI Top Banner & Controls
        "gui.subtitle_initial": "Schreibgeschützter Layer-1-Collector (null KI-Tokens)",
        "gui.subtitle_report": "{hostname} · {kernel} · OK {green} · Warn {yellow} · Krit {red} · {ms} ms",
        "gui.watcher_label": "Überwachung:",
        "gui.watcher_tooltip": "Leiser systemd-User-Timer (0 RAM im Leerlauf, 0 KI-Tokens; benachrichtigt nur bei Gelb/Rot)",
        "gui.watcher_off": "Aus",
        "gui.watcher_daily": "Täglich",
        "gui.watcher_weekly": "Wöchentlich",
        "gui.lang_label": "Sprache:",
        "gui.lang_auto": "Auto",
        "gui.offline": "Offline",
        "gui.offline_tooltip": "Netzwerkprüfungen überspringen (Arch News, Chrome-API, appima check)",
        "gui.scan_now": "Jetzt scannen",
        "gui.apps_btn": "Apps…",
        "gui.apps_tooltip": "Installierte Desktop-Apps prüfen (am wenigsten genutzt zuerst) und nicht benötigte entfernen",
        "gui.review_fixes": "Fixes prüfen ({count})",
        # Installed Apps Dialog
        "apps.title": "Installierte Apps — gWorker Janitor",
        "apps.intro": (
            "Deine installierten Desktop-Anwendungen, sortiert mit den am wenigsten genutzten Apps oben. "
            "Prüfe und entferne Apps, die du nicht mehr brauchst. Wichtige System- und Desktop-Pakete sind ausgeblendet."
        ),
        "apps.filter_placeholder": "Apps filtern…",
        "apps.loading": "Lade installierte Desktop-Apps…",
        "apps.empty": "Keine entfernbaren Desktop-Anwendungen gefunden.",
        "apps.no_matches": "Keine Apps entsprechen dem Filter.",
        "apps.uninstall_btn": "Entfernen",
        "apps.refresh_btn": "Aktualisieren",
        "apps.close_btn": "Schließen",
        "apps.status_count": "{count} Desktop-App(s) — am wenigsten genutzt oben",
        "apps.status_launched": "Deinstallation für {name} in Konsole gestartet. Danach ‚Aktualisieren‘ klicken.",
        "apps.status_rescan": "App-Änderungen erkannt — starte neuen System-Scan…",
        "gui.details_show": "Details",
        "gui.details_hide": "Ausblenden",
        "gui.click_for_details": "Klicken für Details",
        "gui.no_extra_details": "Keine weiteren Details für diese Prüfung.",
        "gui.manage_ignores": "Ignorierliste verwalten…",
        # Journal Ignore Dialog
        "ign.title": "Journal-Fehler Ignorierliste — gWorker Janitor",
        "ign.intro": (
            "Blende bekannte harmlose Boot-Journal-Meldungen aus, damit sie keine Gelb-/Rot-Warnungen auslösen. "
            "Ignorierte Zeilen werden weiterhin als Zahl angezeigt. Muster passen als Groß-/Kleinschreibung-unabhängige "
            "Teilzeichenkette (oder Regex mit Präfix `re:`)."
        ),
        "ign.active_heading": "Aktive Boot-Fehler (Eintrag anklicken, um Muster vorzufüllen):",
        "ign.active_empty": "Derzeit keine aktiven Boot-Journal-Fehler.",
        "ign.pattern_label": "Zu ignorierendes Muster:",
        "ign.pattern_placeholder": "z. B. Unsupported screen format RA24  oder  p5-droid-install-",
        "ign.add_btn": "Muster hinzufügen",
        "ign.saved_heading": "Gespeicherte Ignorier-Muster:",
        "ign.saved_empty": "Noch keine Ignorier-Muster eingerichtet.",
        "ign.remove_btn": "Auswahl entfernen",
        "ign.export_btn": "Aktive Fehler exportieren…",
        "ign.export_title": "Aktive Boot-Journal-Fehler exportieren",
        "ign.export_filter": "Textdateien (*.txt);;Alle Dateien (*)",
        "ign.export_ok_title": "Export abgeschlossen",
        "ign.export_ok_body": "{count} aktive Fehlergruppe(n) exportiert nach:\n{path}",
        "ign.export_err_title": "Export fehlgeschlagen",
        "ign.export_err_body": "Datei konnte nicht geschrieben werden:\n{err}",
        "ign.close_btn": "Speichern & Schließen",
        "ign.status_updated": "Journal-Ignorierliste aktualisiert ({count} Muster). Scanne neu...",
        # CLI ignore messages
        "cli.ignore_empty": "Keine Journal-Ignoriermuster eingerichtet.",
        "cli.ignore_added": "Journal-Ignoriermuster hinzugefügt: {pattern}",
        "cli.ignore_exists": "Muster ist bereits in der Ignorierliste: {pattern}",
        "cli.ignore_removed": "Journal-Ignoriermuster entfernt: {pattern}",
        "cli.ignore_not_found": "Muster nicht gefunden: {pattern}",
        # GUI Co-Pilot Panel
        "gui.copilot_title": "Janitor Co-Pilot (agy)",
        "gui.agy_ready": "agy bereit",
        "gui.agy_missing": "agy nicht installiert",
        "gui.agy_signin_needed": "agy: Anmeldung optional",
        "gui.agy_auth_title": "Antigravity CLI (agy) ist noch nicht verbunden",
        "gui.agy_auth_body": (
            "Alle lokalen Systemprüfungen funktionieren normal ohne Konto. "
            "Melde dich einmalig in Konsole an, wenn du KI-Janitor-Berichte erstellen möchtest."
        ),
        "gui.agy_connect_btn": "agy in Konsole verbinden",
        "gui.agy_recheck_btn": "Neu prüfen",
        "gui.agy_auth_dlg_title": "Antigravity CLI (agy) verbinden",
        "gui.agy_auth_dlg_body": (
            "Antigravity CLI (`agy`) ist installiert, aber noch nicht mit deinem Konto verbunden.\n\n"
            "Alle lokalen Gesundheitsprüfungen funktionieren ohne Anmeldung. Möchtest du `agy` jetzt "
            "in Konsole öffnen, um dein Konto zu verbinden und KI-Janitor-Berichte zu nutzen?"
        ),
        "gui.status_agy_login_opened": "`agy` zur Anmeldung in Konsole geöffnet. Status wird nach dem Schließen automatisch geprüft.",
        "gui.status_agy_checking": "Prüfe `agy`-Kontoverbindung...",
        "gui.status_agy_connected": "Antigravity CLI (`agy`) ist verbunden und bereit.",
        "gui.status_agy_not_connected": "Antigravity CLI (`agy`) ist noch nicht verbunden (optional).",
        "gui.copilot_hint": "Übergibt bei Bedarf nur den kompakten Layer-1-JSON-Bericht an `agy` für verständliche Analysen auf Deutsch.",
        "gui.question_label": "Eigene Frage (optional)",
        "gui.question_placeholder": "Frage zu einer Warnung, Log-Zeile oder einem Paket stellen (z. B. ‚Sind diese Journal-Fehler harmlos?‘)",
        "gui.pacnew_attach": ".pacnew-Diff anhängen:",
        "gui.none": "Keine",
        "gui.ask_janitor": "Janitor Bericht erstellen",
        "gui.asking_agy": "Erstelle Bericht...",
        "gui.open_konsole": "In agy öffnen (Konsole)",
        "gui.copy_json": "Kompaktes JSON kopieren",
        "gui.triage_placeholder": (
            "Klicke nach einem Scan auf ‚Janitor Bericht erstellen‘, um verständliche Einschätzungen, "
            "Erklärungen und prüfbare Arch-/gWorker-Lösungsvorschläge zu erhalten.\n\n"
            "Bis dahin werden keinerlei KI-Tokens verbraucht."
        ),
        "gui.triage_running_meta": "Führe Headless-`agy`-Analyse aus...",
        "gui.triage_failed_meta": "Analyse fehlgeschlagen",
        "gui.triage_findings_heading": "Priorisierte Befunde",
        "gui.triage_recommendation": "Empfehlung:",
        "gui.triage_fixes_heading": "Vorgeschlagene sichere Fixes (‚Fixes prüfen‘ zum Kontrollieren & Ausführen)",
        "gui.triage_snapper_tag": " (Snapper-Checkpoint)",
        "gui.triage_konsole_ready": "Fortsetzen in Konsole bereit",
        "gui.tokens": "{count} Tokens",
        # GUI Status Bar & Dialogs
        "gui.status_ready": "Bereit",
        "gui.status_scanning": "Führe schreibgeschützte Layer-1-Gesundheitsprüfungen aus...",
        "gui.status_scan_done": "Scan abgeschlossen in {ms} ms ({ts})",
        "gui.status_scan_failed": "Scan fehlgeschlagen: {err}",
        "gui.status_triage_start": "Sende kompakten JSON-Bericht an Antigravity CLI (`agy`)...",
        "gui.status_triage_done": "Antigravity-CLI-Analyse abgeschlossen.",
        "gui.status_triage_err": "agy-Analysefehler: {err}",
        "gui.status_copied_json": "Kompakter JSON-Gesundheitsbericht in Zwischenablage kopiert.",
        "gui.status_exec_launching": "Starte geprüften Reparaturplan...",
        "gui.status_exec_konsole": "Reparatursitzung in Konsole geöffnet. Danach ‚Jetzt scannen‘ klicken.",
        "gui.status_exec_done": "Reparatur abgeschlossen. Aktualisiere Scan...",
        "gui.status_exec_err": "Reparatur mit Fehler beendet.",
        "gui.dlg_scan_err_title": "Scan-Fehler",
        "gui.dlg_scan_err_body": "Gesundheitsscan fehlgeschlagen:\n{err}",
        "gui.dlg_agy_missing_title": "Antigravity CLI (`agy`) nicht gefunden",
        "gui.dlg_exec_err_title": "Reparatur fehlgeschlagen",
        "gui.dlg_watcher_title": "Hintergrund-Überwachung",
        # Remediation Dialog
        "rem.title": "Fixes prüfen & ausführen — gWorker Janitor",
        "rem.intro": "Wähle die gewünschten Maßnahmen aus. Alle Befehle werden vor der Ausführung exakt angezeigt.",
        "rem.empty": "Keine ausstehenden Maßnahmen für diesen Scan.",
        "rem.tag_agy": "agy-Vorschlag",
        "rem.tag_root": "Root",
        "rem.tag_snapper": "Snapper-Checkpoint",
        "rem.tag_konsole": "Konsole",
        "rem.snapper_cb": "Automatisch rotierenden Snapper-Checkpoint erstellen (`snapper -c {cfg} create --cleanup-algorithm number -d \"pre-janitor: ...\"`)",
        "rem.konsole_cb": "Interaktiv in Konsole ausführen (empfohlen, um Ausgaben & Rückfragen zu sehen)",
        "rem.preview_label": "Exakte Befehlsvorschau:",
        "rem.preview_empty": "# Wähle oben eine oder mehrere Maßnahmen aus, um die Befehle zu prüfen.",
        "rem.confirm_btn": "Bestätigen & Ausführen",
        # CLI
        "cli.overall": "Gesamtstatus:",
        "cli.counts": "(OK: {green}, Warn: {yellow}, Krit: {red})",
        "cli.remediations_header": "Prüfbare Lösungsvorschläge (schreibgeschützt; es wurde nichts ausgeführt):",
        "cli.scanning_layer1": "Starte schnellen Layer-1-Scan (null KI-Tokens)...",
        "cli.sending_to_agy": "Sende kompakten JSON-Bericht ({bytes} Bytes) an `agy`{ver}...",
        "cli.triage_failed": "Analyse fehlgeschlagen: {err}",
        "cli.findings_header": "Priorisierte Befunde:",
        "cli.fixes_header": "Vorgeschlagene sichere Fixes (vor Ausführung prüfen):",
        "cli.snapper_recommended": " [Snapper-Checkpoint empfohlen]",
        "cli.service_schedule": "Zeitplan",
        "cli.service_enabled": "Aktiviert",
        "cli.service_active": "Läuft",
        "cli.service_next": "Nächster Lauf",
        "cli.service_unit_dir": "Unit-Ordner",
        "cli.watcher_enabled": "Leise Hintergrund-Überwachung aktiviert ({schedule}).",
        "cli.watcher_disabled": "Leise Hintergrund-Überwachung deaktiviert.",
        # KDE Notifications
        "notify.title_red": "gWorker Janitor: {red} Kritisch, {yellow} Warnung(en)",
        "notify.title_yellow_one": "gWorker Janitor: 1 Warnung",
        "notify.title_yellow_many": "gWorker Janitor: {yellow} Warnungen",
        "notify.more": "… und {count} weitere. Öffne gWorker Janitor für Details.",
        # agy language directive
        "agy.lang_instruction": "Write all human-readable text fields (headline, overall_assessment, explanations, recommendations, fix titles and descriptions) in clear, natural German (Deutsch). Keep shell commands exact.",
        "agy.konsole_intro": "Hilf mir bei der Analyse meiner gWorker-Arch-Linux-Workstation (zuerst nur lesend; erkläre jeden Befehl und biete vor Systemänderungen immer einen Snapper-Checkpoint an).",
        "agy.konsole_opened": "Interaktive `agy`-Sitzung in Konsole geöffnet.",
        "agy.login_banner": (
            "=== gWorker Janitor — Antigravity CLI (agy) verbinden ===\n"
            "Folge den Schritten unten für die einmalige Anmeldung.\n"
            "Danach einfach /exit eingeben (oder Fenster schließen), um zu gWorker Janitor zurückzukehren."
        ),
    },
}


def tr(key: str, *, lang: str | None = None, **kwargs: Any) -> str:
    """Translate a catalog key in the active (or explicit) language with English fallback."""
    code = resolve_language(lang) if lang is not None else _ACTIVE_LANGUAGE
    table = _CATALOG.get(code, _CATALOG["en"])
    template = table.get(key) or _CATALOG["en"].get(key, key)
    if kwargs:
        try:
            return template.format(**kwargs)
        except KeyError:
            return template
    return template


def tr_category(category_id: str, fallback: str, *, lang: str | None = None) -> str:
    key = f"cat.{category_id}"
    translated = tr(key, lang=lang)
    return fallback if translated == key else translated


def tr_check(check_id: str, fallback: str, *, lang: str | None = None) -> str:
    if check_id == "gworker.krdp_ufw" and fallback == "Firewall (UFW)":
        return "Firewall (UFW)"
    if check_id == "gworker.docker_portainer" and fallback == "Docker":
        return "Docker"
    key = f"chk.{check_id}"
    translated = tr(key, lang=lang)
    return fallback if translated == key else translated


def tr_severity(severity_value: str, *, lang: str | None = None) -> str:
    return tr(f"sev.{severity_value}", lang=lang)


def tr_check_summary(check: Any, *, lang: str | None = None) -> str:
    """Return a localized summary line for a CheckResult (live-switchable from check.details)."""
    code = resolve_language(lang) if lang is not None else _ACTIVE_LANGUAGE
    if code != "de":
        return str(check.summary)

    cid = str(check.id)
    d = check.details if isinstance(check.details, dict) else {}

    if d.get("skipped") and d.get("reason") == "offline":
        return "Im Offline-Modus übersprungen"

    if cid == "arch.updates":
        cnt = d.get("count")
        if cnt == 0:
            return "Systempakete sind aktuell"
        if isinstance(cnt, int) and cnt > 0:
            suffix = " (inkl. Kernel)" if d.get("kernel_pending") else ""
            return f"{cnt} Paket-Update{'s' if cnt != 1 else ''} verfügbar{suffix}"

    if cid == "arch.news":
        interventions = d.get("interventions")
        if isinstance(interventions, list):
            if not interventions:
                return "Keine Hinweise zu manuellen Eingriffen in den letzten Tagen"
            first = str(interventions[0].get("title", ""))
            return f"{len(interventions)} Hinweis(e) zu manuellem Eingriff: {first}"

    if cid == "arch.orphans":
        cnt = d.get("count")
        if cnt == 0:
            return "Keine verwaisten Pakete"
        if isinstance(cnt, int) and cnt > 0:
            return f"{cnt} verwaiste{'s Paket' if cnt == 1 else ' Pakete'} gefunden"

    if cid == "arch.pacnew":
        pn = d.get("pacnew")
        ps = d.get("pacsave")
        if isinstance(pn, list) and isinstance(ps, list):
            if not pn and not ps:
                return "Keine .pacnew- oder .pacsave-Dateien unter /etc"
            parts = []
            if pn:
                parts.append(f"{len(pn)} .pacnew")
            if ps:
                parts.append(f"{len(ps)} .pacsave")
            return f"{', '.join(parts)}-Datei(en) zur Prüfung gefunden"

    if cid == "arch.cache" and "human" in d and "files" in d:
        base = f"{d['human']} in {d['files']} zwischengespeicherten Dateien"
        k2_b = int(d.get("reclaimable_keep2_bytes") or 0)
        k1_b = int(d.get("reclaimable_keep1_bytes") or 0)
        if k2_b > 0:
            return f"{base} ({d.get('reclaimable_keep2_human')} bei Keep-2 freigebbar)"
        if k1_b > 0 and str(getattr(check, "severity", "")) != "Severity.GREEN":
            return f"{base} (Keep-2 sauber; {d.get('reclaimable_keep1_human')} bei Keep-1 freigebbar)"
        return base

    if cid == "arch.kernel" and "running" in d:
        if d.get("reboot_required"):
            return f"Neustart erforderlich: aktiv {d['running']}, installiert {d.get('installed_package', '')} {d.get('installed_version', '')}".strip()
        pkg = d.get("installed_package") or "Kernel"
        return f"Aktiv: {d['running']} (entspricht installiertem {pkg})"

    if cid == "system.failed_units":
        sf = d.get("system_failed")
        uf = d.get("user_failed")
        if isinstance(sf, list) and isinstance(uf, list):
            total = len(sf) + len(uf)
            if total == 0:
                return "Keine fehlgeschlagenen System- oder Benutzer-Units"
            names = [u.get("unit", "") for u in sf] + [f"user:{u.get('unit', '')}" for u in uf]
            return f"{total} fehlgeschlagene Unit{'s' if total != 1 else ''}: {', '.join(names[:4])}"

    if cid == "system.journal_errors" and "total_lines" in d:
        total = int(d["total_lines"])
        uniq = int(d.get("unique_count", 0))
        ignored = int(d.get("ignored_lines") or 0)
        if total == 0:
            if ignored > 0:
                return f"Keine aktiven Fehler im Journal seit Systemstart ({ignored} ignoriert)"
            return "Keine Fehler-Einträge im Journal seit Systemstart"
        base = f"{total} Fehlerzeile{'n' if total != 1 else ''} ({uniq} eindeutig) seit Systemstart"
        if ignored > 0:
            return f"{base} ({ignored} ignoriert)"
        return base

    if cid == "storage.btrfs" and "allocated_percent" in d:
        return (
            f"{d.get('device_allocated_human', '?')} / {d.get('device_size_human', '?')} "
            f"belegt ({d['allocated_percent']}%), {d.get('device_unallocated_human', '?')} frei"
        )

    if cid == "storage.snapper" and "count" in d:
        cnt = int(d["count"])
        cfg_name = d.get("config", "root")
        unmanaged = int(d.get("unmanaged_pre_janitor_count") or 0)
        base = f"{cnt} Snapshot{'s' if cnt != 1 else ''} in ‚{cfg_name}‘"
        if unmanaged > 0:
            return f"{base} ({unmanaged} unverwaltete pre-janitor)"
        return base

    if cid == "storage.journal" and "human" in d:
        return f"Journale belegen {d['human']}"

    if cid == "storage.docker" and "total_human" in d:
        return f"{d['total_human']} belegt, {d.get('reclaimable_human', '0 B')} freigebbar"

    if cid == "gworker.krdp_ufw" and "ufw_active" in d:
        ufw_st = "aktiv" if d["ufw_active"] == "active" else d["ufw_active"]
        krdp_st = "aktiv" if d.get("krdp_active") == "active" else d.get("krdp_active", "?")
        if d.get("krdp_skipped"):
            if d["ufw_active"] != "active":
                return f"Firewall ufw.service ist {ufw_st}"
            return f"ufw {ufw_st}"
        if d.get("ufw_skipped"):
            return f"KRDP {krdp_st}"
        if d["ufw_active"] != "active":
            return f"Firewall ufw.service ist {ufw_st} (KRDP: {krdp_st})"
        return f"ufw {ufw_st}, KRDP {krdp_st}"

    if cid == "gworker.docker_portainer" and d.get("docker_service") == "active":
        if d.get("portainer_skipped"):
            return "Docker aktiv (Portainer deaktiviert)"
        portainer = d.get("portainer")
        if isinstance(portainer, dict):
            st = portainer.get("state", "")
            if str(st).lower() == "running":
                return f"Docker aktiv; Portainer läuft ({portainer.get('status', '')})"
            return f"Docker aktiv; Portainer-Status: {st}"

    if cid in ("gworker.xchange_share", "gworker.local_llm") and "unit" in d:
        unit = d["unit"]
        st = d.get("active", "?")
        if st == "active":
            return f"{unit} aktiv"
        return f"{unit} ist {st}"

    if cid == "gworker.update_timer" and d.get("timer_active") == "active":
        if d.get("last_result") in ("", "success"):
            return "gworker-update.timer aktiv (aktiviert)"

    if cid == "gworker.chrome" and d.get("installed"):
        if d.get("skipped"):
            return f"Installiert {d['installed']} (Online-Prüfung im Offline-Modus übersprungen)"
        if d.get("outdated") and d.get("latest"):
            return f"Update verfügbar: {d['installed']} -> {d['latest']}"
        if d.get("outdated") is False:
            return f"Aktuell ({d['installed']})"

    if cid == "gworker.appima" and "managed_count" in d:
        cnt = int(d["managed_count"])
        if d.get("skipped"):
            return f"{cnt} verwaltete App{'s' if cnt != 1 else ''} (Update-Prüfung offline übersprungen)"
        updates = d.get("updates")
        if isinstance(updates, list):
            if updates:
                return f"{len(updates)} Update{'s' if len(updates) != 1 else ''} verfügbar ({cnt} verwaltet)"
            return f"{cnt} verwaltete App{'s' if cnt != 1 else ''}, alle aktuell"

    return str(check.summary)
