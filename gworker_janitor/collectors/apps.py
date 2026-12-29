"""Unified installed graphical app discovery sorted silently by KDE Plasma usage.

Design goals:
  - Discovers user-facing GUI apps from top-level explicit `pacman` packages (`pacman -Qqet`)
    and `appima` managed apps (`appima list`).
  - Completely excludes terminal apps (`Terminal=true`), hidden desktop entries, dependencies,
    and hard-protected core desktop/OS/gWorker packages.
  - Reads KDE Plasma's `kactivitymanagerd` SQLite database read-only to sort least-used apps
    to the top without exposing raw usage numbers in the UI.
"""

from __future__ import annotations

import configparser
import os
import shlex
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from gworker_janitor.collectors.gworker import find_appima_binary
from gworker_janitor.core.command import CommandRunner, run_readonly
from gworker_janitor.core.i18n import get_language
from gworker_janitor.core.models import RemediationAction

KDE_ACTIVITY_DB_PATH = Path.home() / ".local" / "share" / "kactivitymanagerd" / "resources" / "database"
APPIMA_DB_PATH = Path.home() / ".local" / "share" / "appima" / "appima.db"

# Hard-protected core OS, KDE Plasma desktop, and gWorker packages (never listed for removal)
PROTECTED_PACMAN_EXACT: frozenset[str] = frozenset(
    {
        "base",
        "base-devel",
        "btrfs-progs",
        "discover",
        "dolphin",
        "dracut",
        "filesystem",
        "glibc",
        "grub",
        "grub-btrfs",
        "kinfocenter",
        "konsole",
        "kscreen",
        "kwalletmanager",
        "mkinitcpio",
        "networkmanager",
        "pacman",
        "pipewire",
        "polkit-kde-agent",
        "sddm",
        "snapper",
        "sudo",
        "systemd",
        "systemsettings",
        "ufw",
        "wireplumber",
        "xorg-server",
    }
)

PROTECTED_PACMAN_PREFIXES: tuple[str, ...] = (
    "plasma-",
    "kwin",
    "sddm-",
    "linux",
    "grub-",
    "snapper-",
    "systemd-",
    "xdg-desktop-portal",
    "gworker-",
)

PROTECTED_APPIMA_IDS: frozenset[str] = frozenset(
    {
        "appima",
        "gworker-janitor",
    }
)


@dataclass(slots=True)
class InstalledApp:
    """One removable graphical desktop application."""

    id: str
    name: str
    comment: str
    icon: str
    source: str  # "pacman" | "appima" (internal — used to pick the uninstall command)
    desktop_id: str
    usage_score: float
    last_used: int
    uninstall_action: RemediationAction


def is_protected_pacman_package(pkg: str) -> bool:
    low = pkg.strip().lower()
    if not low:
        return True
    if low in PROTECTED_PACMAN_EXACT:
        return True
    return any(low.startswith(prefix) for prefix in PROTECTED_PACMAN_PREFIXES)


def is_protected_appima_id(app_id: str) -> bool:
    return app_id.strip().lower() in PROTECTED_APPIMA_IDS


def read_kde_usage_scores(
    db_path: str | Path | None = None,
) -> dict[str, tuple[float, int]]:
    """Read KDE kactivitymanagerd ResourceScoreCache read-only -> {desktop_id: (score, last_used)}."""
    path = Path(db_path) if db_path is not None else KDE_ACTIVITY_DB_PATH
    if not path.is_file():
        return {}

    scores: dict[str, tuple[float, int]] = {}
    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1.0)
        rows = con.execute(
            "SELECT targettedResource, MAX(cachedScore), MAX(lastUpdate) "
            "FROM ResourceScoreCache "
            "WHERE targettedResource LIKE 'applications:%' "
            "GROUP BY targettedResource"
        ).fetchall()
        for resource, score, last_upd in rows:
            if not isinstance(resource, str) or ":" not in resource:
                continue
            desktop_id = resource.split("applications:", 1)[1].strip()
            if desktop_id:
                scores[desktop_id] = (float(score or 0.0), int(last_upd or 0))
    except (sqlite3.Error, OSError, ValueError):
        return {}
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass
    return scores


