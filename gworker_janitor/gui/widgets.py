"""Reusable minimalist Qt 6 widgets: StatusPill, HealthCard, and RemediationDialog."""

from __future__ import annotations

import json

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from gworker_janitor.core.i18n import tr, tr_category, tr_check, tr_check_summary, tr_severity
from gworker_janitor.core.models import CategorySummary, CheckResult, RemediationAction, Severity
from gworker_janitor.gui.theme import is_dark_palette, severity_colors, severity_dot_color
from gworker_janitor.service.executor import ExecutionPlan, build_execution_plan


class StatusPill(QLabel):
    """Compact Green / Yellow / Red badge pill."""

    def __init__(self, severity: Severity, text: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_status(severity, text)

    def set_status(self, severity: Severity, text: str | None = None) -> None:
        dark = is_dark_palette()
        bg, fg = severity_colors(severity, dark)
        self.setText(text or tr_severity(severity.value))
        self.setStyleSheet(
            f"background-color: {bg}; color: {fg}; "
            "border-radius: 10px; padding: 2px 10px; font-weight: 600; font-size: 11px;"
        )


class CheckRowWidget(QFrame):
    """Clickable accordion check entry: click to toggle details, click another to switch."""

    clicked = Signal(object)  # emits self

    def __init__(self, check: CheckResult, dark: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.check = check
        self._expanded = False
        self.setObjectName("CheckRow")
        self.setProperty("expanded", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tr("gui.click_for_details"))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 6)
        outer.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)

        dot = QLabel("●")
        dot.setStyleSheet(f"color: {severity_dot_color(check.severity, dark)}; font-size: 11px;")
        dot.setFixedWidth(12)
        top.addWidget(dot)

        name = QLabel(f"<b>{tr_check(check.id, check.title)}</b>")
        name.setWordWrap(True)
        top.addWidget(name, 1)

        self._chevron = QLabel("▸")
        self._chevron.setObjectName("MutedLabel")
        self._chevron.setFixedWidth(12)
        self._chevron.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self._chevron)

        outer.addLayout(top)

        summary = QLabel(tr_check_summary(check))
        summary.setWordWrap(True)
        summary.setContentsMargins(18, 0, 0, 0)
        outer.addWidget(summary)

        # Collapsible per-check details box (selectable text; clicks inside do not collapse)
        self._details_box = QPlainTextEdit()
        self._details_box.setObjectName("CommandPreview")
        self._details_box.setReadOnly(True)
        self._details_box.setMaximumHeight(180)
        self._details_box.setCursor(Qt.CursorShape.IBeamCursor)
        self._details_box.setVisible(False)
        if check.details:
            self._details_box.setPlainText(
                json.dumps(check.details, indent=2, ensure_ascii=False)
            )
        else:
            self._details_box.setPlainText(tr("gui.no_extra_details"))
        outer.addWidget(self._details_box)

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        if self._expanded == expanded:
            return
        self._expanded = expanded
        self._details_box.setVisible(expanded)
        self._chevron.setText("▾" if expanded else "▸")
        self.setProperty("expanded", expanded)
        # Refresh QSS border/background for [expanded="true"] property
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            # Ignore clicks inside the text box so users can select/copy details freely
            if not (self._details_box.isVisible() and self._details_box.geometry().contains(event.position().toPoint())):
                self.clicked.emit(self)
                event.accept()
                return
        super().mouseReleaseEvent(event)


