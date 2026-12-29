"""Background QThread workers so Layer 1 scans, agy triage, and fixes never block the UI."""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QThread, Signal

from gworker_janitor.ai.agy_client import AgyStatus, TriageResult, check_agy_auth, run_agy_triage
from gworker_janitor.collectors.apps import InstalledApp, collect_installed_apps
from gworker_janitor.collectors.runner import run_full_scan
from gworker_janitor.core.command import cancel_active_readonly_commands
from gworker_janitor.core.config import JanitorConfig
from gworker_janitor.core.models import HealthReport
from gworker_janitor.service.executor import ExecutionPlan, ExecutionResult, execute_plan

# Fallback registry keeping any still-finishing detached worker alive until `finished`
# so Qt never destroys a running QThread (`SIGABRT`).
_DETACHED_WORKERS: set[QThread] = set()


class BaseWorker(QThread):
    """QThread base class with thread-ID tracking and safe interruption support."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._py_thread_id: int | None = None

    @property
    def py_thread_id(self) -> int | None:
        return self._py_thread_id

    def _begin_run(self) -> None:
        self._py_thread_id = threading.get_ident()


def stop_worker(
    worker: QThread | None,
    *,
    timeout_ms: int = 3000,
    cancel_readonly: bool = True,
    cancel_all_readonly: bool = False,
) -> None:
    """Gracefully stop a QThread worker without risking Qt's running-thread SIGABRT.

    1. Requests interruption and terminates any in-flight read-only subprocesses so
       blocking calls unblock immediately.
    2. Waits up to `timeout_ms` for a clean natural exit (never calling unsafe
       `QThread.terminate()` on a Python thread).
    3. If the thread is somehow still running past `timeout_ms`, detaches it into a
       module-level registry until `finished` fires so Python/Qt never destroys the
       QThread wrapper prematurely.
    """
    if worker is None:
        return
    try:
        running = worker.isRunning()
    except RuntimeError:
        return

    if not running:
        return

    worker.requestInterruption()
    if cancel_all_readonly:
        cancel_active_readonly_commands(None)
    elif cancel_readonly and isinstance(worker, BaseWorker) and worker.py_thread_id is not None:
        cancel_active_readonly_commands(worker.py_thread_id)

    worker.quit()
    if worker.wait(timeout_ms):
        return

    # Belt-and-suspenders fallback: keep alive until natural completion
    try:
        worker.setParent(None)
        _DETACHED_WORKERS.add(worker)
        worker.finished.connect(lambda w=worker: _DETACHED_WORKERS.discard(w))
    except RuntimeError:
        _DETACHED_WORKERS.discard(worker)


def wait_for_detached_workers(timeout_ms: int = 3000) -> None:
    """Wait briefly for any detached background workers on application exit."""
    if not _DETACHED_WORKERS:
        return
    cancel_active_readonly_commands(None)
    for worker in list(_DETACHED_WORKERS):
        try:
            if worker.isRunning():
                worker.requestInterruption()
                worker.quit()
                worker.wait(timeout_ms)
        except RuntimeError:
            pass
        _DETACHED_WORKERS.discard(worker)


class ScanWorker(BaseWorker):
    scan_finished = Signal(object)  # HealthReport
    scan_failed = Signal(str)

    def __init__(
        self,
        *,
        offline: bool = False,
        config: JanitorConfig | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._offline = offline
        self._config = config

    def run(self) -> None:
        self._begin_run()
        try:
            report = run_full_scan(offline=self._offline, config=self._config)
            if not self.isInterruptionRequested():
                self.scan_finished.emit(report)
        except Exception as exc:  # noqa: BLE001
            if not self.isInterruptionRequested():
                self.scan_failed.emit(str(exc))


class TriageWorker(BaseWorker):
    triage_finished = Signal(object)  # TriageResult
    triage_failed = Signal(str)

    def __init__(
        self,
        report: HealthReport,
        *,
        config: JanitorConfig | None = None,
        extra_context: str | None = None,
        user_question: str | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._report = report
        self._config = config
        self._extra_context = extra_context
        self._user_question = user_question

    def run(self) -> None:
        self._begin_run()
        try:
            res = run_agy_triage(
                self._report,
                config=self._config,
                extra_context=self._extra_context,
                user_question=self._user_question,
            )
            if not self.isInterruptionRequested():
                self.triage_finished.emit(res)
        except Exception as exc:  # noqa: BLE001
            if not self.isInterruptionRequested():
                self.triage_failed.emit(str(exc))


class AgyAuthWorker(BaseWorker):
    auth_checked = Signal(object)  # AgyStatus

    def __init__(self, status: AgyStatus, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._status = status

    def run(self) -> None:
        self._begin_run()
        updated = check_agy_auth(self._status)
        if not self.isInterruptionRequested():
            self.auth_checked.emit(updated)


class AppsDiscoveryWorker(BaseWorker):
    apps_loaded = Signal(object)  # list[InstalledApp]
    apps_failed = Signal(str)

    def run(self) -> None:
        self._begin_run()
        try:
            apps: list[InstalledApp] = collect_installed_apps()
            if not self.isInterruptionRequested():
                self.apps_loaded.emit(apps)
        except Exception as exc:  # noqa: BLE001
            if not self.isInterruptionRequested():
                self.apps_failed.emit(str(exc))


class ExecutionWorker(BaseWorker):
    exec_finished = Signal(object)  # ExecutionResult

    def __init__(
        self,
        plan: ExecutionPlan,
        *,
        prefer_konsole: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._plan = plan
        self._prefer_konsole = prefer_konsole

    def run(self) -> None:
        self._begin_run()
        res = execute_plan(self._plan, confirmed=True, prefer_konsole=self._prefer_konsole)
        if not self.isInterruptionRequested():
            self.exec_finished.emit(res)
