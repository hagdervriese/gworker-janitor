"""Main window for the gWorker Janitor Qt 6 Command Center."""

from __future__ import annotations

import html
import subprocess

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent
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
    AgyStatus,
    TriageResult,
    build_agy_login_konsole_command,
    collect_pacnew_diff,
    detect_agy,
    launch_agy_in_konsole,
)
from gworker_janitor.core.config import JanitorConfig, load_config, save_config
from gworker_janitor.core.i18n import set_language, tr, tr_severity
from gworker_janitor.core.models import HealthReport, RemediationAction, Severity
from gworker_janitor.gui.widgets import (
    CheckRowWidget,
    HealthCard,
    InstalledAppsDialog,
    JournalIgnoreDialog,
    RemediationDialog,
    StatusPill,
)
from gworker_janitor.gui.workers import (
    AgyAuthWorker,
    ExecutionWorker,
    ScanWorker,
    TriageWorker,
    stop_worker,
)
from gworker_janitor.service.executor import ExecutionResult
from gworker_janitor.service.watcher import disable_watcher, enable_watcher, get_watcher_status


class MainWindow(QMainWindow):
    """Minimalist native Qt 6 Command Center (1/3 Results Overview · 2/3 Co-Pilot)."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{__app_title__} v{__version__}")
        self.resize(1170, 760)

        self._config: JanitorConfig = load_config()
        set_language(self._config.language)

        self._report: HealthReport | None = None
        self._triage: TriageResult | None = None
        self._expanded_row: CheckRowWidget | None = None
        self._agy_status = detect_agy(custom_binary=self._config.agy_binary)

        self._scan_worker: ScanWorker | None = None
        self._triage_worker: TriageWorker | None = None
        self._auth_worker: AgyAuthWorker | None = None
        self._exec_worker: ExecutionWorker | None = None
        self._login_proc: subprocess.Popen[bytes] | None = None
        self._login_poll_timer = QTimer(self)
        self._login_poll_timer.setInterval(500)
        self._login_poll_timer.timeout.connect(self._poll_login_proc)
        self._announce_next_auth: bool = False
        self._closing: bool = False

        self._build_ui()
        self._sync_watcher_selector()
        self._sync_language_selector()

        # Apply exact 1/3 left · 2/3 right split once geometry is realized, then scan
        self._split_timer = QTimer(self)
        self._split_timer.setSingleShot(True)
        self._split_timer.timeout.connect(self._apply_initial_split)
        self._split_timer.start(0)

        self._init_scan_timer = QTimer(self)
        self._init_scan_timer.setSingleShot(True)
        self._init_scan_timer.timeout.connect(self.start_scan)
        self._init_scan_timer.start(80)

        self._init_auth_timer = QTimer(self)
        self._init_auth_timer.setSingleShot(True)
        self._init_auth_timer.timeout.connect(self.check_agy_connection)
        if self._agy_status.available:
            self._init_auth_timer.start(150)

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
        bl.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_row = QHBoxLayout()
        title_lbl = QLabel(f"<b>{__app_title__}</b>")
        title_lbl.setStyleSheet("font-size: 16px;")
        title_row.addWidget(title_lbl)
        self._overall_pill = StatusPill(Severity.GREEN, tr("sev.scanning"))
        title_row.addWidget(self._overall_pill)
        title_row.addStretch(1)
        title_col.addLayout(title_row)

        self._subtitle_lbl = QLabel(tr("gui.subtitle_initial"))
        self._subtitle_lbl.setObjectName("MutedLabel")
        title_col.addWidget(self._subtitle_lbl)
        bl.addLayout(title_col, 1)

        # Language selector (Auto / English / Deutsch)
        self._lang_lbl = QLabel(tr("gui.lang_label"))
        self._lang_lbl.setObjectName("MutedLabel")
        bl.addWidget(self._lang_lbl)

        self._lang_combo = QComboBox()
        self._lang_combo.addItem(tr("gui.lang_auto"), "auto")
        self._lang_combo.addItem("English", "en")
        self._lang_combo.addItem("Deutsch", "de")
        self._lang_combo.currentIndexChanged.connect(self._on_language_changed)
        bl.addWidget(self._lang_combo)

        # Watcher cadence selector
        self._watcher_lbl = QLabel(tr("gui.watcher_label"))
        self._watcher_lbl.setObjectName("MutedLabel")
        bl.addWidget(self._watcher_lbl)

        self._watcher_combo = QComboBox()
        self._watcher_combo.addItem(tr("gui.watcher_off"), "off")
        self._watcher_combo.addItem(tr("gui.watcher_daily"), "daily")
        self._watcher_combo.addItem(tr("gui.watcher_weekly"), "weekly")
        self._watcher_combo.setToolTip(tr("gui.watcher_tooltip"))
        self._watcher_combo.currentIndexChanged.connect(self._on_watcher_changed)
        bl.addWidget(self._watcher_combo)

        self._offline_cb = QCheckBox(tr("gui.offline"))
        self._offline_cb.setToolTip(tr("gui.offline_tooltip"))
        bl.addWidget(self._offline_cb)

        self._scan_btn = QPushButton(tr("gui.scan_now"))
        self._scan_btn.clicked.connect(self.start_scan)
        bl.addWidget(self._scan_btn)

        self._apps_btn = QPushButton(tr("gui.apps_btn"))
        self._apps_btn.setToolTip(tr("gui.apps_tooltip"))
        self._apps_btn.clicked.connect(self._open_installed_apps_dialog)
        bl.addWidget(self._apps_btn)

        self._fixes_btn = QPushButton(tr("gui.review_fixes", count=0))
        self._fixes_btn.setEnabled(False)
        self._fixes_btn.clicked.connect(self._open_remediation_dialog)
        bl.addWidget(self._fixes_btn)

        root.addWidget(banner)

        # --- Main Splitter: 1/3 Left (Results Overview) | 2/3 Right (Janitor Co-Pilot) ---
        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._splitter.setChildrenCollapsible(False)

        # Left 1/3 pane: scrollable health cards overview
        cards_scroll = QScrollArea()
        cards_scroll.setWidgetResizable(True)
        cards_scroll.setFrameShape(QFrame.Shape.NoFrame)
        cards_scroll.setMinimumWidth(330)
        self._cards_container = QWidget()
        self._cards_layout = QVBoxLayout(self._cards_container)
        self._cards_layout.setContentsMargins(0, 0, 6, 0)
        self._cards_layout.setSpacing(10)
        self._cards_layout.addStretch(1)
        cards_scroll.setWidget(self._cards_container)
        self._splitter.addWidget(cards_scroll)

        # Right 2/3 pane: Antigravity CLI (`agy`) Co-Pilot panel
        copilot = QFrame()
        copilot.setObjectName("CopilotPanel")
        copilot.setMinimumWidth(460)
        cl = QVBoxLayout(copilot)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(10)

        cp_head = QHBoxLayout()
        self._cp_title = QLabel(tr("gui.copilot_title"))
        self._cp_title.setObjectName("SectionTitle")
        cp_head.addWidget(self._cp_title)
        cp_head.addStretch(1)

        self._agy_badge = StatusPill(
            Severity.GREEN if self._agy_status.available else Severity.YELLOW,
            self._agy_badge_text(),
        )
        cp_head.addWidget(self._agy_badge)
        cl.addLayout(cp_head)

        self._cp_hint = QLabel(tr("gui.copilot_hint"))
        self._cp_hint.setObjectName("MutedLabel")
        self._cp_hint.setWordWrap(True)
        cl.addWidget(self._cp_hint)

        # Gentle, optional Option-A callout shown only when `agy` is installed but not signed in
        self._auth_box = QFrame()
        self._auth_box.setObjectName("AuthNoticeBox")
        abl = QVBoxLayout(self._auth_box)
        abl.setContentsMargins(10, 8, 10, 10)
        abl.setSpacing(6)

        self._auth_title_lbl = QLabel(f"<b>{tr('gui.agy_auth_title')}</b>")
        self._auth_title_lbl.setWordWrap(True)
        abl.addWidget(self._auth_title_lbl)

        self._auth_body_lbl = QLabel(tr("gui.agy_auth_body"))
        self._auth_body_lbl.setWordWrap(True)
        abl.addWidget(self._auth_body_lbl)

        auth_btns = QHBoxLayout()
        self._connect_agy_btn = QPushButton(tr("gui.agy_connect_btn"))
        self._connect_agy_btn.clicked.connect(self._open_agy_login_in_konsole)
        auth_btns.addWidget(self._connect_agy_btn)

        self._recheck_agy_btn = QPushButton(tr("gui.agy_recheck_btn"))
        self._recheck_agy_btn.setFlat(True)
        self._recheck_agy_btn.clicked.connect(lambda: self.check_agy_connection(announce=True))
        auth_btns.addWidget(self._recheck_agy_btn)
        auth_btns.addStretch(1)
        abl.addLayout(auth_btns)

        self._auth_box.setVisible(False)
        cl.addWidget(self._auth_box)

        question_box = QFrame()
        question_box.setObjectName("QuestionBox")
        qbl = QVBoxLayout(question_box)
        qbl.setContentsMargins(10, 8, 10, 10)
        qbl.setSpacing(6)

        self._question_lbl = QLabel(tr("gui.question_label"))
        self._question_lbl.setObjectName("QuestionLabel")
        qbl.addWidget(self._question_lbl)

        self._question_input = QLineEdit()
        self._question_input.setObjectName("QuestionInput")
        self._question_input.setClearButtonEnabled(True)
        self._question_input.setPlaceholderText(tr("gui.question_placeholder"))
        self._question_input.returnPressed.connect(self.start_triage)
        qbl.addWidget(self._question_input)

        cl.addWidget(question_box)

        # Optional on-demand .pacnew diff selector (shown only when .pacnew files exist)
        self._pacnew_row = QWidget()
        pr = QHBoxLayout(self._pacnew_row)
        pr.setContentsMargins(0, 0, 0, 0)
        self._pacnew_lbl = QLabel(tr("gui.pacnew_attach"))
        pr.addWidget(self._pacnew_lbl)
        self._pacnew_combo = QComboBox()
        pr.addWidget(self._pacnew_combo, 1)
        self._pacnew_row.setVisible(False)
        cl.addWidget(self._pacnew_row)

        btn_row = QHBoxLayout()
        self._triage_btn = QPushButton(tr("gui.ask_janitor"))
        self._triage_btn.setEnabled(False)
        self._triage_btn.clicked.connect(self.start_triage)
        btn_row.addWidget(self._triage_btn, 1)

        self._konsole_btn = QPushButton(tr("gui.open_konsole"))
        self._konsole_btn.setEnabled(self._agy_status.available)
        self._konsole_btn.clicked.connect(self._open_in_konsole)
        btn_row.addWidget(self._konsole_btn)
        cl.addLayout(btn_row)

        self._triage_view = QTextBrowser()
        self._triage_view.setOpenExternalLinks(True)
        self._triage_view.setPlaceholderText(tr("gui.triage_placeholder"))
        cl.addWidget(self._triage_view, 1)

        footer_row = QHBoxLayout()
        self._triage_meta = QLabel("")
        self._triage_meta.setObjectName("MutedLabel")
        footer_row.addWidget(self._triage_meta, 1)

        self._copy_btn = QPushButton(tr("gui.copy_json"))
        self._copy_btn.setFlat(True)
        self._copy_btn.clicked.connect(self._copy_compact_json)
        footer_row.addWidget(self._copy_btn)
        cl.addLayout(footer_row)

        self._splitter.addWidget(copilot)
        self._splitter.setStretchFactor(0, 1)
        self._splitter.setStretchFactor(1, 2)
        self._splitter.setSizes([390, 780])
        root.addWidget(self._splitter, 1)

        self.statusBar().showMessage(tr("gui.status_ready"))

    def _apply_initial_split(self) -> None:
        """Enforce exact 1/3 Results Overview (left) and 2/3 Co-Pilot (right) on startup."""
        total = max(self._splitter.width(), self.width() - 28, 900)
        left = max(330, total // 3)
        right = max(460, total - left)
        self._splitter.setSizes([left, right])

    def _agy_badge_text(self) -> str:
        if not self._agy_status.available:
            return tr("gui.agy_missing")
        if self._agy_status.authenticated is False:
            return tr("gui.agy_signin_needed")
        return f"agy v{self._agy_status.version}" if self._agy_status.version else tr("gui.agy_ready")

    def _sync_agy_status_ui(self) -> None:
        if not self._agy_status.available:
            sev = Severity.YELLOW
        elif self._agy_status.authenticated is False:
            sev = Severity.YELLOW
        else:
            sev = Severity.GREEN
        self._agy_badge.set_status(sev, self._agy_badge_text())
        self._auth_box.setVisible(
            self._agy_status.available and self._agy_status.authenticated is False
        )

    def check_agy_connection(self, *, announce: bool = False) -> None:
        """Asynchronously check `agy` sign-in state (0 AI tokens; skipped in Offline mode)."""
        if self._closing or not self._agy_status.available or self._offline_cb.isChecked():
            return
        if self._auth_worker and self._auth_worker.isRunning():
            return
        self._announce_next_auth = announce
        if announce:
            self._recheck_agy_btn.setEnabled(False)
            self.statusBar().showMessage(tr("gui.status_agy_checking"))
        self._auth_worker = AgyAuthWorker(self._agy_status)
        self._auth_worker.auth_checked.connect(self._on_agy_auth_checked)
        self._auth_worker.start()

    def _on_agy_auth_checked(self, status: AgyStatus) -> None:
        if self._closing:
            return
        self._agy_status = status
        self._recheck_agy_btn.setEnabled(True)
        self._sync_agy_status_ui()
        if self._announce_next_auth:
            self._announce_next_auth = False
            if status.authenticated is True:
                self.statusBar().showMessage(tr("gui.status_agy_connected"))
            elif status.authenticated is False:
                self.statusBar().showMessage(tr("gui.status_agy_not_connected"))

    def _prompt_agy_login(self) -> None:
        """Friendly Option-A confirmation before opening Konsole for one-time `agy` sign-in."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(tr("gui.agy_auth_dlg_title"))
        box.setText(tr("gui.agy_auth_dlg_body"))
        connect_btn = box.addButton(tr("gui.agy_connect_btn"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() == connect_btn:
            self._open_agy_login_in_konsole()

    def _open_agy_login_in_konsole(self) -> None:
        if not self._agy_status.available or not self._agy_status.binary_path:
            QMessageBox.information(
                self,
                tr("gui.dlg_agy_missing_title"),
                self._agy_status.install_hint,
            )
            return
        cmd = build_agy_login_konsole_command(agy_binary=self._agy_status.binary_path)
        try:
            self._login_proc = subprocess.Popen(cmd, start_new_session=True)
        except OSError:
            QMessageBox.warning(self, tr("gui.agy_auth_dlg_title"), "`konsole` could not be launched.")
            return
        self._login_poll_timer.start()
        self.statusBar().showMessage(tr("gui.status_agy_login_opened"))

    def _poll_login_proc(self) -> None:
        if self._closing or self._login_proc is None:
            self._login_poll_timer.stop()
            return
        if self._login_proc.poll() is not None:
            self._login_poll_timer.stop()
            self._login_proc = None
            self.check_agy_connection(announce=True)

    # ------------------------------------------------------------------
    # Live Language Switching (Auto / English / Deutsch)
    # ------------------------------------------------------------------
    def _sync_language_selector(self) -> None:
        self._lang_combo.blockSignals(True)
        idx = self._lang_combo.findData(self._config.language)
        self._lang_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._lang_combo.blockSignals(False)

    def _on_language_changed(self, _index: int) -> None:
        pref = str(self._lang_combo.currentData())
        set_language(pref)
        self._config.language = pref
        save_config(self._config)
        self._retranslate_ui()

    def _retranslate_ui(self) -> None:
        """Refresh all UI labels, cards, and triage view immediately on language change."""
        self._lang_lbl.setText(tr("gui.lang_label"))
        self._lang_combo.setItemText(0, tr("gui.lang_auto"))

        self._watcher_lbl.setText(tr("gui.watcher_label"))
        self._watcher_combo.setToolTip(tr("gui.watcher_tooltip"))
        self._watcher_combo.setItemText(0, tr("gui.watcher_off"))
        self._watcher_combo.setItemText(1, tr("gui.watcher_daily"))
        self._watcher_combo.setItemText(2, tr("gui.watcher_weekly"))

        self._offline_cb.setText(tr("gui.offline"))
        self._offline_cb.setToolTip(tr("gui.offline_tooltip"))
        self._scan_btn.setText(tr("gui.scan_now"))
        self._apps_btn.setText(tr("gui.apps_btn"))
        self._apps_btn.setToolTip(tr("gui.apps_tooltip"))
        self._update_fixes_button()

        self._cp_title.setText(tr("gui.copilot_title"))
        self._sync_agy_status_ui()
        self._auth_title_lbl.setText(f"<b>{tr('gui.agy_auth_title')}</b>")
        self._auth_body_lbl.setText(tr("gui.agy_auth_body"))
        self._connect_agy_btn.setText(tr("gui.agy_connect_btn"))
        self._recheck_agy_btn.setText(tr("gui.agy_recheck_btn"))
        self._cp_hint.setText(tr("gui.copilot_hint"))
        self._question_lbl.setText(tr("gui.question_label"))
        self._question_input.setPlaceholderText(tr("gui.question_placeholder"))
        self._pacnew_lbl.setText(tr("gui.pacnew_attach"))
        if self._pacnew_combo.count() > 0:
            self._pacnew_combo.setItemText(0, tr("gui.none"))
        if not (self._triage_worker and self._triage_worker.isRunning()):
            self._triage_btn.setText(tr("gui.ask_janitor"))
        self._konsole_btn.setText(tr("gui.open_konsole"))
        self._triage_view.setPlaceholderText(tr("gui.triage_placeholder"))
        self._copy_btn.setText(tr("gui.copy_json"))

        if self._report:
            self._render_report(self._report)
        else:
            self._subtitle_lbl.setText(tr("gui.subtitle_initial"))

        if self._triage and self._triage.ok:
            self._render_triage(self._triage)

        self.statusBar().showMessage(tr("gui.status_ready"))

    # ------------------------------------------------------------------
    # Layer 1 Scanning
    # ------------------------------------------------------------------
    def start_scan(self) -> None:
        if self._closing or (self._scan_worker and self._scan_worker.isRunning()):
            return
        self._scan_btn.setEnabled(False)
        self._triage_btn.setEnabled(False)
        self._overall_pill.set_status(Severity.GREEN, tr("sev.scanning"))
        self.statusBar().showMessage(tr("gui.status_scanning"))

        self._scan_worker = ScanWorker(offline=self._offline_cb.isChecked(), config=self._config)
        self._scan_worker.scan_finished.connect(self._on_scan_finished)
        self._scan_worker.scan_failed.connect(self._on_scan_failed)
        self._scan_worker.start()

    def _render_report(self, report: HealthReport) -> None:
        counts = report.counts()
        self._overall_pill.set_status(report.overall_severity)
        self._subtitle_lbl.setText(
            tr(
                "gui.subtitle_report",
                hostname=report.hostname,
                kernel=report.kernel,
                green=counts["green"],
                yellow=counts["yellow"],
                red=counts["red"],
                ms=report.scan_duration_ms,
            )
        )

        self._expanded_row = None
        while self._cards_layout.count():
            item = self._cards_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        for cat in report.categories:
            card = HealthCard(cat)
            card.row_clicked.connect(self._on_check_row_clicked)
            card.manage_ignores_requested.connect(self._open_journal_ignore_dialog)
            self._cards_layout.addWidget(card)
        self._cards_layout.addStretch(1)

    def _open_journal_ignore_dialog(self) -> None:
        active_errors: list[dict[str, object]] = []
        if self._report:
            for chk in self._report.all_checks():
                if chk.id == "system.journal_errors":
                    raw = chk.details.get("top_errors", [])
                    if isinstance(raw, list):
                        active_errors = [x for x in raw if isinstance(x, dict)]
                    break

        dlg = JournalIgnoreDialog(
            active_errors=active_errors,
            current_patterns=self._config.journal_ignore_patterns,
            hostname=self._report.hostname if self._report else "",
            kernel=self._report.kernel if self._report else "",
            parent=self,
        )
        if dlg.exec() != JournalIgnoreDialog.DialogCode.Accepted:
            return

        if dlg.patterns != self._config.journal_ignore_patterns:
            self._config.journal_ignore_patterns = dlg.patterns
            save_config(self._config)
            self.statusBar().showMessage(
                tr("ign.status_updated", count=len(self._config.journal_ignore_patterns))
            )
            self.start_scan()

    def _on_check_row_clicked(self, row: CheckRowWidget) -> None:
        """Accordion toggle: clicking an open entry closes it; clicking another switches cleanly."""
        if self._expanded_row is row:
            row.set_expanded(False)
            self._expanded_row = None
            return

        if self._expanded_row is not None:
            self._expanded_row.set_expanded(False)
        row.set_expanded(True)
        self._expanded_row = row

    def _on_scan_finished(self, report: HealthReport) -> None:
        if self._closing:
            return
        self._report = report
        self._scan_btn.setEnabled(True)
        self._triage_btn.setEnabled(self._agy_status.available)
        self._render_report(report)

        # Populate optional .pacnew selector if any exist
        pacnew_files: list[str] = []
        for chk in report.all_checks():
            if chk.id == "arch.pacnew":
                pacnew_files = list(chk.details.get("pacnew", []))
                break
        self._pacnew_combo.clear()
        if pacnew_files:
            self._pacnew_combo.addItem(tr("gui.none"), "")
            for p in pacnew_files:
                self._pacnew_combo.addItem(p, p)
            self._pacnew_row.setVisible(True)
        else:
            self._pacnew_row.setVisible(False)

        self._update_fixes_button()
        self.statusBar().showMessage(
            tr("gui.status_scan_done", ms=report.scan_duration_ms, ts=report.timestamp)
        )

    def _on_scan_failed(self, err: str) -> None:
        if self._closing:
            return
        self._scan_btn.setEnabled(True)
        self._overall_pill.set_status(Severity.RED, tr("sev.error"))
        self.statusBar().showMessage(tr("gui.status_scan_failed", err=err))
        QMessageBox.warning(
            self,
            tr("gui.dlg_scan_err_title"),
            tr("gui.dlg_scan_err_body", err=err),
        )

    # ------------------------------------------------------------------
    # Layer 2 Antigravity CLI (`agy`) Triage & Konsole Handoff
    # ------------------------------------------------------------------
    def start_triage(self) -> None:
        if self._closing or not self._report:
            return
        if self._triage_worker and self._triage_worker.isRunning():
            return

        if not self._agy_status.available:
            QMessageBox.information(
                self,
                tr("gui.dlg_agy_missing_title"),
                self._agy_status.install_hint,
            )
            return

        if self._agy_status.authenticated is False:
            self._prompt_agy_login()
            return

        extra_ctx: str | None = None
        selected_pacnew = self._pacnew_combo.currentData() if self._pacnew_row.isVisible() else ""
        if selected_pacnew:
            extra_ctx = collect_pacnew_diff(str(selected_pacnew))

        self._triage_btn.setEnabled(False)
        self._triage_btn.setText(tr("gui.asking_agy"))
        self._triage_meta.setText(tr("gui.triage_running_meta"))
        self.statusBar().showMessage(tr("gui.status_triage_start"))

        self._triage_worker = TriageWorker(
            self._report,
            config=self._config,
            extra_context=extra_ctx,
            user_question=self._question_input.text().strip() or None,
        )
        self._triage_worker.triage_finished.connect(self._on_triage_finished)
        self._triage_worker.triage_failed.connect(self._on_triage_failed)
        self._triage_worker.start()

    def _render_triage(self, result: TriageResult) -> None:
        html_parts = [
            f"<h3>{html.escape(result.headline)}</h3>",
            f"<p>{html.escape(result.overall_assessment)}</p>",
        ]
        if result.findings:
            html_parts.append(f"<h4>{html.escape(tr('gui.triage_findings_heading'))}</h4><ul>")
            for f in result.findings:
                sev_lbl = tr_severity(f.severity.value)
                html_parts.append(
                    f"<li><b>[{html.escape(sev_lbl)}] {html.escape(f.check_id)}:</b> "
                    f"{html.escape(f.explanation)}"
                    f"<br/><i>{html.escape(tr('gui.triage_recommendation'))}</i> "
                    f"{html.escape(f.recommendation)}</li>"
                )
            html_parts.append("</ul>")

        if result.proposed_fixes:
            html_parts.append(f"<h4>{html.escape(tr('gui.triage_fixes_heading'))}</h4><ul>")
            for fix in result.proposed_fixes:
                snap = tr("gui.triage_snapper_tag") if fix.requires_snapper_checkpoint else ""
                cmds = "; ".join(fix.commands)
                html_parts.append(
                    f"<li><b>{html.escape(fix.title)}</b>{html.escape(snap)}"
                    f"<br/><code>{html.escape(cmds)}</code></li>"
                )
            html_parts.append("</ul>")

        self._triage_view.setHtml("\n".join(html_parts))

        meta = []
        if result.duration_seconds is not None:
            meta.append(f"{result.duration_seconds:.1f}s")
        if result.usage.get("total_tokens") is not None:
            meta.append(tr("gui.tokens", count=result.usage["total_tokens"]))
        if result.conversation_id:
            meta.append(tr("gui.triage_konsole_ready"))
        self._triage_meta.setText(" · ".join(meta))

    def _on_triage_finished(self, result: TriageResult) -> None:
        if self._closing:
            return
        self._triage = result
        self._triage_btn.setEnabled(True)
        self._triage_btn.setText(tr("gui.ask_janitor"))

        if not result.ok:
            if result.auth_required:
                self._agy_status.authenticated = False
                self._sync_agy_status_ui()
                self._triage_meta.setText(tr("gui.agy_signin_needed"))
                self.statusBar().showMessage(tr("gui.status_agy_not_connected"))
                self._prompt_agy_login()
                return
            self._triage_view.setPlainText(tr("cli.triage_failed", err=result.error))
            self._triage_meta.setText(tr("gui.triage_failed_meta"))
            self.statusBar().showMessage(tr("gui.status_triage_err", err=result.error))
            return

        if self._agy_status.authenticated is not True:
            self._agy_status.authenticated = True
            self._sync_agy_status_ui()

        self._render_triage(result)
        self._update_fixes_button()
        self.statusBar().showMessage(tr("gui.status_triage_done"))

    def _on_triage_failed(self, err: str) -> None:
        if self._closing:
            return
        self._triage_btn.setEnabled(True)
        self._triage_btn.setText(tr("gui.ask_janitor"))
        self._triage_view.setPlainText(tr("cli.triage_failed", err=err))
        self.statusBar().showMessage(tr("gui.status_triage_err", err=err))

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
            QMessageBox.warning(self, tr("gui.open_konsole"), msg)

    def _copy_compact_json(self) -> None:
        if not self._report:
            return
        QApplication.clipboard().setText(self._report.to_compact_json())
        self.statusBar().showMessage(tr("gui.status_copied_json"))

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
        self._fixes_btn.setText(tr("gui.review_fixes", count=len(actions)))
        self._fixes_btn.setEnabled(bool(actions))

    def _open_installed_apps_dialog(self) -> None:
        dlg = InstalledAppsDialog(
            snapper_config=self._config.snapper_config,
            parent=self,
        )
        dlg.exec()
        if dlg.uninstalls_launched:
            self.statusBar().showMessage(tr("apps.status_rescan"))
            self.start_scan()

    def _open_remediation_dialog(self) -> None:
        if self._closing or (self._exec_worker and self._exec_worker.isRunning()):
            return
        actions = self._combined_remediations()
        dlg = RemediationDialog(
            actions,
            snapper_config=self._config.snapper_config,
            parent=self,
        )
        if dlg.exec() != RemediationDialog.DialogCode.Accepted or not dlg.execution_plan:
            return

        self._fixes_btn.setEnabled(False)
        self.statusBar().showMessage(tr("gui.status_exec_launching"))
        self._exec_worker = ExecutionWorker(dlg.execution_plan, prefer_konsole=dlg.prefer_konsole)
        self._exec_worker.exec_finished.connect(self._on_exec_finished)
        self._exec_worker.start()

    def _on_exec_finished(self, res: ExecutionResult) -> None:
        if self._closing:
            return
        self._update_fixes_button()
        if res.launched_in_konsole:
            self.statusBar().showMessage(tr("gui.status_exec_konsole"))
            return
        if res.ok:
            self.statusBar().showMessage(tr("gui.status_exec_done"))
            self.start_scan()
        else:
            QMessageBox.warning(
                self,
                tr("gui.dlg_exec_err_title"),
                res.stderr or f"Exit code {res.returncode}.",
            )
            self.statusBar().showMessage(tr("gui.status_exec_err"))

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
            QMessageBox.warning(self, tr("gui.dlg_watcher_title"), msg)
            self._sync_watcher_selector()

    # ------------------------------------------------------------------
    # Clean QThread / QProcess Shutdown Hardening
    # ------------------------------------------------------------------
    def closeEvent(self, event: QCloseEvent) -> None:
        """Stop startup timers and wait cleanly for any running background QThreads."""
        self._closing = True
        for timer in (
            self._split_timer,
            self._init_scan_timer,
            self._init_auth_timer,
            self._login_poll_timer,
        ):
            timer.stop()

        # Leave any detached Konsole login window undisturbed in its own session
        self._login_proc = None

        # Cancel in-flight read-only subprocesses (including ThreadPoolExecutor scans)
        # so all background QThread workers finish cleanly before window teardown.
        for attr in ("_scan_worker", "_auth_worker", "_triage_worker"):
            worker = getattr(self, attr)
            setattr(self, attr, None)
            stop_worker(worker, timeout_ms=3000, cancel_readonly=True, cancel_all_readonly=True)

        exec_worker = self._exec_worker
        self._exec_worker = None
        stop_worker(exec_worker, timeout_ms=3000, cancel_readonly=False)

        super().closeEvent(event)
