"""Main window for the gWorker Janitor Qt 6 Command Center."""

from __future__ import annotations

import html

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from gworker_janitor import __app_title__, __version__
from gworker_janitor.ai.agy_client import (
    TriageResult,
    collect_pacnew_diff,
    detect_agy,
    launch_agy_in_konsole,
)
from gworker_janitor.core.config import JanitorConfig, load_config
from gworker_janitor.core.models import HealthReport, RemediationAction, Severity
from gworker_janitor.gui.widgets import HealthCard, RemediationDialog, StatusPill
from gworker_janitor.gui.workers import ExecutionWorker, ScanWorker, TriageWorker
from gworker_janitor.service.executor import ExecutionResult
from gworker_janitor.service.watcher import disable_watcher, enable_watcher, get_watcher_status


class MainWindow(QMainWindow):
    """Minimalist native Qt 6 Command Center for gWorker workstations."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{__app_title__} v{__version__}")
        self.resize(1120, 740)

        self._config: JanitorConfig = load_config()
        self._report: HealthReport | None = None
        self._triage: TriageResult | None = None
        self._agy_status = detect_agy(custom_binary=self._config.agy_binary)

        self._scan_worker: ScanWorker | None = None
        self._triage_worker: TriageWorker | None = None
        self._exec_worker: ExecutionWorker | None = None

        self._build_ui()
        self._sync_watcher_selector()

        # Run initial zero-token Layer 1 scan immediately after window shows
        QTimer.singleShot(80, self.start_scan)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 14, 14, 10)
        root.setSpacing(12)

        # --- Top Health Banner ---
        banner = QFrame()
        banner.setObjectName("TopBanner")
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(14, 10, 14, 10)
        bl.setSpacing(12)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_row = QHBoxLayout()
        title_lbl = QLabel(f"<b>{__app_title__}</b>")
        title_lbl.setStyleSheet("font-size: 16px;")
        title_row.addWidget(title_lbl)
        self._overall_pill = StatusPill(Severity.GREEN, "SCANNING")
        title_row.addWidget(self._overall_pill)
        title_row.addStretch(1)
        title_col.addLayout(title_row)

        self._subtitle_lbl = QLabel("Read-only Layer 1 collector (zero AI tokens)")
        self._subtitle_lbl.setObjectName("MutedLabel")
        title_col.addWidget(self._subtitle_lbl)
        bl.addLayout(title_col, 1)

        # Watcher cadence selector
        watcher_lbl = QLabel("Watcher:")
        watcher_lbl.setObjectName("MutedLabel")
        bl.addWidget(watcher_lbl)

        self._watcher_combo = QComboBox()
        self._watcher_combo.addItem("Off", "off")
        self._watcher_combo.addItem("Daily", "daily")
        self._watcher_combo.addItem("Weekly", "weekly")
        self._watcher_combo.setToolTip(
            "Quiet systemd --user timer (zero idle RAM, zero AI tokens; notifies only on Yellow/Red)"
        )
        self._watcher_combo.currentIndexChanged.connect(self._on_watcher_changed)
        bl.addWidget(self._watcher_combo)

        self._offline_cb = QCheckBox("Offline")
        self._offline_cb.setToolTip("Skip network checks (Arch News, Chrome API, appima check)")
        bl.addWidget(self._offline_cb)

        self._scan_btn = QPushButton("Scan Now")
        self._scan_btn.clicked.connect(self.start_scan)
        bl.addWidget(self._scan_btn)

        self._fixes_btn = QPushButton("Review Fixes (0)")
        self._fixes_btn.setEnabled(False)
        self._fixes_btn.clicked.connect(self._open_remediation_dialog)
        bl.addWidget(self._fixes_btn)

        root.addWidget(banner)

        # --- Main Splitter: Left Health Cards | Right `agy` Co-Pilot ---
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left pane: scrollable health cards
        cards_scroll = QScrollArea()
        cards_scroll.setWidgetResizable(True)
        cards_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._cards_container = QWidget()
        self._cards_layout = QVBoxLayout(self._cards_container)
        self._cards_layout.setContentsMargins(0, 0, 6, 0)
        self._cards_layout.setSpacing(10)
        self._cards_layout.addStretch(1)
        cards_scroll.setWidget(self._cards_container)
        splitter.addWidget(cards_scroll)

        # Right pane: Antigravity CLI (`agy`) Co-Pilot panel
        copilot = QFrame()
        copilot.setObjectName("CopilotPanel")
        cl = QVBoxLayout(copilot)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(10)

        cp_head = QHBoxLayout()
        cp_title = QLabel("Janitor Co-Pilot (agy)")
        cp_title.setObjectName("SectionTitle")
        cp_head.addWidget(cp_title)
        cp_head.addStretch(1)

        agy_badge_txt = (
            f"agy v{self._agy_status.version}"
            if self._agy_status.available and self._agy_status.version
            else ("agy ready" if self._agy_status.available else "agy not installed")
        )
        self._agy_badge = StatusPill(
            Severity.GREEN if self._agy_status.available else Severity.YELLOW,
            agy_badge_txt,
        )
        cp_head.addWidget(self._agy_badge)
        cl.addLayout(cp_head)

        cp_hint = QLabel(
            "Feeds only the compact Layer 1 JSON health report into `agy` on demand for plain-English triage."
        )
        cp_hint.setObjectName("MutedLabel")
        cp_hint.setWordWrap(True)
        cl.addWidget(cp_hint)

        self._question_input = QLineEdit()
        self._question_input.setPlaceholderText("Optional question (e.g. 'Are these journal errors harmless?')")
        self._question_input.returnPressed.connect(self.start_triage)
        cl.addWidget(self._question_input)

        # Optional on-demand .pacnew diff selector (shown only when .pacnew files exist)
        self._pacnew_row = QWidget()
        pr = QHBoxLayout(self._pacnew_row)
        pr.setContentsMargins(0, 0, 0, 0)
        pr.addWidget(QLabel("Attach .pacnew diff:"))
        self._pacnew_combo = QComboBox()
        pr.addWidget(self._pacnew_combo, 1)
        self._pacnew_row.setVisible(False)
        cl.addWidget(self._pacnew_row)

        btn_row = QHBoxLayout()
        self._triage_btn = QPushButton("Ask Janitor (agy)")
        self._triage_btn.setEnabled(False)
        self._triage_btn.clicked.connect(self.start_triage)
        btn_row.addWidget(self._triage_btn, 1)

        self._konsole_btn = QPushButton("Open in agy (Konsole)")
        self._konsole_btn.setEnabled(self._agy_status.available)
        self._konsole_btn.clicked.connect(self._open_in_konsole)
        btn_row.addWidget(self._konsole_btn)
        cl.addLayout(btn_row)

        self._triage_view = QTextBrowser()
        self._triage_view.setOpenExternalLinks(True)
        self._triage_view.setPlaceholderText(
            "Click 'Ask Janitor (agy)' after a scan to get plain-English triage, "
            "explanations, and reviewable Arch / gWorker remediation proposals.\n\n"
            "Zero AI tokens are used until you click Ask Janitor."
        )
        cl.addWidget(self._triage_view, 1)

        footer_row = QHBoxLayout()
        self._triage_meta = QLabel("")
        self._triage_meta.setObjectName("MutedLabel")
        footer_row.addWidget(self._triage_meta, 1)

        copy_btn = QPushButton("Copy Compact JSON")
        copy_btn.setFlat(True)
        copy_btn.clicked.connect(self._copy_compact_json)
        footer_row.addWidget(copy_btn)
        cl.addLayout(footer_row)

        splitter.addWidget(copilot)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, 1)

        self.statusBar().showMessage("Ready")

    # ------------------------------------------------------------------
    # Layer 1 Scanning
    # ------------------------------------------------------------------
    def start_scan(self) -> None:
        if self._scan_worker and self._scan_worker.isRunning():
            return
        self._scan_btn.setEnabled(False)
        self._triage_btn.setEnabled(False)
        self._overall_pill.set_status(Severity.GREEN, "SCANNING...")
        self.statusBar().showMessage("Running read-only Layer 1 health checks...")

        self._scan_worker = ScanWorker(offline=self._offline_cb.isChecked(), config=self._config)
        self._scan_worker.scan_finished.connect(self._on_scan_finished)
        self._scan_worker.scan_failed.connect(self._on_scan_failed)
        self._scan_worker.start()

    def _on_scan_finished(self, report: HealthReport) -> None:
        self._report = report
        self._scan_btn.setEnabled(True)
        self._triage_btn.setEnabled(self._agy_status.available)

        counts = report.counts()
        self._overall_pill.set_status(report.overall_severity)
        self._subtitle_lbl.setText(
            f"{report.hostname} · {report.kernel} · "
            f"OK {counts['green']} · Warn {counts['yellow']} · Crit {counts['red']} · "
            f"{report.scan_duration_ms} ms"
        )

        # Rebuild health cards
        while self._cards_layout.count():
            item = self._cards_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        for cat in report.categories:
            self._cards_layout.addWidget(HealthCard(cat))
        self._cards_layout.addStretch(1)

        # Populate optional .pacnew selector if any exist
        pacnew_files: list[str] = []
        for chk in report.all_checks():
            if chk.id == "arch.pacnew":
                pacnew_files = list(chk.details.get("pacnew", []))
                break
        self._pacnew_combo.clear()
        if pacnew_files:
            self._pacnew_combo.addItem("None", "")
            for p in pacnew_files:
                self._pacnew_combo.addItem(p, p)
            self._pacnew_row.setVisible(True)
        else:
            self._pacnew_row.setVisible(False)

        self._update_fixes_button()
        self.statusBar().showMessage(
            f"Scan complete in {report.scan_duration_ms} ms ({report.timestamp})"
        )

    def _on_scan_failed(self, err: str) -> None:
        self._scan_btn.setEnabled(True)
        self._overall_pill.set_status(Severity.RED, "ERROR")
        self.statusBar().showMessage(f"Scan failed: {err}")
        QMessageBox.warning(self, "Scan Error", f"Health scan failed:\n{err}")

    # ------------------------------------------------------------------
    # Layer 2 Antigravity CLI (`agy`) Triage & Konsole Handoff
    # ------------------------------------------------------------------
    def start_triage(self) -> None:
        if not self._report:
            return
        if self._triage_worker and self._triage_worker.isRunning():
            return

        if not self._agy_status.available:
            QMessageBox.information(
                self,
                "Antigravity CLI (`agy`) Not Found",
                self._agy_status.install_hint,
            )
            return

        extra_ctx: str | None = None
        selected_pacnew = self._pacnew_combo.currentData() if self._pacnew_row.isVisible() else ""
        if selected_pacnew:
            extra_ctx = collect_pacnew_diff(str(selected_pacnew))

        self._triage_btn.setEnabled(False)
        self._triage_btn.setText("Asking agy...")
        self._triage_meta.setText("Running headless `agy` triage...")
        self.statusBar().showMessage("Contacting Antigravity CLI (`agy`) with compact JSON report...")

        self._triage_worker = TriageWorker(
            self._report,
            config=self._config,
            extra_context=extra_ctx,
            user_question=self._question_input.text().strip() or None,
        )
        self._triage_worker.triage_finished.connect(self._on_triage_finished)
        self._triage_worker.triage_failed.connect(self._on_triage_failed)
        self._triage_worker.start()

    def _on_triage_finished(self, result: TriageResult) -> None:
        self._triage = result
        self._triage_btn.setEnabled(True)
        self._triage_btn.setText("Ask Janitor (agy)")

        if not result.ok:
            self._triage_view.setPlainText(f"Triage error:\n{result.error}")
            self._triage_meta.setText("Triage failed")
            self.statusBar().showMessage(f"agy triage error: {result.error}")
            return

        html_parts = [
            f"<h3>{html.escape(result.headline)}</h3>",
            f"<p>{html.escape(result.overall_assessment)}</p>",
        ]
        if result.findings:
            html_parts.append("<h4>Prioritized Findings</h4><ul>")
            for f in result.findings:
                html_parts.append(
                    f"<li><b>[{html.escape(f.severity.label)}] {html.escape(f.check_id)}:</b> "
                    f"{html.escape(f.explanation)}"
                    f"<br/><i>Recommendation:</i> {html.escape(f.recommendation)}</li>"
                )
            html_parts.append("</ul>")

        if result.proposed_fixes:
            html_parts.append("<h4>Proposed Safe Fixes (click 'Review Fixes' to inspect &amp; apply)</h4><ul>")
            for fix in result.proposed_fixes:
                snap = " (Snapper checkpoint)" if fix.requires_snapper_checkpoint else ""
                cmds = "; ".join(fix.commands)
                html_parts.append(
                    f"<li><b>{html.escape(fix.title)}</b>{snap}"
                    f"<br/><code>{html.escape(cmds)}</code></li>"
                )
            html_parts.append("</ul>")

        self._triage_view.setHtml("\n".join(html_parts))

        meta = []
        if result.duration_seconds is not None:
            meta.append(f"{result.duration_seconds:.1f}s")
        if result.usage.get("total_tokens") is not None:
            meta.append(f"{result.usage['total_tokens']} tokens")
        if result.conversation_id:
            meta.append("Konsole resume ready")
        self._triage_meta.setText(" · ".join(meta))

        self._update_fixes_button()
        self.statusBar().showMessage("Antigravity CLI triage complete.")

    def _on_triage_failed(self, err: str) -> None:
        self._triage_btn.setEnabled(True)
        self._triage_btn.setText("Ask Janitor (agy)")
        self._triage_view.setPlainText(f"Triage failed:\n{err}")
        self.statusBar().showMessage(f"Triage failed: {err}")

    def _open_in_konsole(self) -> None:
        conv_id = self._triage.conversation_id if (self._triage and self._triage.ok) else None
        ok, msg = launch_agy_in_konsole(
            self._report,
            conversation_id=conv_id,
            focus_note=self._question_input.text().strip() or None,
            agy_binary=self._config.agy_binary,
        )
        self.statusBar().showMessage(msg)
        if not ok:
            QMessageBox.warning(self, "Open in agy (Konsole)", msg)

    def _copy_compact_json(self) -> None:
        if not self._report:
            return
        QApplication.clipboard().setText(self._report.to_compact_json())
        self.statusBar().showMessage("Copied compact JSON health report to clipboard.")

    # ------------------------------------------------------------------
    # Reviewable Remediation Flow
    # ------------------------------------------------------------------
    def _combined_remediations(self) -> list[RemediationAction]:
        actions: list[RemediationAction] = []
        seen: set[str] = set()
        if self._report:
            for act in self._report.all_remediations():
                seen.add(act.id)
                actions.append(act)
        if self._triage and self._triage.ok:
            for act in self._triage.proposed_fixes:
                if act.id not in seen:
                    seen.add(act.id)
                    actions.append(act)
        return actions

    def _update_fixes_button(self) -> None:
        actions = self._combined_remediations()
        self._fixes_btn.setText(f"Review Fixes ({len(actions)})")
        self._fixes_btn.setEnabled(bool(actions))

    def _open_remediation_dialog(self) -> None:
        actions = self._combined_remediations()
        dlg = RemediationDialog(
            actions,
            snapper_config=self._config.snapper_config,
            parent=self,
        )
        if dlg.exec() != RemediationDialog.DialogCode.Accepted or not dlg.execution_plan:
            return

        self._fixes_btn.setEnabled(False)
        self.statusBar().showMessage("Launching reviewed remediation plan...")
        self._exec_worker = ExecutionWorker(dlg.execution_plan, prefer_konsole=dlg.prefer_konsole)
        self._exec_worker.exec_finished.connect(self._on_exec_finished)
        self._exec_worker.start()

    def _on_exec_finished(self, res: ExecutionResult) -> None:
        self._update_fixes_button()
        if res.launched_in_konsole:
            self.statusBar().showMessage("Opened remediation session in Konsole. Click 'Scan Now' when done.")
            return
        if res.ok:
            self.statusBar().showMessage("Remediation completed. Refreshing health scan...")
            self.start_scan()
        else:
            QMessageBox.warning(
                self,
                "Remediation Failed",
                res.stderr or f"Command exited with status {res.returncode}.",
            )
            self.statusBar().showMessage("Remediation exited with an error.")

    # ------------------------------------------------------------------
    # Quiet Background Watcher Toggle
    # ------------------------------------------------------------------
    def _sync_watcher_selector(self) -> None:
        st = get_watcher_status()
        self._watcher_combo.blockSignals(True)
        idx = self._watcher_combo.findData(st.schedule)
        self._watcher_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._watcher_combo.blockSignals(False)

    def _on_watcher_changed(self, _index: int) -> None:
        schedule = str(self._watcher_combo.currentData())
        if schedule == "off":
            ok, msg = disable_watcher()
        else:
            ok, msg = enable_watcher(schedule)
        self.statusBar().showMessage(msg)
        if not ok:
            QMessageBox.warning(self, "Watcher Timer", msg)
            self._sync_watcher_selector()
