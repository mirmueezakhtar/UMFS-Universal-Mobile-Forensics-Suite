"""Evidence Integrity, Forensic Reports, Audit Logs and Settings pages."""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QInputDialog, QLineEdit, QMessageBox, QProgressBar, QSpinBox, QTabWidget, QVBoxLayout,
                               QWidget)

from backend.core import tools
from backend.database.models import AuditLog, CustodyEvent, EvidenceItem, IntegrityCheck, Report, Role, User
from backend.evidence.store import EvidenceStore
from backend.reports.generator import export_csv, export_json, generate_pdf
from backend.security.audit import verify_chain
from backend.security.auth import ROLES, create_user
from desktop.components.widgets import BasePage, DataTable, banner, button, card, h2, label, search_box
from desktop.ui.workers import TaskWorker


class IntegrityPage(BasePage):
    title = "Evidence Integrity"
    subtitle = "SHA-256 re-verification of preserved originals and the case chain of custody."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.b_verify = button("Verify all case evidence", self._verify_all, True, "check")
        self.b_transfer = button("Record custody transfer…", self._transfer, icon="export")
        self.header_actions.addWidget(self.b_transfer)
        self.header_actions.addWidget(self.b_verify)
        self.bar = QProgressBar()
        self.bar.hide()
        self.body.addWidget(self.bar)
        self.summary = label("", "muted", wrap=True)
        self.body.addWidget(self.summary)
        tabs = QTabWidget()
        self.checks = DataTable(["Checked", "Item", "Result", "Expected SHA-256", "Computed SHA-256", "By"],
                                status_column=2)
        self.checks.activated_payload.connect(lambda iid: iid and ctx.show_item.emit(iid))
        self.custody = DataTable(["Time", "Event", "Actor", "Recipient", "Description"])
        tabs.addTab(self.checks, "Verification results")
        tabs.addTab(self.custody, "Chain of custody (case)")
        self.body.addWidget(tabs, 1)
        self._w = None

    def refresh(self) -> None:
        self.ctx.fresh()
        s, cid = self.ctx.session, self.ctx.case_id
        self.b_verify.setEnabled(cid is not None and self._w is None and self.ctx.can("evidence.verify"))
        self.b_transfer.setEnabled(cid is not None)
        if not cid:
            self.checks.set_rows([])
            self.custody.set_rows([])
            self.summary.setText("No active case.")
            return
        rows = s.execute(select(IntegrityCheck, EvidenceItem, User)
                         .join(EvidenceItem, IntegrityCheck.item_id == EvidenceItem.id)
                         .join(User, IntegrityCheck.checked_by_id == User.id)
                         .where(EvidenceItem.case_id == cid).order_by(IntegrityCheck.id.desc()).limit(20000)).all()
        self.checks.set_rows([[self.ctx.fmt(c.checked_at), i.name, c.result, c.expected, c.actual, u.username]
                              for c, i, u in rows], [i.id for _, i, _ in rows], resize=len(rows) < 1500)
        evs = s.scalars(select(CustodyEvent).where(CustodyEvent.case_id == cid, CustodyEvent.item_id.is_(None))
                        .order_by(CustodyEvent.timestamp)).all()
        self.custody.set_rows([[self.ctx.fmt(e.timestamp), e.event_type, e.actor.username, e.recipient, e.description]
                               for e in evs])
        bad = sum(1 for c, _, _ in rows if c.result != "match")
        self.summary.setText(f"{len(rows)} verification record(s); {bad} not matching." if rows
                             else "No verification has been run for this case yet.")

    def _verify_all(self) -> None:
        cid, uid = self.ctx.case_id, self.ctx.user.id
        db, store = self.ctx.db, self.ctx.store

        def task(progress):
            s = db.session()
            try:
                user = s.get(User, uid)
                items = s.scalars(select(EvidenceItem).where(EvidenceItem.case_id == cid)).all()
                res = {"match": 0, "mismatch": 0, "missing": 0}
                for n, it in enumerate(items, 1):
                    res[store.verify(s, it, user).result] += 1
                    if n % 50 == 0:
                        s.commit()
                        progress(int(100 * n / len(items)), f"{n}/{len(items)}")
                s.commit()
                return res
            finally:
                s.close()

        self.bar.show()
        self.bar.setValue(0)
        self.b_verify.setEnabled(False)
        self._w = TaskWorker(task, self)
        self._w.progress.connect(lambda p, m: self.bar.setValue(p))
        self._w.done.connect(self._verified)
        self._w.failed.connect(lambda e: (self.error(e), self._reset()))
        self._w.start()

    def _reset(self) -> None:
        self._w = None
        self.bar.hide()
        self.refresh()

    def _verified(self, res) -> None:
        self.ctx.audit("evidence.verify_all", f"case:{self.ctx.case.case_number}", res)
        self._reset()
        (self.info if not res["mismatch"] and not res["missing"] else self.error)(
            f"Verification complete.\nMatch: {res['match']}\nMismatch: {res['mismatch']}\nMissing: {res['missing']}")

    def _transfer(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Record custody transfer")
        lay = QVBoxLayout(dlg)
        f = QFormLayout()
        rec, desc = QLineEdit(), QLineEdit()
        f.addRow("Transferred to", rec)
        f.addRow("Description / media / seal no.", desc)
        lay.addLayout(f)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        if dlg.exec() != QDialog.Accepted or not rec.text().strip():
            return
        self.ctx.session.add(CustodyEvent(case_id=self.ctx.case_id, event_type="transferred", actor_id=self.ctx.user.id,
                                          recipient=rec.text().strip(), description=desc.text().strip()))
        self.ctx.session.commit()
        self.ctx.audit("custody.transfer", f"case:{self.ctx.case.case_number}", {"to": rec.text().strip()})
        self.refresh()


class ReportsPage(BasePage):
    title = "Forensic Reports"
    subtitle = "Generate PDF examination reports and CSV / JSON evidence exports. Each output is hashed and logged."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        row = QHBoxLayout()
        self.btns = [button("Generate PDF report", lambda: self._gen("pdf"), True, "reports"),
                     button("Export CSV inventory", lambda: self._gen("csv"), icon="export"),
                     button("Export JSON", lambda: self._gen("json"), icon="export")]
        for b in self.btns:
            row.addWidget(b)
        row.addStretch()
        self.body.addLayout(row)
        self.status = label("", "muted")
        self.body.addWidget(self.status)
        self.table = DataTable(["Generated", "Format", "File", "SHA-256", "By"])
        self.table.activated_payload.connect(self._open)
        self.body.addWidget(self.table, 1)
        self.body.addWidget(label("Double-click a report to open it.", "muted"))
        self._w = None

    def refresh(self) -> None:
        self.ctx.fresh()
        ok = self.ctx.case_id is not None and self.ctx.can("report.generate") and self._w is None
        for b in self.btns:
            b.setEnabled(ok)
        if not self.ctx.case_id:
            self.table.set_rows([])
            return
        reps = self.ctx.session.scalars(select(Report).where(Report.case_id == self.ctx.case_id)
                                        .order_by(Report.id.desc())).all()
        users = {u.id: u.username for u in self.ctx.session.scalars(select(User))}
        self.table.set_rows([[self.ctx.fmt(r.generated_at), r.report_format.upper(), r.path, r.sha256,
                              users.get(r.generated_by_id, "")] for r in reps], [r.path for r in reps])

    def _gen(self, fmt: str) -> None:
        case = self.ctx.case
        default = Path.home() / "Documents" / f"UMFS_{case.case_number}_report.{fmt}"
        path, _ = QFileDialog.getSaveFileName(self, "Save report", str(default), f"{fmt.upper()} (*.{fmt})")
        if not path:
            return
        cid, uid, db = case.id, self.ctx.user.id, self.ctx.db
        fn = {"pdf": generate_pdf, "csv": export_csv, "json": export_json}[fmt]

        def task(_p):
            s = db.session()
            try:
                from backend.database.models import Case
                rep = fn(s, s.get(Case, cid), s.get(User, uid), Path(path))
                return rep.sha256
            finally:
                s.close()

        self.status.setText(f"Generating {fmt.upper()}…")
        for b in self.btns:
            b.setEnabled(False)
        self._w = TaskWorker(task, self)
        self._w.done.connect(lambda sha: self._done(fmt, path, sha))
        self._w.failed.connect(lambda e: (self.error(e), self._finish()))
        self._w.start()

    def _finish(self) -> None:
        self._w = None
        self.status.setText("")
        self.refresh()

    def _done(self, fmt, path, sha) -> None:
        self.ctx.audit("report.generated", f"case:{self.ctx.case.case_number}", {"format": fmt, "path": path, "sha256": sha})
        self._finish()
        self.status.setText(f"Saved {path} (SHA-256 {sha})")

    def _open(self, path) -> None:
        if path and Path(path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))


