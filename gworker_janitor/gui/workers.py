"""Background QThread workers so Layer 1 scans, agy triage, and fixes never block the UI."""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from gworker_janitor.ai.agy_client import AgyStatus, TriageResult, check_agy_auth, run_agy_triage
from gworker_janitor.collectors.apps import InstalledApp, collect_installed_apps
from gworker_janitor.collectors.runner import run_full_scan
from gworker_janitor.core.config import JanitorConfig
from gworker_janitor.core.models import HealthReport
from gworker_janitor.service.executor import ExecutionPlan, ExecutionResult, execute_plan


class ScanWorker(QThread):
    scan_finished = Signal(object)  # HealthReport
    scan_failed = Signal(str)

    def __init__(self, *, offline: bool = False, config: JanitorConfig | None = None) -> None:
        super().__init__()
        self._offline = offline
        self._config = config

    def run(self) -> None:
        try:
            report = run_full_scan(offline=self._offline, config=self._config)
            self.scan_finished.emit(report)
        except Exception as exc:  # noqa: BLE001
            self.scan_failed.emit(str(exc))


class TriageWorker(QThread):
    triage_finished = Signal(object)  # TriageResult
    triage_failed = Signal(str)

    def __init__(
        self,
        report: HealthReport,
        *,
        config: JanitorConfig | None = None,
        extra_context: str | None = None,
        user_question: str | None = None,
    ) -> None:
        super().__init__()
        self._report = report
        self._config = config
        self._extra_context = extra_context
        self._user_question = user_question

    def run(self) -> None:
        try:
            res = run_agy_triage(
                self._report,
                config=self._config,
                extra_context=self._extra_context,
                user_question=self._user_question,
            )
            self.triage_finished.emit(res)
        except Exception as exc:  # noqa: BLE001
            self.triage_failed.emit(str(exc))


class AgyAuthWorker(QThread):
    auth_checked = Signal(object)  # AgyStatus

    def __init__(self, status: AgyStatus) -> None:
        super().__init__()
        self._status = status

    def run(self) -> None:
        updated = check_agy_auth(self._status)
        self.auth_checked.emit(updated)


class AppsDiscoveryWorker(QThread):
    apps_loaded = Signal(object)  # list[InstalledApp]
    apps_failed = Signal(str)

    def run(self) -> None:
        try:
            apps: list[InstalledApp] = collect_installed_apps()
            self.apps_loaded.emit(apps)
        except Exception as exc:  # noqa: BLE001
            self.apps_failed.emit(str(exc))


class ExecutionWorker(QThread):
    exec_finished = Signal(object)  # ExecutionResult

    def __init__(self, plan: ExecutionPlan, *, prefer_konsole: bool = False) -> None:
        super().__init__()
        self._plan = plan
        self._prefer_konsole = prefer_konsole

    def run(self) -> None:
        res = execute_plan(self._plan, confirmed=True, prefer_konsole=self._prefer_konsole)
        self.exec_finished.emit(res)
