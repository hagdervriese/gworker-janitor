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
        self.setText(text or severity.label)
        self.setStyleSheet(
            f"background-color: {bg}; color: {fg}; "
            "border-radius: 10px; padding: 2px 10px; font-weight: 600; font-size: 11px;"
        )


class HealthCard(QFrame):
    """Minimalist health card displaying one Layer 1 category and expandable details."""

    def __init__(self, category: CategorySummary, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HealthCard")
        self._category = category

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        # Header row
        header = QHBoxLayout()
        title = QLabel(category.title)
        title.setObjectName("CardTitle")
        header.addWidget(title)
        header.addStretch(1)

        self._details_btn = QPushButton("Details")
        self._details_btn.setFlat(True)
        self._details_btn.setCheckable(True)
        self._details_btn.toggled.connect(self._toggle_details)
        header.addWidget(self._details_btn)

        header.addWidget(StatusPill(category.severity))
        root.addLayout(header)

        # Check rows
        dark = is_dark_palette()
        for chk in category.checks:
            root.addWidget(self._build_check_row(chk, dark))

        # Collapsible JSON/metadata preview
        self._details_box = QPlainTextEdit()
        self._details_box.setObjectName("CommandPreview")
        self._details_box.setReadOnly(True)
        self._details_box.setMaximumHeight(180)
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
        layout = QHBoxLayout(row)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(8)

        dot = QLabel("●")
        dot.setStyleSheet(f"color: {severity_dot_color(chk.severity, dark)}; font-size: 12px;")
        dot.setFixedWidth(14)
        layout.addWidget(dot)

        name = QLabel(f"<b>{chk.title}</b>")
        name.setMinimumWidth(165)
        layout.addWidget(name)

        summary = QLabel(chk.summary)
        summary.setWordWrap(True)
        layout.addWidget(summary, 1)

        return row

    def _toggle_details(self, checked: bool) -> None:
        self._details_box.setVisible(checked)
        self._details_btn.setText("Hide" if checked else "Details")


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
        self.setWindowTitle("Review & Apply Selected Fixes — gWorker Janitor")
        self.resize(680, 520)

        self._actions = list(actions)
        self._snapper_config = snapper_config
        self._checkboxes: list[tuple[QCheckBox, RemediationAction]] = []
        self.execution_plan: ExecutionPlan | None = None
        self.prefer_konsole: bool = True

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        intro = QLabel(
            "Select the remediation actions you want to run. "
            "Every command is shown verbatim below before execution."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        # Scrollable action checklist
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        list_layout = QVBoxLayout(scroll_content)
        list_layout.setSpacing(6)

        if not actions:
            empty = QLabel("No pending remediation actions for this scan.")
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
                    tags.append("agy proposal")
                if action.requires_root:
                    tags.append("root")
                if action.requires_snapper_checkpoint:
                    tags.append("Snapper checkpoint")
                if action.interactive_only:
                    tags.append("Konsole")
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
        self._snapper_cb = QCheckBox(
            f"Create reversible Snapper checkpoint (`snapper -c {snapper_config} create -d \"pre-janitor: ...\"`)"
        )
        self._snapper_cb.setChecked(True)
        self._snapper_cb.toggled.connect(self._refresh_preview)
        layout.addWidget(self._snapper_cb)

        self._konsole_cb = QCheckBox(
            "Run interactively in Konsole (recommended so you can watch output & confirm prompts)"
        )
        self._konsole_cb.setChecked(True)
        layout.addWidget(self._konsole_cb)

        # Exact command preview
        preview_lbl = QLabel("<b>Exact Commands Preview:</b>")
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
        self._ok_btn.setText("Confirm & Run Selected")
        self._buttons.accepted.connect(self._on_accept)
        self._buttons.rejected.connect(self.reject)
        layout.addWidget(self._buttons)

        self._refresh_preview()

    def _selected_actions(self) -> list[RemediationAction]:
        return [act for cb, act in self._checkboxes if cb.isChecked()]

    def _refresh_preview(self) -> None:
        selected = self._selected_actions()
        if not selected:
            self._preview.setPlainText("# Select one or more actions above to preview commands.")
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
