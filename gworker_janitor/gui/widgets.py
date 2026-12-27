"""Reusable minimalist Qt 6 widgets: StatusPill, HealthCard, and RemediationDialog."""

from __future__ import annotations

import json

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from gworker_janitor.collectors.system import format_journal_errors_txt, matches_ignore_pattern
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
    manage_ignores_requested = Signal()

    def __init__(self, check: CheckResult, dark: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.check = check
        self._expanded = False
        self._manage_ignores_btn: QPushButton | None = None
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

        # Inline button inside expanded Boot Journal Errors row to manage ignore list
        if check.id == "system.journal_errors":
            btn = QPushButton(tr("gui.manage_ignores"))
            btn.setCursor(Qt.CursorShape.ArrowCursor)
            btn.setVisible(False)
            btn.clicked.connect(self.manage_ignores_requested.emit)
            self._manage_ignores_btn = btn
            outer.addWidget(btn)

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        if self._expanded == expanded:
            return
        self._expanded = expanded
        self._details_box.setVisible(expanded)
        if self._manage_ignores_btn is not None:
            self._manage_ignores_btn.setVisible(expanded)
        self._chevron.setText("▾" if expanded else "▸")
        self.setProperty("expanded", expanded)
        # Refresh QSS border/background for [expanded="true"] property
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            pt = event.position().toPoint()
            # Ignore clicks inside the text box or inline button
            if self._details_box.isVisible() and self._details_box.geometry().contains(pt):
                super().mouseReleaseEvent(event)
                return
            if (
                self._manage_ignores_btn is not None
                and self._manage_ignores_btn.isVisible()
                and self._manage_ignores_btn.geometry().contains(pt)
            ):
                super().mouseReleaseEvent(event)
                return
            self.clicked.emit(self)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class HealthCard(QFrame):
    """Minimalist health card designed to read cleanly inside the 1/3 results overview pane."""

    row_clicked = Signal(object)  # forwards CheckRowWidget
    manage_ignores_requested = Signal()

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
            row.manage_ignores_requested.connect(self.manage_ignores_requested.emit)
            self.rows.append(row)
            root.addWidget(row)


class JournalIgnoreDialog(QDialog):
    """User-managed dialog for ignoring known harmless boot journal error patterns."""

    def __init__(
        self,
        active_errors: list[dict[str, object]],
        current_patterns: list[str],
        *,
        hostname: str = "",
        kernel: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("ign.title"))
        self.resize(700, 540)

        self._all_active_errors: list[dict[str, object]] = list(active_errors)
        self._patterns: list[str] = list(current_patterns)
        self._hostname = hostname
        self._kernel = kernel

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        intro = QLabel(tr("ign.intro"))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        # Active deduplicated boot errors + Export .txt button
        active_head = QHBoxLayout()
        active_head.addWidget(QLabel(f"<b>{tr('ign.active_heading')}</b>"), 1)
        self._export_btn = QPushButton(tr("ign.export_btn"))
        self._export_btn.clicked.connect(self._export_active_errors)
        active_head.addWidget(self._export_btn)
        layout.addLayout(active_head)

        self._active_list = QListWidget()
        self._active_list.setMaximumHeight(170)
        self._active_list.itemClicked.connect(self._on_active_clicked)
        self._active_list.itemDoubleClicked.connect(self._on_active_double_clicked)
        layout.addWidget(self._active_list)
        self._refresh_active_list()

        # Editable pattern input + Add button
        layout.addWidget(QLabel(f"<b>{tr('ign.pattern_label')}</b>"))
        add_row = QHBoxLayout()
        self._pattern_input = QLineEdit()
        self._pattern_input.setClearButtonEnabled(True)
        self._pattern_input.setPlaceholderText(tr("ign.pattern_placeholder"))
        self._pattern_input.returnPressed.connect(self._add_pattern)
        add_row.addWidget(self._pattern_input, 1)

        self._add_btn = QPushButton(tr("ign.add_btn"))
        self._add_btn.clicked.connect(self._add_pattern)
        add_row.addWidget(self._add_btn)
        layout.addLayout(add_row)

        # Saved ignore patterns list + Remove button
        saved_head = QHBoxLayout()
        saved_head.addWidget(QLabel(f"<b>{tr('ign.saved_heading')}</b>"), 1)
        self._remove_btn = QPushButton(tr("ign.remove_btn"))
        self._remove_btn.setEnabled(False)
        self._remove_btn.clicked.connect(self._remove_selected)
        saved_head.addWidget(self._remove_btn)
        layout.addLayout(saved_head)

        self._saved_list = QListWidget()
        self._saved_list.itemSelectionChanged.connect(self._sync_remove_btn)
        layout.addWidget(self._saved_list, 1)
        self._refresh_saved_list()

        # Save & Close / Cancel buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_btn.setText(tr("ign.close_btn"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @property
    def patterns(self) -> list[str]:
        return list(self._patterns)

    def remaining_active_errors(self) -> list[dict[str, object]]:
        """Return active errors not matched by the current in-dialog ignore patterns."""
        return [
            item
            for item in self._all_active_errors
            if not matches_ignore_pattern(str(item.get("message", "")), self._patterns)
        ]

    def _refresh_active_list(self) -> None:
        self._active_list.clear()
        remaining = self.remaining_active_errors()
        self._export_btn.setEnabled(bool(remaining))
        if not remaining:
            empty_item = QListWidgetItem(tr("ign.active_empty"))
            empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._active_list.addItem(empty_item)
            return
        for item in remaining:
            msg = str(item.get("message", "")).strip()
            cnt = int(item.get("count", 1))
            li = QListWidgetItem(f"({cnt}×) {msg}")
            li.setData(Qt.ItemDataRole.UserRole, msg)
            self._active_list.addItem(li)

    def _export_active_errors(self) -> None:
        remaining = self.remaining_active_errors()
        if not remaining:
            return
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        default_path = str(Path.home() / f"journal-errors-{stamp}.txt")
        selected_path, _ = QFileDialog.getSaveFileName(
            self,
            tr("ign.export_title"),
            default_path,
            tr("ign.export_filter"),
        )
        if not selected_path:
            return
        content = format_journal_errors_txt(
            remaining,
            hostname=self._hostname,
            kernel=self._kernel,
        )
        try:
            Path(selected_path).write_text(content, encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(
                self,
                tr("ign.export_err_title"),
                tr("ign.export_err_body", err=str(exc)),
            )
            return
        QMessageBox.information(
            self,
            tr("ign.export_ok_title"),
            tr("ign.export_ok_body", count=len(remaining), path=selected_path),
        )

    def _on_active_clicked(self, item: QListWidgetItem) -> None:
        msg = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(msg, str) and msg:
            self._pattern_input.setText(msg)

    def _on_active_double_clicked(self, item: QListWidgetItem) -> None:
        self._on_active_clicked(item)
        self._pattern_input.setFocus()
        self._pattern_input.selectAll()

    def _add_pattern(self) -> None:
        pat = self._pattern_input.text().strip()
        if not pat:
            return
        if pat not in self._patterns:
            self._patterns.append(pat)
            self._refresh_saved_list()
            self._refresh_active_list()
        self._pattern_input.clear()

    def _remove_selected(self) -> None:
        selected = self._saved_list.selectedItems()
        if not selected:
            return
        to_remove = {
            item.data(Qt.ItemDataRole.UserRole)
            for item in selected
            if isinstance(item.data(Qt.ItemDataRole.UserRole), str)
        }
        self._patterns = [p for p in self._patterns if p not in to_remove]
        self._refresh_saved_list()
        self._refresh_active_list()

    def _refresh_saved_list(self) -> None:
        self._saved_list.clear()
        if not self._patterns:
            empty_item = QListWidgetItem(tr("ign.saved_empty"))
            empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._saved_list.addItem(empty_item)
        else:
            for pat in self._patterns:
                li = QListWidgetItem(pat)
                li.setData(Qt.ItemDataRole.UserRole, pat)
                self._saved_list.addItem(li)
        self._sync_remove_btn()

    def _sync_remove_btn(self) -> None:
        has_real_selection = any(
            isinstance(item.data(Qt.ItemDataRole.UserRole), str)
            for item in self._saved_list.selectedItems()
        )
        self._remove_btn.setEnabled(has_real_selection)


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
