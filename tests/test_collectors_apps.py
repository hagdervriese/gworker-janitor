"""Mocked unit tests for installed graphical app discovery & silent KDE usage sorting."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from gworker_janitor.collectors.apps import (
    collect_installed_apps,
    is_protected_appima_id,
    is_protected_pacman_package,
    parse_desktop_entry,
    read_kde_usage_scores,
)
from gworker_janitor.core.command import CommandResult


def _make_desktop(
    path: Path,
    *,
    name: str,
    name_de: str = "",
    comment: str = "",
    terminal: bool = False,
    no_display: bool = False,
    icon: str = "",
) -> None:
    lines = ["[Desktop Entry]", "Type=Application", f"Name={name}"]
    if name_de:
        lines.append(f"Name[de]={name_de}")
    if comment:
        lines.append(f"Comment={comment}")
    if terminal:
        lines.append("Terminal=true")
    if no_display:
        lines.append("NoDisplay=true")
    if icon:
        lines.append(f"Icon={icon}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _make_activity_db(path: Path, entries: list[tuple[str, float, int]]) -> None:
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE ResourceScoreCache ("
        "targettedResource TEXT, cachedScore REAL, lastUpdate INTEGER)"
    )
    con.executemany("INSERT INTO ResourceScoreCache VALUES (?, ?, ?)", entries)
    con.commit()
    con.close()


class TestInstalledAppsCollector(unittest.TestCase):
    def test_protected_core_guardrails(self) -> None:
        for core in ("plasma-desktop", "kwin", "dolphin", "konsole", "systemsettings", "linux-lts", "snapper"):
            self.assertTrue(is_protected_pacman_package(core), core)
        self.assertFalse(is_protected_pacman_package("vlc"))
        self.assertFalse(is_protected_pacman_package("aisleriot"))

        self.assertTrue(is_protected_appima_id("appima"))
        self.assertTrue(is_protected_appima_id("gworker-janitor"))
        self.assertFalse(is_protected_appima_id("lm-studio"))

    def test_parse_desktop_entry_filters_terminal_and_hidden_and_localizes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            term = base / "htop.desktop"
            hidden = base / "helper.desktop"
            gui = base / "vlc.desktop"

            _make_desktop(term, name="htop", terminal=True)
            _make_desktop(hidden, name="Helper", no_display=True)
            _make_desktop(gui, name="VLC", name_de="VLC Medienwiedergabe", comment="Play media")

            self.assertIsNone(parse_desktop_entry(term))
            self.assertIsNone(parse_desktop_entry(hidden))

            en = parse_desktop_entry(gui, lang="en")
            de = parse_desktop_entry(gui, lang="de")
            assert en is not None and de is not None
            self.assertEqual(en["name"], "VLC")
            self.assertEqual(de["name"], "VLC Medienwiedergabe")

    def test_read_kde_usage_scores_and_missing_db(self) -> None:
        self.assertEqual(read_kde_usage_scores("/nonexistent/db"), {})

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "database"
            _make_activity_db(
                db,
                [
                    ("applications:google-chrome.desktop", 20.5, 1700000200),
                    ("applications:google-chrome.desktop", 5.0, 1700000100),
                    ("applications:appima-lm-studio.desktop", 2.0, 1700000150),
                    ("/home/hag/notes.txt", 99.0, 1700000300),
                ],
            )
            scores = read_kde_usage_scores(db)
            self.assertEqual(set(scores.keys()), {"google-chrome.desktop", "appima-lm-studio.desktop"})
            self.assertAlmostEqual(scores["google-chrome.desktop"][0], 20.5)

    def test_collect_installed_apps_unified_sorted_least_used_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_apps = root / "usr" / "share" / "applications"
            usr_apps = root / "local_apps"
            sys_apps.mkdir(parents=True)
            usr_apps.mkdir(parents=True)

            # Create desktop files (including one terminal app and one protected plasma app)
            _make_desktop(sys_apps / "sol.desktop", name="AisleRiot Solitaire", comment="Card games")
            _make_desktop(sys_apps / "google-chrome.desktop", name="Google Chrome", comment="Web browser")
            _make_desktop(sys_apps / "htop.desktop", name="htop", terminal=True)
            _make_desktop(sys_apps / "org.kde.plasma.emojier.desktop", name="Emoji Selector")
            _make_desktop(usr_apps / "appima-lm-studio.desktop", name="LM Studio", comment="Local LLMs")
            _make_desktop(usr_apps / "appima-gworker-janitor.desktop", name="gWorker Janitor")

            db = root / "database"
            _make_activity_db(
                db,
                [
                    ("applications:google-chrome.desktop", 25.0, 1700000500),
                    ("applications:appima-lm-studio.desktop", 3.0, 1700000200),
                ],
            )

            # Note: collect_installed_apps looks for `/usr/share/applications/` prefix in pacman -Ql,
            # so test pacman path mapping directly via our own temp files by monkeypatching?
            # Actually let's test using real temp paths by mapping a fake /usr/share/applications?
            # No — better: test pacman with a symlinked/real path check isn't needed if we allow
            # desktop_dir override OR test `_collect_appima_gui_apps` + real `pacman -Ql` parsing cleanly!
            def mock_runner(args, *, timeout=8.0, env_extra=None):
                cmd = tuple(args)
                if cmd == ("pacman", "-Qqet"):
                    return CommandResult(
                        list(args),
                        0,
                        "aisleriot\ngoogle-chrome\nhtop\nplasma-desktop\ndolphin\n",
                        "",
                    )
                if cmd[0] == "pacman" and cmd[1] == "-Ql":
                    # Only non-protected packages should even be queried!
                    self.assertNotIn("plasma-desktop", cmd)
                    self.assertNotIn("dolphin", cmd)
                    out = "\n".join(
                        [
                            f"aisleriot /usr/share/applications/sol.desktop",
                            f"google-chrome /usr/share/applications/google-chrome.desktop",
                            f"htop /usr/share/applications/htop.desktop",
                        ]
                    )
                    return CommandResult(list(args), 0, out + "\n", "")
                if cmd == ("/fake/appima", "list"):
                    return CommandResult(
                        list(args),
                        0,
                        "appima appima v0.2.5 [github]\n"
                        "gworker-janitor gWorker Janitor v0.5.0 [github]\n"
                        "lm-studio LM Studio v0.4.30 [local]\n",
                        "",
                    )
                return CommandResult(list(args), 1, "", f"unexpected: {args}")

            # Patch parse_desktop_entry path lookup for /usr/share/applications -> temp dir
            from unittest.mock import patch

            orig_parse = parse_desktop_entry

            def redirected_parse(path, *, lang=None):
                s = str(path)
                if s.startswith("/usr/share/applications/"):
                    return orig_parse(sys_apps / Path(s).name, lang=lang)
                return orig_parse(path, lang=lang)

            with patch("gworker_janitor.collectors.apps.parse_desktop_entry", side_effect=redirected_parse):
                apps = collect_installed_apps(
                    runner=mock_runner,
                    db_path=db,
                    appima_bin="/fake/appima",
                    appima_db_path=root / "no-appima.db",
                    user_apps_dir=usr_apps,
                    lang="en",
                )

            # Order must be least-used first: AisleRiot (0.0), LM Studio (3.0), Google Chrome (25.0)
            # Excluded: plasma-desktop, dolphin, htop (Terminal=true), appima, gworker-janitor
            self.assertEqual([a.name for a in apps], ["AisleRiot Solitaire", "LM Studio", "Google Chrome"])
            self.assertEqual(apps[0].uninstall_action.commands, ["pacman -Rns aisleriot"])
            self.assertTrue(apps[0].uninstall_action.requires_snapper_checkpoint)
            self.assertEqual(apps[1].uninstall_action.commands, ["/fake/appima uninstall lm-studio"])
            self.assertFalse(apps[1].uninstall_action.requires_snapper_checkpoint)

    def test_collect_appima_apps_reads_sqlite_db_directly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            usr_apps = root / "local_apps"
            usr_apps.mkdir()
            desk = usr_apps / "appima-lm-studio.desktop"
            _make_desktop(desk, name="LM Studio", comment="Local LLMs")

            appima_db = root / "appima.db"
            con = sqlite3.connect(appima_db)
            con.execute("CREATE TABLE apps (id TEXT, name TEXT, desktop_file TEXT, icon_path TEXT)")
            con.executemany(
                "INSERT INTO apps VALUES (?, ?, ?, ?)",
                [
                    ("appima", "appima", "", ""),
                    ("gworker-janitor", "gWorker Janitor", "", ""),
                    ("lm-studio", "LM Studio", str(desk), "/icons/lm.png"),
                ],
            )
            con.commit()
            con.close()

            def mock_runner(args, *, timeout=8.0, env_extra=None):
                if tuple(args) == ("pacman", "-Qqet"):
                    return CommandResult(list(args), 0, "", "")
                self.fail(f"Should not invoke CLI when appima.db is readable: {args}")

            apps = collect_installed_apps(
                runner=mock_runner,
                db_path=root / "no-kde.db",
                appima_bin="/home/hag/Apps/appima.AppImage",
                appima_db_path=appima_db,
                user_apps_dir=usr_apps,
                lang="en",
            )
            self.assertEqual(len(apps), 1)
            self.assertEqual(apps[0].id, "lm-studio")
            self.assertEqual(apps[0].name, "LM Studio")
            self.assertEqual(apps[0].icon, "/icons/lm.png")
            self.assertEqual(
                apps[0].uninstall_action.commands,
                ["/home/hag/Apps/appima.AppImage uninstall lm-studio"],
            )


if __name__ == "__main__":
    unittest.main()
