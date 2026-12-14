from __future__ import annotations

import json
import os
from pathlib import Path

from sqlalchemy import select

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLineEdit, QMessageBox,
                               QPlainTextEdit, QProgressBar, QSplitter, QTabWidget, QTextBrowser, QWidget, QVBoxLayout)

from backend.acquisition.android_logical import MEDIA_FOLDERS
from backend.acquisition.manager import METHODS, AcquisitionError, AcquisitionManager
from backend.analysis.ios_backup import is_backup_dir
from backend.core.timeutil import utcnow
from backend.database.models import AcquisitionJob, Authorization, Device
from backend.devices.base import STATE_AUTHORIZED, STATE_MTP
from desktop.components.widgets import BasePage, DataTable, banner, button, card, h2, label
from desktop.ui.workers import AcquisitionWorker


def default_backup_dirs() -> list[Path]:
    cands = []
    if os.environ.get("APPDATA"):
        cands.append(Path(os.environ["APPDATA"]) / "Apple Computer" / "MobileSync" / "Backup")
    cands.append(Path.home() / "Apple" / "MobileSync" / "Backup")
    return [c for c in cands if c.is_dir()]


class AcquisitionCenterPage(BasePage):
    title = "Acquisition Center"
    subtitle = "Run authorized logical and backup acquisitions. Every operation, success or failure, is recorded."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.manager = AcquisitionManager(ctx.db, ctx.store, ctx.settings)
        self.worker: AcquisitionWorker | None = None
        self.no_case = banner("No active case. Create or select an investigation first.")
        self.body.addWidget(self.no_case)

        # One-click quick acquisition: detect the connected phone and start immediately.
        qc, qlay = card()
        qrow = QHBoxLayout()
        qtext = label("<b>Quick Forensic</b> — connect a phone (unlocked · USB 'File transfer' · Allow access), then "
                      "click to scan and acquire its media right away. No forms. An owner-consent custody note is "
                      "recorded automatically.", "muted", wrap=True)
        qrow.addWidget(qtext, 1)
        self.b_quick = button("⚡  Quick Forensic", self._quick_forensic, True, "play")
        self.b_quick.setMinimumHeight(44)
        qrow.addWidget(self.b_quick)
        qlay.addLayout(qrow)
        self.quick_status = label("", "muted", wrap=True)
        qlay.addWidget(self.quick_status)
        self.body.addWidget(qc)

        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        tabs = QTabWidget()
        tabs.addTab(self._device_tab(), "Connected device")
        tabs.addTab(self._import_tab(), "Import iOS backup")
        ll.addWidget(tabs)
        pc, pl = card()
        pl.addWidget(h2("Progress"))
        self.status = label("Idle", "muted", wrap=True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(3000)
        pl.addWidget(self.status)
        pl.addWidget(self.bar)
        pl.addWidget(self.log, 1)
        crow = QHBoxLayout()
        crow.addStretch()
        self.b_cancel = button("Cancel acquisition", self._cancel, obj="danger", icon="stop")
        self.b_cancel.setEnabled(False)
        crow.addWidget(self.b_cancel)
        pl.addLayout(crow)
        ll.addWidget(pc, 1)
        split.addWidget(left)

        jc, jl = card()
        jl.addWidget(h2("Acquisitions in this case"))
        self.jobs = DataTable(["Job", "Method", "Status", "Device", "Started", "Completed"], status_column=2)
        self.jobs.clicked.connect(lambda _: self._show_job())
        jl.addWidget(self.jobs, 1)
        jl.addWidget(h2("Coverage summary"))
        self.coverage = QTextBrowser()
        jl.addWidget(self.coverage, 2)
        split.addWidget(jc)
        split.setSizes([620, 620])
        self.body.addWidget(split, 1)
        ctx.devices_changed.connect(self._fill_devices)

    # ------------------------------------------------------------ tabs
    def _device_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        g = QGridLayout()
        self.device_combo = QComboBox()
        self.device_combo.currentIndexChanged.connect(self._device_selected)
        self.auth_combo = QComboBox()
        self.method_label = label("—", "muted", wrap=True)
        g.addWidget(label("Device"), 0, 0)
        g.addWidget(self.device_combo, 0, 1)
        g.addWidget(label("Authorization"), 1, 0)
        g.addWidget(self.auth_combo, 1, 1)
        g.addWidget(label("Method"), 2, 0)
        g.addWidget(self.method_label, 2, 1)
        g.setColumnStretch(1, 1)
        lay.addLayout(g)
        self.android_opts = QWidget()
        ao = QGridLayout(self.android_opts)
        ao.setContentsMargins(0, 6, 0, 0)
        self.opt = {k: QCheckBox(t) for k, t in (("contacts", "Contacts"), ("sms", "SMS / MMS"),
                                                  ("calls", "Call history"), ("apps", "Installed apps list"))}
        for i, cb in enumerate(self.opt.values()):
            cb.setChecked(True)
            ao.addWidget(cb, 0, i)
        self.folder_opts = {}
        for i, (k, t) in enumerate(MEDIA_FOLDERS.items()):
            cb = QCheckBox(t)
            cb.setChecked(k in ("DCIM", "Pictures", "Download", "Documents"))
            cb.setToolTip(f"/sdcard/{k}")
            self.folder_opts[k] = cb
            ao.addWidget(cb, 1 + i // 3, i % 3)
        lay.addWidget(self.android_opts)
        self.mtp_opts = QWidget()
        mo = QVBoxLayout(self.mtp_opts)
        mo.setContentsMargins(0, 6, 0, 0)
        mo.addWidget(label("File transfer (MTP) mode: photos, videos, audio and documents from the phone's shared "
                           "storage are copied and hashed. Contacts, SMS and call logs are not available this way — "
                           "enable USB debugging for those.", "muted", wrap=True))
        self.mtp_docs = QCheckBox("Include documents and downloads (PDF, Office, text, vCard)")
        self.mtp_docs.setChecked(True)
        mo.addWidget(self.mtp_docs)
        lay.addWidget(self.mtp_opts)
        self.ios_note = label("A full local backup is created on this computer. Keep the iPhone unlocked and "
                              "connected. If backup encryption is enabled on the phone, the backup stays encrypted.",
                              "muted", wrap=True)
        lay.addWidget(self.ios_note)
        self.live_pw = QLineEdit()
        self.live_pw.setEchoMode(QLineEdit.Password)
        self.live_pw.setPlaceholderText("Owner's backup password (only if backup encryption is enabled on the iPhone)")
        lay.addWidget(self.live_pw)
        row = QHBoxLayout()
        row.addStretch()
        self.b_start = button("Start acquisition", self._start_device, True, "play")
        row.addWidget(self.b_start)
        lay.addLayout(row)
        lay.addStretch()
        return w

    def _import_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(label("Analyze an iTunes / Finder / Apple Devices backup folder already on this computer. "
                            "The folder is copied into the evidence vault with SHA-256 hashing before analysis; the "
                            "source folder is never modified.", "muted", wrap=True))
        row = QHBoxLayout()
        self.import_path = QLineEdit()
        self.import_path.setPlaceholderText("Backup folder (contains Info.plist and Manifest.plist)")
        row.addWidget(self.import_path, 1)
        row.addWidget(button("Browse…", self._browse, icon="folder"))
        lay.addLayout(row)
        self.found_backups = QComboBox()
        self.found_backups.activated.connect(lambda i: self.import_path.setText(self.found_backups.itemData(i) or ""))
        lay.addWidget(label("Backups found in the default Apple locations:"))
        lay.addWidget(self.found_backups)
        self.import_pw = QLineEdit()
        self.import_pw.setEchoMode(QLineEdit.Password)
        self.import_pw.setPlaceholderText("Backup password, required for encrypted backups (provided by the owner)")
        lay.addWidget(label("Encrypted backup password (kept in memory only, never stored):", "muted"))
        lay.addWidget(self.import_pw)
        r2 = QHBoxLayout()
        r2.addStretch()
        self.b_import = button("Import and analyze", self._start_import, True, "play")
        r2.addWidget(self.b_import)
        lay.addLayout(r2)
        lay.addStretch()
        return w

    # ------------------------------------------------------------ data
    def refresh(self) -> None:
        self.ctx.fresh()
        has_case = self.ctx.case_id is not None
        self.no_case.setVisible(not has_case)
        self._fill_devices()
        self._fill_jobs()
        self.found_backups.clear()
        from backend.analysis.ios_backup import read_backup_info
        for root in default_backup_dirs():
            for d in sorted(root.iterdir()):
                if d.is_dir() and is_backup_dir(d):
                    bi = read_backup_info(d)
                    self.found_backups.addItem(f"{bi.device_name or d.name} · iOS {bi.product_version} · "
                                               f"{self.ctx.fmt(bi.backup_date)}{' · encrypted' if bi.encrypted else ''}",
                                               str(d))
        if self.found_backups.count() == 0:
            self.found_backups.addItem("None found", "")
        self._update_buttons()

    def _method_for(self, key) -> str | None:
        """Pick the acquisition method from the selected device's platform and current state."""
        d = next((x for x in self.ctx.devices if x.key == key), None)
        if d is None:
            return None
        if d.platform == "ios":
            return "ios_backup"
        if d.state == STATE_MTP:
            return "android_mtp_media"
        return "android_adb_logical"

    def _fill_devices(self) -> None:
        cur = self.device_combo.currentData()
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for d in self.ctx.devices:
            if d.state in (STATE_AUTHORIZED, STATE_MTP):
                mode = "File transfer" if d.state == STATE_MTP else "authorized"
                self.device_combo.addItem(f"{d.platform.upper()} · {d.display_name} · {mode} · {d.serial}", d.key)
        if self.device_combo.count() == 0:
            self.device_combo.addItem("No authorized or File-transfer device connected", None)
        idx = self.device_combo.findData(cur)
        self.device_combo.setCurrentIndex(max(idx, 0))
        self.device_combo.blockSignals(False)
        self._device_selected()

    def _device_selected(self) -> None:
        key = self.device_combo.currentData()
        self.auth_combo.clear()
        method = self._method_for(key) if key else None
        self.android_opts.setVisible(method == "android_adb_logical")
        self.mtp_opts.setVisible(method == "android_mtp_media")
        self.ios_note.setVisible(method == "ios_backup")
        self.live_pw.setVisible(method == "ios_backup")
        if key and method:
            self.method_label.setText(METHODS[method][2])
            if self.ctx.case_id:
                dev = self.ctx.session.scalar(select(Device).where(Device.platform == key[0], Device.serial == key[1]))
                if dev:
                    for a in self.ctx.session.scalars(select(Authorization).where(
                            Authorization.case_id == self.ctx.case_id, Authorization.device_id == dev.id)):
                        expired = a.valid_until is not None and a.valid_until < utcnow()
                        self.auth_combo.addItem(f"{a.authority_type} · {a.reference}{' (EXPIRED)' if expired else ''}", a.id)
        else:
            self.method_label.setText("—")
        if self.auth_combo.count() == 0:
            self.auth_combo.addItem("None recorded — use Device Manager › Record authorization", None)
        self._update_buttons()

    def _update_buttons(self) -> None:
        idle = self.worker is None
        ok_case = self.ctx.case_id is not None and self.ctx.can("device.acquire")
        self.b_start.setEnabled(idle and ok_case and bool(self.device_combo.currentData())
                                and self.auth_combo.currentData() is not None)
        self.b_import.setEnabled(idle and ok_case)
        self.b_cancel.setEnabled(not idle)
        self.b_quick.setEnabled(idle and self.ctx.can("device.acquire"))

    def _fill_jobs(self) -> None:
        if not self.ctx.case_id:
            self.jobs.set_rows([])
            self.coverage.clear()
            return
        jobs = self.ctx.session.scalars(select(AcquisitionJob).where(AcquisitionJob.case_id == self.ctx.case_id)
                                        .order_by(AcquisitionJob.id.desc())).all()
        self.jobs.set_rows([[j.uid[:12], j.method, j.status,
                             f"{j.device.manufacturer} {j.device.model}".strip() if j.device else "(imported)",
                             self.ctx.fmt(j.started_at), self.ctx.fmt(j.completed_at)] for j in jobs],
                           [j.id for j in jobs])

    def _show_job(self) -> None:
        jid = self.jobs.current_payload()
        j = self.ctx.session.get(AcquisitionJob, jid) if jid else None
        if not j:
            return
        cov = json.loads(j.coverage_json or "{}")
        esc = lambda t: str(t).replace("&", "&amp;").replace("<", "&lt;")
        colors = {"success": "#2FBF71", "partial": "#E0A32E", "failed": "#E5484D", "skipped": "#8A96AD"}
        h = [f"<p><b>Job {j.uid}</b><br>{esc(j.method)} · {j.category} · <b>{j.status}</b><br>"
             f"Output: {esc(j.output_dir)}</p>"]
        t = cov.get("totals")
        if t:
            h.append(f"<p>Sources: {t['sources']} · succeeded {t['succeeded']} · partial {t['partial']} · failed "
                     f"{t['failed']} · skipped {t['skipped']}<br>Evidence items: {t['evidence_items']} · parsed records: "
                     f"{t['records']} · bytes: {t['bytes']:,}</p>")
        h.append("<table cellspacing=3>")
        for s in cov.get("sources", []):
            c = colors.get(s["status"], "#E6EAF2")
            h.append(f"<tr><td style='color:{c}'>{s['status'].upper()}</td><td>{esc(s['name'])}</td>"
                     f"<td>{s['items']} items / {s['records']} rec.</td></tr>"
                     + (f"<tr><td></td><td colspan=2 style='color:#8A96AD'>{esc(s['detail'])}</td></tr>" if s['detail'] else ""))
        h.append("</table>")
        if cov.get("limitations"):
            h.append("<p><b>Limitations</b><br>" + "<br>".join("• " + esc(x) for x in cov["limitations"]) + "</p>")
        if cov.get("manifest"):
            h.append(f"<p style='color:#8A96AD'>Manifest SHA-256: {cov['manifest']['sha256']}</p>")
        if j.error:
            h.append(f"<p style='color:#E5484D'>{esc(j.error)}</p>")
        self.coverage.setHtml("".join(h))

    # ------------------------------------------------------------ actions
    def _browse(self) -> None:
        start = str(default_backup_dirs()[0]) if default_backup_dirs() else str(Path.home())
        d = QFileDialog.getExistingDirectory(self, "Select iOS backup folder", start)
        if d:
            self.import_path.setText(d)

    def _start_device(self) -> None:
        key = self.device_combo.currentData()
        if not key or not self.require_case():
            return
        dev = self.ctx.session.scalar(select(Device).where(Device.platform == key[0], Device.serial == key[1]))
        method = self._method_for(key)
        if method is None:
            self.error("The selected device is no longer connected. Rescan and try again.")
            return
        options = {}
        if method == "android_adb_logical":
            options = {k: cb.isChecked() for k, cb in self.opt.items()}
            options["folders"] = [k for k, cb in self.folder_opts.items() if cb.isChecked()]
        elif method == "android_mtp_media":
            options = {"include_docs": self.mtp_docs.isChecked()}
        secrets = {"backup_password": self.live_pw.text()} if method == "ios_backup" and self.live_pw.text() else {}
        self._launch(method, dev.id if dev else None, self.auth_combo.currentData(), options, secrets)

    def _start_import(self) -> None:
        if not self.require_case():
            return
        p = Path(self.import_path.text().strip())
        if not p.is_dir() or not is_backup_dir(p):
            self.error("Select a folder that contains an iOS backup (Info.plist and Manifest.plist).")
            return
        secrets = {"backup_password": self.import_pw.text()} if self.import_pw.text() else {}
        self._launch("ios_backup_import", None, None, {"path": str(p)}, secrets)

    def _launch(self, method, device_id, auth_id, options, secrets=None) -> None:
        if QMessageBox.question(self, "Start acquisition",
                                f"Start '{METHODS[method][2]}' for case {self.ctx.case.case_number}?") != QMessageBox.Yes:
            return
        self._start_worker(method, device_id, auth_id, options, secrets)

    def _start_worker(self, method, device_id, auth_id, options, secrets=None) -> None:
        try:
            job = self.manager.create_job(self.ctx.session, case=self.ctx.case, user=self.ctx.user, method=method,
                                          device_id=device_id, authorization_id=auth_id, options=options)
        except AcquisitionError as exc:
            self.error(str(exc))
            return
        self.log.clear()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.status.setText(f"Running job {job.uid}…")
        self.worker = AcquisitionWorker(self.manager, job.id, self.ctx.user.id, secrets, parent=self)
        self.live_pw.clear()
        self.import_pw.clear()
        self.worker.progress.connect(self._progress)
        self.worker.finished_job.connect(self._finished)
        self.ctx.busy = True
        self.worker.start()
        self._update_buttons()
        self._fill_jobs()

    def _quick_forensic(self) -> None:
        """Detect the connected phone and start acquisition in one click: no case/warrant forms needed."""
        from datetime import datetime
        from backend.database.models import Case
        from backend.devices.base import STATE_CONNECTED
        from backend.devices.detection import upsert_device

        if self.worker is not None:
            return
        if not self.ctx.can("device.acquire"):
            self.error("Your role is not permitted to run acquisitions.")
            return
        self.ctx.fresh()
        self.ctx.rescan_devices()
        usable = next((d for d in self.ctx.devices if d.state in (STATE_AUTHORIZED, STATE_MTP)), None)
        if usable is None:
            waiting = next((d for d in self.ctx.devices if d.state == STATE_CONNECTED), None)
            if waiting is not None:
                self.quick_status.setText(f"{waiting.display_name} is connected but not ready. {waiting.error or ''}")
            else:
                self.quick_status.setText("No phone detected. Connect it, unlock it, choose USB 'File transfer' and "
                                          "tap 'Allow access to device data', then click Quick Forensic again.")
            return

        # Ensure an active case (auto-create a quick case when none is selected).
        if self.ctx.case_id is None:
            num = "QUICK-" + datetime.now().strftime("%Y%m%d-%H%M")
            existing = self.ctx.session.scalar(select(Case).where(Case.case_number == num))
            case = existing or Case(case_number=num, title="Quick forensic session",
                                    lead_investigator_id=self.ctx.user.id)
            if existing is None:
                self.ctx.session.add(case)
                self.ctx.session.commit()
                self.ctx.audit("case.created", f"case:{case.case_number}", {"quick": True})
            self.ctx.set_case(case.id)
        case = self.ctx.case

        # Upsert the device and auto-record owner consent (no manual authorization form).
        dev = upsert_device(self.ctx.session, usable)
        self.ctx.session.commit()
        auth = self.ctx.session.scalar(select(Authorization).where(
            Authorization.case_id == case.id, Authorization.device_id == dev.id))
        if auth is None:
            auth = Authorization(case_id=case.id, device_id=dev.id, authority_type="owner_consent",
                                 reference="Quick forensic — owner-operated",
                                 granted_by="Device owner (present at examination)",
                                 scope="Owner-consented acquisition of device-exposed data over USB",
                                 recorded_by_id=self.ctx.user.id)
            self.ctx.session.add(auth)
            self.ctx.session.commit()
            self.ctx.audit("authorization.recorded", f"device:{dev.serial}", {"type": "owner_consent", "quick": True})

        method = self._method_for(usable.key)
        if method == "android_adb_logical":
            options = {"contacts": True, "sms": True, "calls": True, "apps": True,
                       "folders": list(MEDIA_FOLDERS.keys())}
        elif method == "android_mtp_media":
            options = {"include_docs": True}
        else:
            options = {}
        self.quick_status.setText(f"Starting quick forensic on {usable.display_name} "
                                  f"({METHODS[method][2]}) · case {case.case_number}…")
        self.no_case.setVisible(False)
        self._start_worker(method, dev.id, auth.id, options, {})

    def _progress(self, pct: int, msg: str) -> None:
        if pct >= 0:
            self.bar.setRange(0, 100)
            self.bar.setValue(pct)
        else:
            self.bar.setRange(0, 0)  # indeterminate while a long single step runs
        self.status.setText(msg)
        self.log.appendPlainText(msg)

    def _cancel(self) -> None:
        if self.worker and QMessageBox.question(self, "Cancel", "Cancel the running acquisition? "
                                                "Already-acquired evidence is kept and documented.") == QMessageBox.Yes:
            self.worker.cancel()
            self.status.setText("Cancelling after the current operation…")

    def _finished(self, job_id: int, status: str) -> None:
        self.worker.wait()
        self.worker = None
        self.ctx.busy = False
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        self.status.setText(f"Acquisition finished: {status.upper()}")
        self.log.appendPlainText(f"== Finished: {status} ==")
        self.ctx.fresh()
        self._fill_jobs()
        for r in range(self.jobs.model_.rowCount()):
            if self.jobs.model_.payloads[r] == job_id:
                self.jobs.selectRow(self.jobs.proxy.mapFromSource(self.jobs.model_.index(r, 0)).row())
        self._show_job()
        self._update_buttons()
        self.ctx.data_changed.emit()
