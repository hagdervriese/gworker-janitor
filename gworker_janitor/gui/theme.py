"""KDE Breeze Light/Dark palette-aware styling helpers for PySide6."""

from __future__ import annotations

from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

from gworker_janitor.core.models import Severity


def is_dark_palette(palette: QPalette | None = None) -> bool:
    pal = palette or QApplication.palette()
    return pal.color(QPalette.ColorRole.Window).lightness() < 128


def severity_colors(severity: Severity, dark: bool) -> tuple[str, str]:
    """Return (background_hex, foreground_hex) with high contrast for Breeze Light & Dark."""
    if dark:
        return {
            Severity.GREEN: ("#1b3a29", "#7ee2a8"),
            Severity.YELLOW: ("#3f3212", "#f6d365"),
            Severity.RED: ("#451c1f", "#ff8b94"),
        }[severity]
    return {
        Severity.GREEN: ("#e3f6eb", "#146c3a"),
        Severity.YELLOW: ("#fef5db", "#8a5a00"),
        Severity.RED: ("#fde8ea", "#a61c28"),
    }[severity]


def severity_dot_color(severity: Severity, dark: bool) -> str:
    if dark:
        return {
            Severity.GREEN: "#4cd98c",
            Severity.YELLOW: "#f3c64f",
            Severity.RED: "#ff6b77",
        }[severity]
    return {
        Severity.GREEN: "#1e9e54",
        Severity.YELLOW: "#c98300",
        Severity.RED: "#d12c38",
    }[severity]


def build_minimal_stylesheet(dark: bool) -> str:
    """Minimal QSS that preserves native Breeze Light/Dark widgets and adds clean card framing."""
    border = "rgba(255, 255, 255, 0.10)" if dark else "rgba(0, 0, 0, 0.10)"
    subtle_bg = "rgba(255, 255, 255, 0.03)" if dark else "rgba(0, 0, 0, 0.02)"
    hover_bg = "rgba(255, 255, 255, 0.07)" if dark else "rgba(0, 0, 0, 0.05)"
    active_border = "rgba(23, 147, 209, 0.55)" if dark else "rgba(23, 147, 209, 0.45)"
    question_bg = "rgba(23, 147, 209, 0.12)" if dark else "rgba(23, 147, 209, 0.07)"
    question_border = "rgba(23, 147, 209, 0.48)" if dark else "rgba(23, 147, 209, 0.38)"
    question_focus = "#29a8e8" if dark else "#1793d1"
    auth_bg = "rgba(243, 198, 79, 0.14)" if dark else "rgba(201, 131, 0, 0.09)"
    auth_border = "rgba(243, 198, 79, 0.45)" if dark else "rgba(201, 131, 0, 0.35)"
    return f"""
    QFrame#HealthCard, QFrame#CopilotPanel {{
        background-color: palette(base);
        border: 1px solid {border};
        border-radius: 10px;
    }}
    QFrame#TopBanner {{
        background-color: palette(base);
        border: 1px solid {border};
        border-radius: 10px;
    }}
    QFrame#AuthNoticeBox {{
        background-color: {auth_bg};
        border: 1px solid {auth_border};
        border-radius: 8px;
    }}
    QFrame#QuestionBox {{
        background-color: {question_bg};
        border: 1px solid {question_border};
        border-radius: 8px;
    }}
    QLabel#QuestionLabel {{
        font-size: 12px;
        font-weight: 600;
    }}
    QLineEdit#QuestionInput {{
        background-color: palette(base);
        border: 1.5px solid {question_border};
        border-radius: 6px;
        padding: 8px 10px;
        font-size: 13px;
    }}
    QLineEdit#QuestionInput:focus {{
        border: 2px solid {question_focus};
    }}
    QFrame#CheckRow {{
        background-color: {subtle_bg};
        border: 1px solid transparent;
        border-radius: 6px;
    }}
    QFrame#CheckRow:hover {{
        background-color: {hover_bg};
    }}
    QFrame#CheckRow[expanded="true"] {{
        background-color: {hover_bg};
        border: 1px solid {active_border};
    }}
    QLabel#CardTitle {{
        font-size: 14px;
        font-weight: 600;
    }}
    QLabel#SectionTitle {{
        font-size: 15px;
        font-weight: 600;
    }}
    QLabel#MutedLabel {{
        color: palette(placeholder-text);
    }}
    QPlainTextEdit#CommandPreview {{
        font-family: monospace;
        font-size: 12px;
        border: 1px solid {border};
        border-radius: 6px;
        padding: 6px;
    }}
    """
