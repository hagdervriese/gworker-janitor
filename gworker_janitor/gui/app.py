"""Qt 6 application entrypoint for gworker-janitor."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from gworker_janitor import __app_name__, __app_title__, __version__
from gworker_janitor.core.config import load_config
from gworker_janitor.core.i18n import set_language
from gworker_janitor.gui.main_window import MainWindow
from gworker_janitor.gui.theme import build_minimal_stylesheet, is_dark_palette
from gworker_janitor.gui.workers import wait_for_detached_workers


def _find_icon() -> QIcon:
    candidates = [
        Path(__file__).resolve().parent.parent.parent / "packaging" / "appimage" / "gworker-janitor.svg",
        Path(__file__).resolve().parent / "gworker-janitor.svg",
    ]
    for path in candidates:
        if path.is_file():
            return QIcon(str(path))
    return QIcon.fromTheme("utilities-system-monitor")


def main() -> int:
    set_language(load_config().language)
    app = QApplication(sys.argv)
    app.setApplicationName(__app_name__)
    app.setApplicationDisplayName(__app_title__)
    app.setApplicationVersion(__version__)
    app.setDesktopFileName(__app_name__)
    app.setWindowIcon(_find_icon())

    app.setStyleSheet(build_minimal_stylesheet(is_dark_palette(app.palette())))

    app.aboutToQuit.connect(wait_for_detached_workers)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
