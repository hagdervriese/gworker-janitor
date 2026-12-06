"""Reusable minimalist Qt 6 widgets: StatusPill, HealthCard, and RemediationDialog."""

from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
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


class HealthCard(QFrame):
    """Minimalist health card designed to read cleanly inside the 1/3 results overview pane."""

    def __init__(self, category: CategorySummary, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HealthCard")
        self._category = category

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(6)

        # Header row
        header = QHBoxLayout()
        header.setSpacing(6)
        title = QLabel(tr_category(category.id, category.title))
        title.setObjectName("CardTitle")
        title.setWordWrap(True)
        header.addWidget(title, 1)

        self._details_btn = QPushButton(tr("gui.details_show"))
        self._details_btn.setFlat(True)
        self._details_btn.setCheckable(True)
        self._details_btn.toggled.connect(self._toggle_details)
        header.addWidget(self._details_btn)

        header.addWidget(StatusPill(category.severity))
        root.addLayout(header)

        # Compact two-line check rows optimized for 1/3-width overview column
        dark = is_dark_palette()
        for chk in category.checks:
            root.addWidget(self._build_check_row(chk, dark))

        # Collapsible JSON/metadata preview
        self._details_box = QPlainTextEdit()
        self._details_box.setObjectName("CommandPreview")
        self._details_box.setReadOnly(True)
        self._details_box.setMaximumHeight(160)
        self._details_box.setVisible(False)
        self._details_box.setPlainText(
            json.dumps(
                {c.id: c.details for c in category.checks if c.details},
                indent=2,
                ensure_ascii=False,
            )
        )
        root.addWidget(self._details_box)

    def _build_check_row(self, chk: CheckResult, dark: bool) -> QFrame:
        row = QFrame()
        row.setObjectName("CheckRow")
        outer = QVBoxLayout(row)
        outer.setContentsMargins(8, 5, 8, 5)
        outer.setSpacing(2)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)

        dot = QLabel("●")
        dot.setStyleSheet(f"color: {severity_dot_color(chk.severity, dark)}; font-size: 11px;")
        dot.setFixedWidth(12)
        top.addWidget(dot)

        name = QLabel(f"<b>{tr_check(chk.id, chk.title)}</b>")
        name.setWordWrap(True)
        top.addWidget(name, 1)
        outer.addLayout(top)

        summary = QLabel(tr_check_summary(chk))
        summary.setWordWrap(True)
        summary.setContentsMargins(18, 0, 0, 0)
        outer.addWidget(summary)

        return row

    def _toggle_details(self, checked: bool) -> None:
        self._details_box.setVisible(checked)
        self._details_btn.setText(tr("gui.details_hide") if checked else tr("gui.details_show"))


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
            return

        plan = build_execution_plan(
            selected,
            create_snapper_checkpoint=self._snapper_cb.isChecked(),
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
        self.execution_plan = build_execution_plan(
            selected,
            create_snapper_checkpoint=self._snapper_cb.isChecked(),
            snapper_config=self._snapper_config,
        )
        self.prefer_konsole = self._konsole_cb.isChecked() or self.execution_plan.interactive_only
        self.accept()
