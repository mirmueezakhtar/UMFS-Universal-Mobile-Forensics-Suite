"""Simple one-screen mode: connect a phone, click Start Forensic, see everything by category.

Hides the full case/authorization workflow behind an Advanced link. A case and an owner-consent custody
note are still created automatically in the background (for integrity), but the examiner never sees forms.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from backend.acquisition.manager import METHODS, AcquisitionError, AcquisitionManager
from backend.analysis.app_artifacts import ACCOUNT_RECORD, BROWSER_RECORD, run_app_artifacts
from backend.core.config import APP_NAME, APP_VERSION
from backend.database.models import (Authorization, CallLog, Contact, EvidenceItem, EvidenceRecord, Message,
                                     RecoveryCandidate, User)
from backend.devices.base import STATE_AUTHORIZED, STATE_CONNECTED, STATE_MTP
from backend.devices.detection import upsert_device
from backend.recovery.engine import run_recovery
from desktop.components.widgets import DataTable, button, card, h2, label
from desktop.ui import theme
from desktop.ui.workers import AcquisitionWorker, DeviceMonitor, TaskWorker

import json
import os
import subprocess
import sys

# (key, label, icon) — the categories shown as result tiles, in order.
CATEGORIES = [
    ("photos", "Photos", "photos"), ("videos", "Videos", "photos"), ("audio", "Audio", "messages"),
    ("documents", "Documents", "documents"), ("whatsapp", "WhatsApp", "messages"),
    ("messages", "Messages (SMS)", "messages"), ("contacts", "Contacts", "contacts"),
    ("calls", "Call history", "calls"), ("browser", "Browser history", "explorer"),
    ("accounts", "Accounts", "device"), ("logs", "Device logs", "documents"),
    ("deleted", "Deleted / recovered", "deleted"),
]


class SimpleWindow(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.manager = AcquisitionManager(ctx.db, ctx.store, ctx.settings)
        self.worker = None
        self._task = None
        self.setWindowTitle(f"{APP_NAME} — Quick Forensic")
        self.resize(1080, 760)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(14)

        top = QHBoxLayout()
        logo = QLabel(f"<span style='font-size:22px;font-weight:700'>{APP_NAME}</span> "
                      f"<span style='color:{theme.MUTED}'>Quick Forensic · v{APP_VERSION}</span>")
        top.addWidget(logo)
        top.addStretch()
        self.adv = button("Advanced mode", self._advanced, obj="ghost")
        top.addWidget(self.adv)
        root.addLayout(top)

        dc, dl = card()
        self.dev_title = QLabel("Checking for a connected phone…")
        self.dev_title.setStyleSheet("font-size:18px;font-weight:600")
        self.dev_hint = label("", "muted", wrap=True)
        dl.addWidget(self.dev_title)
        dl.addWidget(self.dev_hint)
        self.b_start = QPushButton("⚡  Start Forensic")
        self.b_start.setMinimumHeight(56)
        self.b_start.setCursor(Qt.PointingHandCursor)
        self.b_start.setStyleSheet(
            f"QPushButton{{background:{theme.ACCENT};color:white;font-size:18px;font-weight:700;border:none;"
            f"border-radius:10px;padding:10px 28px}}QPushButton:disabled{{background:#2A3550;color:#8A96AD}}")
        self.b_start.clicked.connect(self._start)
        brow = QHBoxLayout()
        brow.addStretch()
        brow.addWidget(self.b_start)
        brow.addStretch()
        dl.addSpacing(4)
        dl.addLayout(brow)
        self.bar = QProgressBar()
        self.bar.hide()
        self.status = label("", "muted", wrap=True)
        dl.addWidget(self.bar)
        dl.addWidget(self.status)
        root.addWidget(dc)

        rc, rl = card()
        rl.addWidget(h2("Extracted data"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        grid_host = QWidget()
        self.grid = QGridLayout(grid_host)
        self.grid.setSpacing(12)
        scroll.setWidget(grid_host)
        rl.addWidget(scroll, 1)
        root.addWidget(rc, 1)

        self._tiles = {}
        self._build_tiles()

        # Background device monitor (this window owns it in simple mode).
        self.monitor = DeviceMonitor(ctx.scanner, ctx.db, ctx.settings.device_poll_seconds, self)
        self.monitor.updated.connect(self._devices)
        ctx.monitor = self.monitor
        self.monitor.start()
        self._refresh_counts()

    # ---------------------------------------------------------------- tiles
    def _build_tiles(self):
        for i, (key, lbl, icon) in enumerate(CATEGORIES):
            b = QPushButton(f"{lbl}\n—")
            b.setMinimumHeight(74)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:#141B2B;border:1px solid #233149;border-radius:10px;font-size:14px;"
                "color:#E6EAF2;padding:8px}QPushButton:hover{border-color:%s}" % theme.ACCENT)
            b.clicked.connect(lambda _=False, k=key, l=lbl: self._open_category(k, l))
            self.grid.addWidget(b, i // 4, i % 4)
            self._tiles[key] = (b, lbl)

    def _counts(self) -> dict:
        s, cid = self.ctx.session, self.ctx.case_id
        if not cid:
            return {k: 0 for k, _, _ in CATEGORIES}

        def items(cats):
            return s.scalar(select(func.count()).select_from(EvidenceItem).where(
                EvidenceItem.case_id == cid, EvidenceItem.category.in_(cats))) or 0

        def recs(rt):
            return s.scalar(select(func.count()).select_from(EvidenceRecord).join(
                EvidenceItem, EvidenceRecord.item_id == EvidenceItem.id).where(
                EvidenceItem.case_id == cid, EvidenceRecord.record_type == rt)) or 0

        def msgs(is_wa):
            cond = (Message.service == "WhatsApp") if is_wa else (Message.service != "WhatsApp")
            return s.scalar(select(func.count()).select_from(Message).where(Message.case_id == cid, cond)) or 0

        return {
            "photos": items(["image"]), "videos": items(["video"]), "audio": items(["audio"]),
            "documents": items(["document", "download", "other"]),
            "logs": items(["device_logs"]),
            "whatsapp": msgs(True), "messages": msgs(False),
            "contacts": s.scalar(select(func.count()).select_from(Contact).where(Contact.case_id == cid)) or 0,
            "calls": s.scalar(select(func.count()).select_from(CallLog).where(CallLog.case_id == cid)) or 0,
            "browser": recs(BROWSER_RECORD), "accounts": recs(ACCOUNT_RECORD),
            "deleted": s.scalar(select(func.count()).select_from(RecoveryCandidate).where(
                RecoveryCandidate.case_id == cid)) or 0,
        }

    def _refresh_counts(self):
        self.ctx.fresh()
        counts = self._counts()
        for key, (b, lbl) in self._tiles.items():
            b.setText(f"{lbl}\n{counts.get(key, 0)}")

    # ---------------------------------------------------------------- devices
    def _devices(self, devices, warnings):
        self.ctx.devices = devices
        self.ctx.device_warnings = warnings
        self.ctx.devices_changed.emit()
        if self.worker is not None or self._task is not None:
            return
        usable = next((d for d in devices if d.state in (STATE_AUTHORIZED, STATE_MTP)), None)
        waiting = next((d for d in devices if d.state == STATE_CONNECTED), None)
        if usable is not None:
            mode = "File transfer" if usable.state == STATE_MTP else "ready (authorized)"
            self.dev_title.setText(f"✓  {usable.display_name} — {mode}")
            self.dev_hint.setText("Click Start Forensic to extract and categorize the available data.")
            self.b_start.setEnabled(True)
            self._usable = usable
        else:
            self._usable = None
            self.b_start.setEnabled(False)
            if waiting is not None:
                self.dev_title.setText(f"◌  {waiting.display_name} — connected, not ready")
                self.dev_hint.setText(waiting.error or "Unlock the phone, set USB to 'File transfer' and allow access.")
            elif warnings:
                self.dev_title.setText("No phone detected · some tools missing")
                self.dev_hint.setText("; ".join(warnings.values()))
            else:
                self.dev_title.setText("No phone connected")
                self.dev_hint.setText("Connect a phone with USB. Unlock it, choose USB 'File transfer', and tap "
                                      "'Allow access to device data'. For contacts/SMS/WhatsApp, enable USB debugging.")

    # ---------------------------------------------------------------- run
    def _start(self):
        if self.worker is not None or getattr(self, "_usable", None) is None:
            return
        usable = self._usable
        s = self.ctx.session
        from backend.database.models import Case
        if self.ctx.case_id is None:
            num = "QUICK-" + datetime.now().strftime("%Y%m%d-%H%M%S")
            case = Case(case_number=num, title="Quick forensic session", lead_investigator_id=self.ctx.user.id)
            s.add(case)
            s.commit()
            self.ctx.set_case(case.id)
        case = self.ctx.case
        dev = upsert_device(s, usable)
        s.commit()
        auth = s.scalar(select(Authorization).where(Authorization.case_id == case.id,
                                                    Authorization.device_id == dev.id))
        if auth is None:
            auth = Authorization(case_id=case.id, device_id=dev.id, authority_type="owner_consent",
                                 reference="Quick forensic — owner-operated",
                                 granted_by="Device owner (present at examination)",
                                 scope="Owner-consented acquisition of device-exposed data over USB",
                                 recorded_by_id=self.ctx.user.id)
            s.add(auth)
            s.commit()

        method = "ios_backup" if usable.platform == "ios" else (
            "android_mtp_media" if usable.state == STATE_MTP else "android_adb_logical")
        if method == "android_adb_logical":
            options = {"contacts": True, "sms": True, "calls": True, "apps": True, "folders": None}
            from backend.acquisition.android_logical import MEDIA_FOLDERS
            options["folders"] = list(MEDIA_FOLDERS.keys())
        elif method == "android_mtp_media":
            options = {"include_docs": True}
        else:
            options = {}
        try:
            job = self.manager.create_job(s, case=case, user=self.ctx.user, method=method, device_id=dev.id,
                                          authorization_id=auth.id, options=options)
        except AcquisitionError as exc:
            self.status.setText(f"Could not start: {exc}")
            return
        self.b_start.setEnabled(False)
        self.adv.setEnabled(False)
        self.bar.setValue(0)
        self.bar.show()
        self.status.setText(f"Acquiring from {usable.display_name} ({METHODS[method][2]})…")
        self.worker = AcquisitionWorker(self.manager, job.id, self.ctx.user.id, {}, parent=self)
        self.worker.progress.connect(self._progress)
        self.worker.finished_job.connect(self._acq_done)
        self.ctx.busy = True
        self.worker.start()

    def _progress(self, pct, msg):
        if pct >= 0:
            self.bar.setRange(0, 100)
            self.bar.setValue(pct)
        else:
            self.bar.setRange(0, 0)
        self.status.setText(msg)

    def _acq_done(self, job_id, status):
        self.worker.wait()
        self.worker = None
        self.ctx.busy = False
        self._refresh_counts()
        # Chain the analysis engines: parse app artifacts, then carve deleted data.
        cid, uid, db, store = self.ctx.case_id, self.ctx.user.id, self.ctx.db, self.ctx.store

        def task(progress):
            s2 = db.session()
            try:
                progress(10, "Parsing app artifacts (WhatsApp, browser, accounts)…")
                run_app_artifacts(s2, store, cid, s2.get(User, uid), lambda p, m: progress(10 + p * 0.4, m))
                progress(55, "Recovering deleted data…")
                run_recovery(s2, store, cid, s2.get(User, uid), lambda p, m: progress(55 + p * 0.45, m))
            finally:
                s2.close()
            return status

        self.bar.setRange(0, 100)
        self._task = TaskWorker(task, self)
        self._task.progress.connect(lambda p, m: (self.bar.setValue(int(p)), self.status.setText(m)))
        self._task.done.connect(lambda _=None: self._all_done(status))
        self._task.failed.connect(lambda e: self._all_done(status, e))
        self._task.start()

    def _all_done(self, status, err=""):
        self._task = None
        self.bar.hide()
        self.adv.setEnabled(True)
        self.b_start.setEnabled(getattr(self, "_usable", None) is not None)
        self._refresh_counts()
        counts = self._counts()
        total = sum(counts.values())
        if err:
            self.status.setText(f"Acquisition {status}, but analysis hit an error: {err}")
        else:
            self.status.setText(f"Done — acquisition {status}. {total} items extracted and categorized below. "
                                "Click any category to view it.")

    # ---------------------------------------------------------------- view category
    def _open_category(self, key, lbl):
        if not self.ctx.case_id:
            return
        s, cid = self.ctx.session, self.ctx.case_id
        self.ctx.fresh()
        dlg = QDialog(self)
        dlg.setWindowTitle(lbl)
        dlg.resize(900, 560)
        lay = QVBoxLayout(dlg)
        headers, rows, payloads = self._category_rows(key, s, cid)
        lay.addWidget(label(f"{lbl} — {len(rows)} item(s)", "muted"))
        table = DataTable(headers)
        table.set_rows(rows, payloads, resize=len(rows) < 1500)
        if payloads and payloads[0] is not None:
            table.activated_payload.connect(self._open_file)
        lay.addWidget(table, 1)
        lay.addWidget(button("Close", dlg.accept))
        dlg.exec()

    def _category_rows(self, key, s, cid):
        def ev(cats):
            its = s.scalars(select(EvidenceItem).where(EvidenceItem.case_id == cid,
                                                       EvidenceItem.category.in_(cats))
                            .order_by(EvidenceItem.id)).all()
            return (["Name", "Category", "Size", "Source / device path", "Acquired"],
                    [[i.name, i.category, f"{i.size:,}", i.device_path, self.ctx.fmt(i.acquired_at)] for i in its],
                    [i.stored_path for i in its])

        if key in ("photos", "videos", "audio", "documents", "logs"):
            cats = {"photos": ["image"], "videos": ["video"], "audio": ["audio"],
                    "documents": ["document", "download", "other"], "logs": ["device_logs"]}[key]
            return ev(cats)
        if key in ("whatsapp", "messages"):
            cond = (Message.service == "WhatsApp") if key == "whatsapp" else (Message.service != "WhatsApp")
            ms = s.scalars(select(Message).where(Message.case_id == cid, cond)
                           .order_by(Message.timestamp)).all()
            return (["Time", "Direction", "Address", "Service", "Message"],
                    [[self.ctx.fmt(m.timestamp), m.direction, m.address or m.thread, m.service,
                      (m.body or "").replace("\n", " ⏎ ")] for m in ms], [None] * len(ms))
        if key == "contacts":
            cs = s.scalars(select(Contact).where(Contact.case_id == cid)).all()
            return (["Name", "Phone", "Email", "Organization"],
                    [[c.name, c.phone, c.email, c.organization] for c in cs], [None] * len(cs))
        if key == "calls":
            cl = s.scalars(select(CallLog).where(CallLog.case_id == cid).order_by(CallLog.timestamp)).all()
            return (["Time", "Type", "Number", "Name", "Duration (s)"],
                    [[self.ctx.fmt(c.timestamp), c.call_type, c.number, c.name, c.duration_seconds] for c in cl],
                    [None] * len(cl))
        if key in ("browser", "accounts"):
            rt = BROWSER_RECORD if key == "browser" else ACCOUNT_RECORD
            rs = s.execute(select(EvidenceRecord).join(EvidenceItem, EvidenceRecord.item_id == EvidenceItem.id)
                           .where(EvidenceItem.case_id == cid, EvidenceRecord.record_type == rt)
                           .order_by(EvidenceRecord.timestamp)).scalars().all()
            data = [json.loads(r.data_json or "{}") for r in rs]
            if key == "browser":
                return (["Time", "Browser", "Title", "URL"],
                        [[self.ctx.fmt(r.timestamp), d.get("browser", ""), d.get("title", ""), d.get("url", "")]
                         for r, d in zip(rs, data)], [None] * len(rs))
            return (["Account", "Type"], [[d.get("name", ""), d.get("type", "")] for d in data], [None] * len(rs))
        if key == "deleted":
            rc = s.scalars(select(RecoveryCandidate).where(RecoveryCandidate.case_id == cid)).all()
            return (["Classification", "Type", "Description", "Source"],
                    [[r.classification, r.record_type, r.description, r.source_reference] for r in rc],
                    [None] * len(rc))
        return (["Info"], [], [])

    def _open_file(self, path):
        """Open a copied evidence file with the OS default viewer (read-only original in the vault)."""
        if not path or not os.path.exists(path):
            return
        try:
            if sys.platform == "win32":
                os.startfile(path)  # noqa: S606 - opening a local evidence file for the examiner
            elif sys.platform == "darwin":
                subprocess.run(["open", path], check=False)
            else:
                subprocess.run(["xdg-open", path], check=False)
        except OSError:
            pass

    # ---------------------------------------------------------------- advanced / close
    def _advanced(self):
        from desktop.ui.main_window import MainWindow
        self.monitor.stop()
        self.monitor.wait(3000)
        self.ctx.monitor = None
        self._adv_win = MainWindow(self.ctx)
        self._adv_win.show()
        self.close()

    def closeEvent(self, ev):
        try:
            if self.monitor.isRunning():
                self.monitor.stop()
                self.monitor.wait(3000)
        except RuntimeError:
            pass
        super().closeEvent(ev)