class AuditLogPage(BasePage):
    title = "Audit Logs"
    subtitle = "Hash-chained record of every significant action. Any edit or deletion breaks the chain."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.header_actions.addWidget(search_box("Filter…", lambda t: self.table.set_filter_text(t)))
        self.header_actions.addWidget(button("Verify chain", self._verify, True, "integrity"))
        self.result = label("", "muted")
        self.body.addWidget(self.result)
        self.table = DataTable(["#", "Time", "User", "Action", "Target", "Details", "Entry hash"])
        self.body.addWidget(self.table, 1)
        self.denied = banner("Your role does not include permission to view audit logs.")
        self.body.addWidget(self.denied)

    def refresh(self) -> None:
        allowed = self.ctx.can("audit.view")
        self.denied.setVisible(not allowed)
        self.table.setVisible(allowed)
        if not allowed:
            return
        self.ctx.fresh()
        logs = self.ctx.session.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(10000)).all()
        self.table.set_rows([[a.id, self.ctx.fmt(a.timestamp), a.username, a.action, a.target, a.details,
                              a.entry_hash[:16] + "…"] for a in logs], resize=False)
        for c, w in enumerate((60, 190, 110, 170, 200, 420)):
            self.table.setColumnWidth(c, w)

    def _verify(self) -> None:
        if not self.ctx.can("audit.view"):
            return
        r = verify_chain(self.ctx.session)
        self.result.setObjectName("ok" if r.ok else "danger")
        self.result.setStyleSheet("")
        self.result.setText(r.message)
        self.ctx.audit("audit.verified", "", {"ok": r.ok, "checked": r.checked})


