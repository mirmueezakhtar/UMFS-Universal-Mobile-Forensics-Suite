"""Shared application state passed to every page."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from backend.core.config import Settings
from backend.core.timeutil import display
from backend.database.models import Case, User
from backend.database.session import Database
from backend.devices.base import DeviceInfo
from backend.devices.detection import DeviceScanner
from backend.evidence.store import EvidenceStore
from backend.security.audit import audit


class AppContext(QObject):
    case_changed = Signal()
    data_changed = Signal()          # evidence / jobs / records changed
    cases_changed = Signal()
    devices_changed = Signal()
    navigate = Signal(str)           # page key
    show_item = Signal(int)          # evidence item id -> Evidence Explorer
    settings_updated = Signal()

    def __init__(self, settings: Settings, db: Database, user: User):
        super().__init__()
        self.settings = settings
        self.db = db
        self.session = db.session()  # GUI-thread session; workers open their own
        self.user: User = self.session.merge(user)
        self.store = EvidenceStore(settings.evidence_dir())
        self.scanner = DeviceScanner(settings)
        self.case_id: int | None = None
        self.devices: list[DeviceInfo] = []
        self.device_warnings: dict[str, str] = {}
        self.busy = False  # an acquisition is running
        self.monitor = None  # DeviceMonitor, set by the main window

    # ------------------------------------------------------------ helpers
    @property
    def case(self) -> Case | None:
        return self.session.get(Case, self.case_id) if self.case_id else None

    def set_case(self, case_id: int | None) -> None:
        if case_id != self.case_id:
            self.case_id = case_id
            if case_id:
                c = self.case
                audit(self.session, self.user, "case.opened", f"case:{c.case_number}")
            self.case_changed.emit()

    def fmt(self, dt) -> str:
        return display(dt, self.settings.display_timezone)

    def can(self, perm: str) -> bool:
        return self.user.has(perm)

    def audit(self, action: str, target: str = "", details="") -> None:
        audit(self.session, self.user, action, target, details)

    def fresh(self) -> None:
        """Drop cached ORM state so pages see writes made by worker threads."""
        self.session.expire_all()

    def rescan_devices(self) -> None:
        if self.monitor is not None:
            self.monitor.rescan()

    def settings_changed(self) -> None:
        if self.monitor is not None:
            self.monitor.interval = self.settings.device_poll_seconds
        self.settings_updated.emit()