def parse_desktop_entry(
    path: str | Path,
    *,
    lang: str | None = None,
) -> dict[str, str] | None:
    """Parse a `.desktop` file and return metadata if it is a visible non-terminal GUI app."""
    p = Path(path)
    if not p.is_file():
        return None

    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read(p, encoding="utf-8")
    except (OSError, configparser.Error):
        return None

    if "Desktop Entry" not in cp:
        return None
    sec = cp["Desktop Entry"]

    if sec.get("Type", "").strip() != "Application":
        return None
    if sec.get("NoDisplay", "").strip().lower() == "true":
        return None
    if sec.get("Hidden", "").strip().lower() == "true":
        return None
    # Exclude terminal / CLI apps (no reliable KDE launch data, mostly system utilities)
    if sec.get("Terminal", "").strip().lower() == "true":
        return None

    active_lang = (lang or get_language()).strip().lower()
    name = (
        sec.get(f"Name[{active_lang}]", "").strip()
        or sec.get("Name", "").strip()
        or p.stem
    )
    comment = (
        sec.get(f"Comment[{active_lang}]", "").strip()
        or sec.get("Comment", "").strip()
        or sec.get(f"GenericName[{active_lang}]", "").strip()
        or sec.get("GenericName", "").strip()
    )
    icon = sec.get("Icon", "").strip()

    return {
        "desktop_id": p.name,
        "name": name,
        "comment": comment,
        "icon": icon,
    }


def _collect_pacman_gui_apps(
    runner: CommandRunner,
    scores: dict[str, tuple[float, int]],
    *,
    lang: str | None = None,
) -> list[InstalledApp]:
    res_pkgs = runner(["pacman", "-Qqet"], timeout=8.0)
    if not res_pkgs.ok:
        return []

    candidates = [
        line.strip()
        for line in res_pkgs.stdout.splitlines()
        if line.strip() and not is_protected_pacman_package(line.strip())
    ]
    if not candidates:
        return []

    # Single batched `pacman -Ql` call maps all top-level explicit packages to their .desktop files
    res_files = runner(["pacman", "-Ql", *candidates], timeout=12.0)
    if not res_files.ok:
        return []

    pkg_desktops: dict[str, list[str]] = {}
    for raw in res_files.stdout.splitlines():
        if " /usr/share/applications/" not in raw or not raw.endswith(".desktop"):
            continue
        pkg_name, file_path = raw.split(" ", 1)
        pkg_name = pkg_name.strip()
        file_path = file_path.strip()
        if pkg_name and file_path:
            pkg_desktops.setdefault(pkg_name, []).append(file_path)

    apps: list[InstalledApp] = []
    for pkg, desktop_paths in sorted(pkg_desktops.items()):
        parsed_entries: list[tuple[dict[str, str], float, int]] = []
        for dpath in desktop_paths:
            meta = parse_desktop_entry(dpath, lang=lang)
            if not meta:
                continue
            sc, lu = scores.get(meta["desktop_id"], (0.0, 0))
            parsed_entries.append((meta, sc, lu))

        if not parsed_entries:
            continue

        # If a package provides multiple .desktop files, pick its most-launched primary entry
        best_meta, best_score, best_last = max(
            parsed_entries,
            key=lambda item: (item[1], item[2], -len(item[0]["desktop_id"])),
        )
        safe_pkg = shlex.quote(pkg)
        action = RemediationAction(
            id=f"uninstall-pacman-{pkg}",
            title=f"Uninstall {best_meta['name']}",
            description=f"Removes `{pkg}` and unneeded dependencies (`pacman -Rns {pkg}`).",
            commands=[f"pacman -Rns {safe_pkg}"],
            requires_root=True,
            requires_snapper_checkpoint=True,
            interactive_only=True,
            category="apps",
        )
        apps.append(
            InstalledApp(
                id=pkg,
                name=best_meta["name"],
                comment=best_meta["comment"],
                icon=best_meta["icon"],
                source="pacman",
                desktop_id=best_meta["desktop_id"],
                usage_score=best_score,
                last_used=best_last,
                uninstall_action=action,
            )
        )
    return apps


def _parse_appima_list_ids(stdout: str) -> list[tuple[str, str]]:
    """Parse `appima list` lines into [(app_id, fallback_display_name)]."""
    entries: list[tuple[str, str]] = []
    for raw in stdout.splitlines():
        line = raw.strip()
        if not line or line.lower().startswith("no apps"):
            continue
        parts = line.split()
        if not parts:
            continue
        app_id = parts[0].strip()
        if not app_id or is_protected_appima_id(app_id):
            continue
        # Extract friendly name between app_id and version token (if present)
        rest = line[len(app_id) :].strip()
        name_parts: list[str] = []
        for tok in rest.split():
            if tok.startswith(("v", "[")) and any(ch.isdigit() for ch in tok):
                break
            if tok.startswith("["):
                break
            name_parts.append(tok)
        fallback_name = " ".join(name_parts).strip() or app_id
        entries.append((app_id, fallback_name))
    return entries