class SettingsPage(BasePage):
    title = "Settings"
    subtitle = "Forensic tool locations, display preferences, session security and user accounts."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        tabs = QTabWidget()
        tabs.addTab(self._general(), "General")
        tabs.addTab(self._users(), "Users")
        self.body.addWidget(tabs, 1)

    def _general(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        f = QFormLayout()
        f.setSpacing(10)
        self.adb = QLineEdit()
        self.imd = QLineEdit()
        self.exif = QLineEdit()
        self.adb.setPlaceholderText("Auto: tools/platform-tools/adb.exe or PATH")
        self.imd.setPlaceholderText("Auto: tools/libimobiledevice or PATH")
        self.exif.setPlaceholderText("Auto: tools/exiftool or PATH")

        def browse_file(edit):
            p, _ = QFileDialog.getOpenFileName(self, "Select executable", "", "Executables (*.exe);;All files (*)")
            if p:
                edit.setText(p)

        def browse_dir(edit):
            p = QFileDialog.getExistingDirectory(self, "Select folder")
            if p:
                edit.setText(p)

        for lab, e, fn in (("ADB executable", self.adb, browse_file), ("libimobiledevice folder", self.imd, browse_dir),
                           ("ExifTool executable", self.exif, browse_file)):
            r = QHBoxLayout()
            r.addWidget(e, 1)
            r.addWidget(button("Browse…", lambda _=False, e=e, fn=fn: fn(e)))
            f.addRow(lab, r)
        self.tz = QComboBox()
        self.tz.addItem("Local computer time zone", "local")
        self.tz.addItem("UTC", "utc")
        self.lock = QSpinBox()
        self.lock.setRange(1, 240)
        self.lock.setSuffix(" min")
        self.poll = QSpinBox()
        self.poll.setRange(1, 60)
        self.poll.setSuffix(" s")
        self.vault = label("", "muted", wrap=True)
        f.addRow("Display time zone", self.tz)
        f.addRow("Auto-lock after inactivity", self.lock)
        f.addRow("Device polling interval", self.poll)
        f.addRow("Evidence vault", self.vault)
        lay.addLayout(f)
        self.tool_table = DataTable(["Tool", "Status", "Resolved path"], status_column=1)
        self.tool_table.setMaximumHeight(220)
        lay.addWidget(h2("Detected tools"))
        lay.addWidget(self.tool_table)
        lay.addWidget(banner("Encryption at rest: store the evidence vault on a BitLocker-encrypted volume. "
                             "Application-level vault encryption is planned for Phase 7.", "info"))
        r = QHBoxLayout()
        r.addStretch()
        self.b_save = button("Save settings", self._save, True, "check")
        r.addWidget(self.b_save)
        lay.addLayout(r)
        lay.addStretch()
        return w

    def _users(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.users = DataTable(["Username", "Full name", "Badge", "Role", "Active", "Failed logins", "Last login"])
        lay.addWidget(self.users, 1)
        r = QHBoxLayout()
        self.ub = [button("Add user…", self._add_user, True, "new"), button("Enable / disable", self._toggle_user),
                   button("Unlock account", self._unlock_user), button("Change role…", self._role)]
        for b in self.ub:
            r.addWidget(b)
        r.addStretch()
        lay.addLayout(r)
        self.users_denied = label("Only administrators can manage users.", "muted")
        lay.addWidget(self.users_denied)
        return w

    def refresh(self) -> None:
        st = self.ctx.settings
        self.adb.setText(st.adb_path)
        self.imd.setText(st.libimobiledevice_dir)
        self.exif.setText(st.exiftool_path)
        self.tz.setCurrentIndex(max(self.tz.findData(st.display_timezone), 0))
        self.lock.setValue(st.session_lock_minutes)
        self.poll.setValue(int(st.device_poll_seconds))
        self.vault.setText(str(st.evidence_dir()))
        self.tool_table.set_rows([[k, "available" if v else "missing", v or ""] for k, v in tools.tool_status(st).items()])
        can = self.ctx.can("settings.manage")
        self.b_save.setEnabled(can)
        manage = self.ctx.can("user.manage")
        for b in self.ub:
            b.setEnabled(manage)
        self.users_denied.setVisible(not manage)
        self.ctx.fresh()
        us = self.ctx.session.scalars(select(User).order_by(User.username)).all()
        self.users.set_rows([[u.username, u.full_name, u.badge_id, u.role.name, "yes" if u.active else "no",
                              u.failed_logins, self.ctx.fmt(u.last_login)] for u in us], [u.id for u in us])

    def _save(self) -> None:
        st = self.ctx.settings
        st.adb_path, st.libimobiledevice_dir, st.exiftool_path = (self.adb.text().strip(), self.imd.text().strip(),
                                                                  self.exif.text().strip())
        st.display_timezone = self.tz.currentData()
        st.session_lock_minutes = self.lock.value()
        st.device_poll_seconds = float(self.poll.value())
        st.save()
        self.ctx.scanner.reload_tools()
        self.ctx.settings_changed()
        self.ctx.audit("settings.changed", "", {"adb": st.adb_path, "imd": st.libimobiledevice_dir,
                                                "tz": st.display_timezone, "lock": st.session_lock_minutes})
        self.refresh()
        self.info("Settings saved.")

    def _sel_user(self) -> User | None:
        uid = self.users.current_payload()
        return self.ctx.session.get(User, uid) if uid else None

    def _add_user(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Add user")
        lay = QVBoxLayout(dlg)
        f = QFormLayout()
        un, fn, badge, pw = QLineEdit(), QLineEdit(), QLineEdit(), QLineEdit()
        pw.setEchoMode(QLineEdit.Password)
        role = QComboBox()
        role.addItems(list(ROLES))
        for lab, wdg in (("Username", un), ("Full name", fn), ("Badge / staff ID", badge), ("Initial password", pw),
                         ("Role", role)):
            f.addRow(lab, wdg)
        lay.addLayout(f)
        err = label("", "danger")
        lay.addWidget(err)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        lay.addWidget(bb)
        bb.rejected.connect(dlg.reject)

        def save():
            try:
                u = create_user(self.ctx.session, un.text(), fn.text(), pw.text(), role.currentText(), badge.text())
            except ValueError as exc:
                self.ctx.session.rollback()
                err.setText(str(exc))
                return
            self.ctx.audit("user.created", f"user:{u.username}", {"role": role.currentText()})
            dlg.accept()

        bb.accepted.connect(save)
        dlg.exec()
        self.refresh()

    def _toggle_user(self) -> None:
        u = self._sel_user()
        if not u:
            return
        if u.id == self.ctx.user.id:
            self.error("You cannot disable your own account.")
            return
        u.active = not u.active
        self.ctx.session.commit()
        self.ctx.audit("user.active", f"user:{u.username}", {"active": u.active})
        self.refresh()

    def _unlock_user(self) -> None:
        u = self._sel_user()
        if u:
            u.failed_logins = 0
            self.ctx.session.commit()
            self.ctx.audit("user.unlocked", f"user:{u.username}")
            self.refresh()

    def _role(self) -> None:
        u = self._sel_user()
        if not u:
            return
        name, ok = QInputDialog.getItem(self, "Change role", f"Role for {u.username}", list(ROLES),
                                        list(ROLES).index(u.role.name), False)
        if ok and name != u.role.name:
            if u.id == self.ctx.user.id and name != "Administrator":
                self.error("You cannot remove your own administrator role.")
                return
            u.role = self.ctx.session.scalar(select(Role).where(Role.name == name))
            self.ctx.session.commit()
            self.ctx.audit("user.role", f"user:{u.username}", {"role": name})
            self.refresh()
