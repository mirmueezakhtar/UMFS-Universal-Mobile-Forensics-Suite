"""Main window: sidebar navigation, top bar with active case, page stack, inactivity lock."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel,
                               QMainWindow, QMessageBox, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout,
                               QWidget)

from backend.core.config import APP_FULL_NAME, APP_NAME, APP_VERSION
from backend.security.auth import visible_cases_query
from desktop.pages.acquisition import AcquisitionCenterPage
from desktop.pages.admin import AuditLogPage, IntegrityPage, ReportsPage, SettingsPage
from desktop.pages.analysis import DeletedEvidencePage, MetadataPage, SearchPage, TimelinePage
from desktop.pages.app_artifacts import AppArtifactsPage
from desktop.pages.cases import CaseManagementPage, NewInvestigationPage
from desktop.pages.dashboard import DashboardPage
from desktop.pages.devices import DeviceManagerPage
from desktop.pages.evidence import (ApplicationEvidencePage, DocumentsPage, EvidenceExplorerPage, PhotosVideosPage)
from desktop.pages.records import CallsPage, ContactsPage, MessagesPage
from desktop.ui import theme
from desktop.ui.context import AppContext
from desktop.ui.login import UnlockDialog
from desktop.ui.workers import DeviceMonitor

# (section, key, label, icon, page class)
NAV = [
    ("INVESTIGATION", "dashboard", "Dashboard", "dashboard", DashboardPage),
    (None, "new", "New Investigation", "new", NewInvestigationPage),
    (None, "cases", "Case Management", "cases", CaseManagementPage),
    ("ACQUISITION", "devices", "Device Manager", "device", DeviceManagerPage),
    (None, "acquisition", "Acquisition Center", "acquire", AcquisitionCenterPage),
    ("EVIDENCE", "explorer", "Evidence Explorer", "explorer", EvidenceExplorerPage),
    (None, "contacts", "Contacts", "contacts", ContactsPage),
    (None, "messages", "Messages", "messages", MessagesPage),
    (None, "calls", "Call History", "calls", CallsPage),
    (None, "photos", "Photos & Videos", "photos", PhotosVideosPage),
    (None, "documents", "Documents", "documents", DocumentsPage),
    (None, "apps", "Application Evidence", "apps", ApplicationEvidencePage),
    (None, "artifacts", "App Artifacts", "messages", AppArtifactsPage),
    ("ANALYSIS", "deleted", "Deleted Evidence", "deleted", DeletedEvidencePage),
    (None, "timeline", "Timeline Analysis", "timeline", TimelinePage),
    (None, "metadata", "File Metadata", "metadata", MetadataPage),
    (None, "search", "Search & Investigation", "search", SearchPage),
    ("ASSURANCE", "integrity", "Evidence Integrity", "integrity", IntegrityPage),
    (None, "reports", "Forensic Reports", "reports", ReportsPage),
    (None, "audit", "Audit Logs", "audit", AuditLogPage),
    (None, "settings", "Settings", "settings", SettingsPage),
]


class _ActivityFilter(QObject):
    def __init__(self, on_activity):
        super().__init__()
        self.on_activity = on_activity

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.MouseButtonPress, QEvent.KeyPress, QEvent.Wheel):
            self.on_activity()
        return False


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(f"{APP_NAME} — {APP_FULL_NAME}")
        self.resize(1480, 900)
        self.setMinimumSize(1180, 720)
        root = QWidget()
        root.setObjectName("root")
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.addWidget(self._sidebar())
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        right.addWidget(self._topbar())
        self.stack = QStackedWidget()
        right.addWidget(self.stack, 1)
        h.addLayout(right, 1)
        self.setCentralWidget(root)

        self.pages = {}
        for _sec, key, _label, _icon, cls in NAV:
            page = cls(ctx)
            self.pages[key] = page
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
        self.statusBar().showMessage(f"{APP_FULL_NAME} {APP_VERSION} · offline · signed in as {ctx.user.full_name} "
                                     f"({ctx.user.role.name})")

        ctx.navigate.connect(self.go)
        ctx.show_item.connect(self._show_item)
        ctx.case_changed.connect(self._case_changed)
        ctx.cases_changed.connect(self._fill_cases)
        ctx.data_changed.connect(lambda: self.current_page().refresh())

        self.monitor = DeviceMonitor(ctx.scanner, ctx.db, ctx.settings.device_poll_seconds, self)
        self.monitor.updated.connect(self._devices)
        ctx.monitor = self.monitor
        self.monitor.start()

        self.lock_timer = QTimer(self)
        self.lock_timer.setSingleShot(True)
        self.lock_timer.timeout.connect(self._lock)
        self._activity = _ActivityFilter(self._reset_lock)
        QApplication.instance().installEventFilter(self._activity)
        ctx.settings_updated.connect(self._reset_lock)
        self._reset_lock()

        self._fill_cases()
        self.go("dashboard")

    # ------------------------------------------------------------ layout
    def _sidebar(self) -> QWidget:
        f = QFrame()
        f.setObjectName("sidebar")
        f.setFixedWidth(250)
        lay = QVBoxLayout(f)
        lay.setContentsMargins(0, 18, 0, 12)
        lay.setSpacing(2)
        brand = QHBoxLayout()
        brand.setContentsMargins(18, 0, 18, 10)
        logo = QLabel()
        logo.setPixmap(theme.glyph_icon("integrity", theme.ACCENT, 26).pixmap(30, 30))
        col = QVBoxLayout()
        col.setSpacing(0)
        t = QLabel(APP_NAME)
        t.setObjectName("brand")
        s = QLabel("Mobile Forensics Suite")
        s.setObjectName("brandSub")
        col.addWidget(t)
        col.addWidget(s)
        brand.addWidget(logo)
        brand.addLayout(col)
        brand.addStretch()
        lay.addLayout(brand)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons = {}
        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(1)
        for sec, key, label_, icon, _cls in NAV:
            if sec:
                s = QLabel(sec)
                s.setObjectName("navSection")
                il.addWidget(s)
            b = QPushButton(f"  {label_}".replace("&", "&&"))
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setIcon(theme.glyph_icon(icon, "#B8C2D6", 16))
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.go(k))
            self.nav_group.addButton(b)
            self.nav_buttons[key] = b
            il.addWidget(b)
        il.addStretch()
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(inner)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner.setStyleSheet("background: transparent;")
        lay.addWidget(sc, 1)
        return f

    def _topbar(self) -> QWidget:
        f = QFrame()
        f.setObjectName("topbar")
        f.setFixedHeight(56)
        lay = QHBoxLayout(f)
        lay.setContentsMargins(24, 8, 18, 8)
        lab = QLabel("Active case")
        lab.setObjectName("muted")
        self.case_combo = QComboBox()
        self.case_combo.setMinimumWidth(380)
        self.case_combo.activated.connect(lambda i: self.ctx.set_case(self.case_combo.itemData(i)))
        lay.addWidget(lab)
        lay.addWidget(self.case_combo)
        lay.addStretch()
        self.dev_label = QLabel("Scanning for devices…")
        self.dev_label.setObjectName("muted")
        lay.addWidget(self.dev_label)
        lay.addSpacing(16)
        user = QLabel(f"{self.ctx.user.full_name} · {self.ctx.user.role.name}")
        lay.addWidget(user)
        lock = QPushButton("Lock")
        lock.setIcon(theme.glyph_icon("lock", theme.TEXT, 14))
        lock.clicked.connect(self._lock)
        lay.addWidget(lock)
        return f

    # ------------------------------------------------------------ behaviour
    def current_page(self):
        return self.stack.currentWidget().widget()

    def go(self, key: str) -> None:
        idx = list(self.pages).index(key)
        self.stack.setCurrentIndex(idx)
        self.nav_buttons[key].setChecked(True)
        try:
            self.pages[key].refresh()
        except Exception as exc:  # a page error must never take the application down
            import logging
            logging.getLogger(__name__).exception("Page refresh failed")
            QMessageBox.warning(self, APP_NAME, f"Could not refresh page: {exc}")

    def _show_item(self, item_id: int) -> None:
        self.go("explorer")
        self.pages["explorer"].focus_item(item_id)

    def _fill_cases(self) -> None:
        self.ctx.fresh()
        self.case_combo.clear()
        self.case_combo.addItem("— No active case —", None)
        for c in self.ctx.session.scalars(visible_cases_query(self.ctx.user)):
            self.case_combo.addItem(f"{c.case_number} · {c.title}{'' if c.status == 'open' else ' (' + c.status + ')'}", c.id)
        self.case_combo.setCurrentIndex(max(self.case_combo.findData(self.ctx.case_id), 0))

    def _case_changed(self) -> None:
        self._fill_cases()
        self.ctx.data_changed.emit()

    def _devices(self, devices, warnings) -> None:
        self.ctx.devices = devices
        self.ctx.device_warnings = warnings
        n = len(devices)
        self.dev_label.setText(f"{n} device{'s' if n != 1 else ''} connected" if n else
                               ("No devices · tools missing" if warnings else "No devices connected"))
        self.ctx.devices_changed.emit()

    def _reset_lock(self) -> None:
        self.lock_timer.start(max(1, self.ctx.settings.session_lock_minutes) * 60_000)

    def _lock(self) -> None:
        if not self.isVisible():
            return
        self.lock_timer.stop()
        self.ctx.audit("session.locked")
        self.centralWidget().hide()
        dlg = UnlockDialog(self.ctx.session, self.ctx.user, self)
        if dlg.exec() == QDialog.Accepted:
            self.centralWidget().show()
            self._reset_lock()
        else:
            self.ctx.audit("auth.logout", f"user:{self.ctx.user.username}")
            self._force_close = True
            self.close()

    def closeEvent(self, ev) -> None:
        if self.ctx.busy and not getattr(self, "_force_close", False):
            if QMessageBox.question(self, APP_NAME, "An acquisition is running. Quit anyway? The job will be "
                                    "recorded as interrupted.") != QMessageBox.Yes:
                ev.ignore()
                return
        self.monitor.stop()
        self.monitor.wait(5000)
        self.ctx.audit("app.exit", f"user:{self.ctx.user.username}")
        super().closeEvent(ev)
