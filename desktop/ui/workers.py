"""Background workers keeping the GUI responsive."""
from __future__ import annotations

import logging
import threading
import traceback
from typing import Any, Callable

from PySide6.QtCore import QThread, Signal

from backend.devices.base import STATE_AUTHORIZED, DeviceInfo
from backend.devices.detection import DeviceScanner, record_connection, record_disconnection, store_capabilities
from backend.security.audit import audit

log = logging.getLogger(__name__)


class DeviceMonitor(QThread):
    """Polls adb and libimobiledevice; records connect/disconnect sessions and capability assessments."""
    updated = Signal(list, dict)

    def __init__(self, scanner: DeviceScanner, db, interval: float, parent=None):
        super().__init__(parent)
        self.scanner, self.db, self.interval = scanner, db, interval
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._known: dict[tuple[str, str], str] = {}

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def rescan(self) -> None:
        self._wake.set()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                result = self.scanner.scan()
                self._persist(result.devices)
                self.updated.emit(result.devices, result.warnings)
            except Exception:
                log.exception("Device scan failed")
            self._wake.wait(self.interval)
            self._wake.clear()

    def _persist(self, devices: list[DeviceInfo]) -> None:
        current = {d.key: d for d in devices}
        session = self.db.session()
        try:
            for key, info in current.items():
                if self._known.get(key) != info.state:
                    dev = record_connection(session, info)
                    store_capabilities(session, dev, self.scanner.assess(info))
                    action = "device.connected" if key not in self._known else "device.state_changed"
                    audit(session, None, action, f"{info.platform}:{info.serial}",
                          {"state": info.state, "model": info.model, "os": info.os_version})
            for key in set(self._known) - set(current):
                record_disconnection(session, *key)
                audit(session, None, "device.disconnected", f"{key[0]}:{key[1]}")
            self._known = {k: v.state for k, v in current.items()}
        finally:
            session.close()


class AcquisitionWorker(QThread):
    progress = Signal(int, str)
    finished_job = Signal(int, str)  # job id, status

    def __init__(self, manager, job_id: int, user_id: int, secrets: dict | None = None, parent=None):
        super().__init__(parent)
        self.manager, self.job_id, self.user_id = manager, job_id, user_id
        self._secrets = secrets or {}
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            job = self.manager.run(self.job_id, self.user_id, lambda p, m: self.progress.emit(p, m),
                                   self._cancel.is_set, self._secrets)
            self._secrets = {}
            self.finished_job.emit(self.job_id, job.status)
        except Exception as exc:
            log.exception("Acquisition worker crashed")
            self.progress.emit(-1, f"Fatal error: {exc}")
            self.finished_job.emit(self.job_id, "failed")


class TaskWorker(QThread):
    """Run a function in the background: fn(progress_cb) -> result."""
    progress = Signal(int, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[[Callable[[int, str], None]], Any], parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self) -> None:
        try:
            self.done.emit(self.fn(lambda p, m: self.progress.emit(p, m)))
        except Exception as exc:
            log.exception("Background task failed")
            self.failed.emit(f"{exc}\n\n{traceback.format_exc(limit=4)}")