class HealthCard(QFrame):
    """Minimalist health card designed to read cleanly inside the 1/3 results overview pane."""

    row_clicked = Signal(object)  # forwards CheckRowWidget

    def __init__(self, category: CategorySummary, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HealthCard")
        self._category = category
        self.rows: list[CheckRowWidget] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(6)

        # Clean header row (no separate Details button — click any entry directly)
        header = QHBoxLayout()
        header.setSpacing(6)
        title = QLabel(tr_category(category.id, category.title))
        title.setObjectName("CardTitle")
        title.setWordWrap(True)
        header.addWidget(title, 1)

        header.addWidget(StatusPill(category.severity))
        root.addLayout(header)

        # Clickable per-check accordion rows
        dark = is_dark_palette()
        for chk in category.checks:
            row = CheckRowWidget(chk, dark, self)
            row.clicked.connect(self.row_clicked.emit)
            self.rows.append(row)
            root.addWidget(row)


class RemediationDialog(QDialog):
    """Explicit user review & confirmation dialog before running any remediation."""

    def __init__(
        self,
        actions: list[RemediationAction],
        *,
        snapper_config: str = "root",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("rem.title"))
        self.resize(700, 520)

        self._actions = list(actions)
        self._snapper_config = snapper_config
        self._checkboxes: list[tuple[QCheckBox, RemediationAction]] = []
        self.execution_plan: ExecutionPlan | None = None
        self.prefer_konsole: bool = True

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        intro = QLabel(tr("rem.intro"))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        # Scrollable action checklist
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        list_layout = QVBoxLayout(scroll_content)
        list_layout.setSpacing(6)

        if not actions:
            empty = QLabel(tr("rem.empty"))
            empty.setObjectName("MutedLabel")
            list_layout.addWidget(empty)
        else:
            for action in actions:
                box = QFrame()
                box.setObjectName("CheckRow")
                bl = QVBoxLayout(box)
                bl.setContentsMargins(8, 6, 8, 6)
                bl.setSpacing(2)

                tags = []
                if action.source == "agy":
                    tags.append(tr("rem.tag_agy"))
                if action.requires_root:
                    tags.append(tr("rem.tag_root"))
                if action.requires_snapper_checkpoint:
                    tags.append(tr("rem.tag_snapper"))
                if action.interactive_only:
                    tags.append(tr("rem.tag_konsole"))
                tag_str = f"  [{', '.join(tags)}]" if tags else ""

                cb = QCheckBox(f"{action.title}{tag_str}")
                cb.toggled.connect(self._refresh_preview)
                bl.addWidget(cb)

                if action.description:
                    desc = QLabel(action.description)
                    desc.setObjectName("MutedLabel")
                    desc.setWordWrap(True)
                    desc.setContentsMargins(24, 0, 0, 0)
                    bl.addWidget(desc)

                self._checkboxes.append((cb, action))
                list_layout.addWidget(box)

        list_layout.addStretch(1)
        scroll.setWidget(scroll_content)
        layout.addWidget(scroll, 2)

        # Safety options
        self._snapper_cb = QCheckBox(tr("rem.snapper_cb", cfg=snapper_config))
        self._snapper_cb.setChecked(True)
        self._snapper_cb.toggled.connect(self._refresh_preview)
        layout.addWidget(self._snapper_cb)

        self._konsole_cb = QCheckBox(tr("rem.konsole_cb"))
        self._konsole_cb.setChecked(True)
        layout.addWidget(self._konsole_cb)

        # Exact command preview
        preview_lbl = QLabel(f"<b>{tr('rem.preview_label')}</b>")
        layout.addWidget(preview_lbl)

        self._preview = QPlainTextEdit()
        self._preview.setObjectName("CommandPreview")
        self._preview.setReadOnly(True)
        self._preview.setMinimumHeight(120)
        layout.addWidget(self._preview, 1)

        # Dialog buttons
        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        self._ok_btn = self._buttons.button(QDialogButtonBox.StandardButton.Ok)
        self._ok_btn.setText(tr("rem.confirm_btn"))
        self._buttons.accepted.connect(self._on_accept)
        self._buttons.rejected.connect(self.reject)
        layout.addWidget(self._buttons)

        self._refresh_preview()

    def _selected_actions(self) -> list[RemediationAction]:
        return [act for cb, act in self._checkboxes if cb.isChecked()]

    def _refresh_preview(self) -> None:
        selected = self._selected_actions()
        if not selected:
            self._preview.setPlainText(tr("rem.preview_empty"))
            self._ok_btn.setEnabled(False)
            self._snapper_cb.setEnabled(False)
            return

        needs_snapper = any(a.requires_snapper_checkpoint for a in selected)
        self._snapper_cb.setEnabled(needs_snapper)

        plan = build_execution_plan(
            selected,
            create_snapper_checkpoint=self._snapper_cb.isChecked() and needs_snapper,
            snapper_config=self._snapper_config,
        )
        self._preview.setPlainText(plan.render_preview())
        self._ok_btn.setEnabled(True)

        if plan.interactive_only:
            self._konsole_cb.setChecked(True)
            self._konsole_cb.setEnabled(False)
        else:
            self._konsole_cb.setEnabled(True)

    def _on_accept(self) -> None:
        selected = self._selected_actions()
        if not selected:
            return
        needs_snapper = any(a.requires_snapper_checkpoint for a in selected)
        self.execution_plan = build_execution_plan(
            selected,
            create_snapper_checkpoint=self._snapper_cb.isChecked() and needs_snapper,
            snapper_config=self._snapper_config,
        )
        self.prefer_konsole = self._konsole_cb.isChecked() or self.execution_plan.interactive_only
        self.accept()
