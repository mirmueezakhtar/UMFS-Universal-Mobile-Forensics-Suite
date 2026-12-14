from __future__ import annotations

from sqlalchemy import select

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLineEdit, QPlainTextEdit, QSplitter, QTextBrowser, QVBoxLayout)

from backend.core.timeutil import utcnow
from backend.database.models import Authorization, CustodyEvent, Device
from backend.devices.base import STATE_AUTHORIZED, STATE_UNPAIRED, DeviceInfo
from backend.devices.detection import upsert_device
from desktop.components.widgets import BasePage, DataTable, banner, button, card, h2, label
from desktop.ui.workers import TaskWorker

AUTHORITY_TYPES = [("search_warrant", "Search warrant"), ("court_order", "Court order"),
                   ("owner_consent", "Written owner consent"), ("corporate_policy", "Corporate policy / device owner"),
                   ("other", "Other legal authority")]


class AuthorizationDialog(QDialog):
    def __init__(self, info: DeviceInfo, case, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Record legal authorization")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.addWidget(label(f"Case {case.case_number} · {info.display_name} ({info.serial})", "h2"))
        lay.addWidget(label("USB detection is not authorization. Record the legal basis for examining this device. "
                            "This record is included in the report and the audit log.", "muted", wrap=True))
        form = QFormLayout()
        self.type = QComboBox()
        for k, v in AUTHORITY_TYPES:
            self.type.addItem(v, k)
        self.reference = QLineEdit()
        self.reference.setPlaceholderText("Warrant / order / consent form number")
        self.granted_by = QLineEdit()
        self.granted_by.setPlaceholderText("Issuing judge, court, owner name…")
        self.scope = QPlainTextEdit()
        self.scope.setPlaceholderText("Data categories and time range the authority covers")
        self.scope.setMaximumHeight(90)
        self.has_expiry = QCheckBox("Authorization expires on")
        self.expiry = QDateEdit(QDate.currentDate().addDays(30))
        self.expiry.setCalendarPopup(True)
        self.expiry.setEnabled(False)
        self.has_expiry.toggled.connect(self.expiry.setEnabled)
        exp = QHBoxLayout()
        exp.addWidget(self.has_expiry)
        exp.addWidget(self.expiry)
        form.addRow("Authority type", self.type)
        form.addRow("Reference", self.reference)
        form.addRow("Granted by", self.granted_by)
        form.addRow("Scope", self.scope)
        form.addRow("", exp)
        self.confirm = QCheckBox("I confirm this authority covers the examination of this device.")
        lay.addLayout(form)
        lay.addWidget(self.confirm)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.err = label("", "danger")
        lay.addWidget(self.err)

    def _ok(self) -> None:
        if not self.reference.text().strip() or not self.granted_by.text().strip():
            self.err.setText("Reference and 'granted by' are required.")
            return
        if not self.confirm.isChecked():
            self.err.setText("Confirm the scope of the authority.")
            return
        self.accept()


class DeviceManagerPage(BasePage):
    title = "Device Manager"
    subtitle = "USB-connected Android and iOS devices, their authorization state and acquisition capabilities."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.header_actions.addWidget(button("Rescan", self._rescan, icon="refresh"))
        self.notice = banner("", "warn")
        self.notice.hide()
        self.body.addWidget(self.notice)
        split = QSplitter(Qt.Horizontal)
        lc, ll = card()
        ll.addWidget(h2("Connected devices"))
        self.table = DataTable(["Platform", "Device", "OS", "Authorization", "Lock state", "Serial / UDID"],
                               status_column=3)
        self.table.clicked.connect(lambda _: self._show())
        ll.addWidget(self.table, 1)
        self.empty = label("No devices detected. Connect a phone by USB.\nAndroid: enable USB debugging and accept "
                           "the RSA prompt. iPhone: unlock it and tap 'Trust'.", "muted", wrap=True)
        ll.addWidget(self.empty)
        split.addWidget(lc)
        rc, rl = card()
        rl.addWidget(h2("Identification"))
        self.ident = QTextBrowser()
        self.ident.setMaximumHeight(230)
        rl.addWidget(self.ident)
        rl.addWidget(h2("Capability assessment"))
        self.caps = DataTable(["Category", "Capability", "Status", "Reason"], status_column=2)
        rl.addWidget(self.caps, 1)
        row = QHBoxLayout()
        self.b_pair = button("Pair iPhone", self._pair, icon="link")
        self.b_auth = button("Record authorization", self._authorize, True, "check")
        self.b_acq = button("Go to acquisition", lambda: ctx.navigate.emit("acquisition"), icon="acquire")
        row.addWidget(self.b_pair)
        row.addStretch()
        row.addWidget(self.b_auth)
        row.addWidget(self.b_acq)
        rl.addLayout(row)
        rl.addWidget(h2("Authorizations for this device (active case)"))
        self.auths = DataTable(["Type", "Reference", "Granted by", "Recorded", "Expires"])
        self.auths.setMaximumHeight(140)
        rl.addWidget(self.auths)
        split.addWidget(rc)
        split.setSizes([560, 640])
        self.body.addWidget(split, 1)
        ctx.devices_changed.connect(self._populate)
        self._worker = None

    def refresh(self) -> None:
        self._populate()

    def _rescan(self) -> None:
        self.ctx.rescan_devices()

    def _populate(self) -> None:
        keep = self.table.current_payload()
        devs = self.ctx.devices
        self.table.set_rows([[d.platform.upper(), d.display_name, d.os_version, d.state, d.lock_state, d.serial]
                             for d in devs], [d.key for d in devs])
        self.empty.setVisible(not devs)
        warns = self.ctx.device_warnings
        if warns:
            txt = "<br>".join(f"<b>{k}</b>: {v}" for k, v in warns.items())
            self.notice.text_label.setText(txt + "<br>Install the missing tools (see Settings / README) to detect "
                                                 "those devices.")
            self.notice.show()
        else:
            self.notice.hide()
        if keep:
            for r, d in enumerate(devs):
                if d.key == keep:
                    self.table.selectRow(self.table.proxy.mapFromSource(self.table.model_.index(r, 0)).row())
        self._show()

    def _info(self) -> DeviceInfo | None:
        key = self.table.current_payload()
        return next((d for d in self.ctx.devices if d.key == key), None)

    def _db_device(self, info: DeviceInfo) -> Device:
        dev = upsert_device(self.ctx.session, info)
        self.ctx.session.commit()
        return dev

    def _show(self) -> None:
        info = self._info()
        self.b_pair.setVisible(info is not None and info.platform == "ios")
        self.b_pair.setEnabled(info is not None and info.state == STATE_UNPAIRED)
        self.b_auth.setEnabled(info is not None and self.ctx.case_id is not None and self.ctx.can("device.acquire"))
        self.b_acq.setEnabled(info is not None)
        if info is None:
            self.ident.setHtml("<p style='color:#8A96AD'>Select a device.</p>")
            self.caps.set_rows([])
            self.auths.set_rows([])
            return
        rows = [("Platform", info.platform.upper()), ("Manufacturer", info.manufacturer), ("Model", info.model),
                ("OS", info.os_version), ("Serial / UDID", info.serial), ("Connection", info.connection),
                ("Authorization state", info.state), ("Lock state", info.lock_state)]
        rows += list(info.details.items())
        html = "<table cellspacing=4>" + "".join(
            f"<tr><td style='color:#8A96AD;padding-right:14px'>{k}</td><td>{v or '—'}</td></tr>" for k, v in rows) + "</table>"
        if info.error:
            html += f"<p style='color:#E0A32E'>{info.error}</p>"
        self.ident.setHtml(html)
        caps = self.ctx.scanner.assess(info)
        self.caps.set_rows([[c.category, c.name, c.status, c.reason] for c in caps])
        if self.ctx.case_id:
            dev = self.ctx.session.scalar(select(Device).where(Device.platform == info.platform,
                                                               Device.serial == info.serial))
            auths = self.ctx.session.scalars(select(Authorization).where(
                Authorization.case_id == self.ctx.case_id, Authorization.device_id == dev.id)).all() if dev else []
            self.auths.set_rows([[a.authority_type, a.reference, a.granted_by, self.ctx.fmt(a.recorded_at),
                                  self.ctx.fmt(a.valid_until) if a.valid_until else "—"] for a in auths])
        else:
            self.auths.set_rows([])

    def _pair(self) -> None:
        info = self._info()
        if not info:
            return
        self.b_pair.setEnabled(False)
        self.b_pair.setText("Waiting for 'Trust' on device…")
        client = self.ctx.scanner.ios_client

        def task(_progress):
            return client.pair(info.serial)

        self._worker = TaskWorker(task, self)
        self._worker.done.connect(lambda res: self._paired(info, res))
        self._worker.failed.connect(self.error)
        self._worker.start()

    def _paired(self, info, res) -> None:
        self.b_pair.setText("Pair iPhone")
        self.ctx.audit("device.pair_attempt", f"ios:{info.serial}", {"ok": res.ok, "output": (res.text + res.stderr)[:300]})
        if res.ok:
            self.info("Pairing succeeded. The device will now be re-identified.")
        else:
            self.error("Pairing did not complete:\n" + (res.text + res.stderr).strip() +
                       "\n\nUnlock the iPhone, tap 'Trust' and enter the passcode, then try again.")
        self.ctx.rescan_devices()

    def _authorize(self) -> None:
        info = self._info()
        case = self.ctx.case
        if not info or not case:
            return
        dlg = AuthorizationDialog(info, case, self)
        if dlg.exec() != QDialog.Accepted:
            return
        dev = self._db_device(info)
        from datetime import datetime
        valid = None
        if dlg.has_expiry.isChecked():
            d = dlg.expiry.date()
            valid = datetime(d.year(), d.month(), d.day(), 23, 59, 59)
        a = Authorization(case_id=case.id, device_id=dev.id, authority_type=dlg.type.currentData(),
                          reference=dlg.reference.text().strip(), granted_by=dlg.granted_by.text().strip(),
                          scope=dlg.scope.toPlainText().strip(), valid_until=valid, recorded_by_id=self.ctx.user.id,
                          recorded_at=utcnow())
        self.ctx.session.add(a)
        self.ctx.session.add(CustodyEvent(case_id=case.id, event_type="authorization_recorded",
                                          actor_id=self.ctx.user.id,
                                          description=f"{a.authority_type} {a.reference} for {info.display_name} {info.serial}"))
        self.ctx.session.commit()
        self.ctx.audit("authorization.recorded", f"device:{info.platform}:{info.serial}",
                       {"case": case.case_number, "type": a.authority_type, "reference": a.reference})
        self._show()