def _read_appima_db_entries(
    db_path: str | Path | None = None,
) -> list[tuple[str, str, str, str]] | None:
    """Read appima's local SQLite registry read-only -> [(id, name, desktop_file, icon_path)].

    Returns None when the database does not exist or cannot be queried, signalling callers
    to fall back to invoking `appima list`.
    """
    path = Path(db_path) if db_path is not None else APPIMA_DB_PATH
    if not path.is_file():
        return None

    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1.0)
        rows = con.execute(
            "SELECT id, name, desktop_file, icon_path FROM apps ORDER BY id"
        ).fetchall()
        entries: list[tuple[str, str, str, str]] = []
        for row in rows:
            app_id = str(row[0] or "").strip()
            if not app_id or is_protected_appima_id(app_id):
                continue
            name = str(row[1] or "").strip() or app_id
            desktop_file = str(row[2] or "").strip()
            icon_path = str(row[3] or "").strip()
            entries.append((app_id, name, desktop_file, icon_path))
        return entries
    except (sqlite3.Error, OSError, ValueError):
        return None
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass


def _collect_appima_gui_apps(
    runner: CommandRunner,
    scores: dict[str, tuple[float, int]],
    *,
    appima_bin: str | None = None,
    appima_db_path: str | Path | None = None,
    user_apps_dir: Path | None = None,
    lang: str | None = None,
) -> list[InstalledApp]:
    binary = appima_bin if appima_bin is not None else find_appima_binary()
    if not binary:
        return []

    desktop_dir = user_apps_dir or (Path.home() / ".local" / "share" / "applications")
    db_entries = _read_appima_db_entries(appima_db_path)

    raw_entries: list[tuple[str, str, Path, str]] = []
    if db_entries is not None:
        for app_id, fallback_name, desktop_file_str, icon_path in db_entries:
            dpath = Path(desktop_file_str) if desktop_file_str else (desktop_dir / f"appima-{app_id}.desktop")
            raw_entries.append((app_id, fallback_name, dpath, icon_path))
    else:
        list_res = runner([binary, "list"], timeout=8.0)
        if not list_res.ok:
            return []
        for app_id, fallback_name in _parse_appima_list_ids(list_res.stdout):
            raw_entries.append((app_id, fallback_name, desktop_dir / f"appima-{app_id}.desktop", ""))

    apps: list[InstalledApp] = []
    for app_id, fallback_name, desktop_file, db_icon in raw_entries:
        meta = parse_desktop_entry(desktop_file, lang=lang)
        if desktop_file.is_file() and meta is None:
            # Explicitly hidden or Terminal=true desktop entry -> skip
            continue

        desktop_id = meta["desktop_id"] if meta else desktop_file.name
        name = meta["name"] if meta else fallback_name
        comment = meta["comment"] if meta else ""
        icon = (meta["icon"] if meta else "") or db_icon
        sc, lu = scores.get(desktop_id, (0.0, 0))

        action = RemediationAction(
            id=f"uninstall-appima-{app_id}",
            title=f"Uninstall {name}",
            description=f"Uninstalls `{name}` via appima and removes its desktop entry.",
            commands=[f"{shlex.quote(binary)} uninstall {shlex.quote(app_id)}"],
            requires_root=False,
            requires_snapper_checkpoint=False,
            interactive_only=True,
            category="apps",
        )
        apps.append(
            InstalledApp(
                id=app_id,
                name=name,
                comment=comment,
                icon=icon,
                source="appima",
                desktop_id=desktop_id,
                usage_score=sc,
                last_used=lu,
                uninstall_action=action,
            )
        )
    return apps


def collect_installed_apps(
    *,
    runner: CommandRunner = run_readonly,
    db_path: str | Path | None = None,
    appima_bin: str | None = None,
    appima_db_path: str | Path | None = None,
    user_apps_dir: Path | None = None,
    lang: str | None = None,
) -> list[InstalledApp]:
    """Return unified removable GUI apps sorted silently by least-used first."""
    scores = read_kde_usage_scores(db_path=db_path)
    pacman_apps = _collect_pacman_gui_apps(runner, scores, lang=lang)
    appima_apps = _collect_appima_gui_apps(
        runner,
        scores,
        appima_bin=appima_bin,
        appima_db_path=appima_db_path,
        user_apps_dir=user_apps_dir,
        lang=lang,
    )

    combined = pacman_apps + appima_apps
    # Sort silently: least used / never launched on top, most used at the bottom
    combined.sort(key=lambda a: (a.usage_score, a.last_used, a.name.lower()))
    return combined
