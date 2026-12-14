from __future__ import annotations

from sqlalchemy import func, select

from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QLineEdit, QMessageBox, QPlainTextEdit,
                               QSplitter, QTextBrowser)
from PySide6.QtCore import Qt

from backend.core.timeutil import utcnow
from backend.database.models import AcquisitionJob, Authorization, Case, CustodyEvent, EvidenceItem, User
from backend.security.auth import can_access_case, visible_cases_query
from desktop.components.widgets import BasePage, DataTable, banner, button, card, h2, label, search_box


class NewInvestigationPage(BasePage):
    title = "New Investigation"
    subtitle = "Open a case record. Acquisitions, evidence and reports are always linked to a case."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        c, lay = card(margins=24)
        c.setMaximumWidth(760)
        form = QFormLayout()
        form.setSpacing(12)
        self.number = QLineEdit()
        self.title_e = QLineEdit()
        self.agency = QLineEdit()
        self.desc = QPlainTextEdit()
        self.desc.setPlaceholderText("Nature of the investigation, scope of the examination, requesting party…")
        self.desc.setMinimumHeight(140)
        self.lead = label("")
        form.addRow("Case number", self.number)
        form.addRow("Case title", self.title_e)
        form.addRow("Agency / organization", self.agency)
        form.addRow("Lead investigator", self.lead)
        form.addRow("Description", self.desc)
        lay.addLayout(form)
        row = QHBoxLayout()
        row.addStretch()
        self.create_btn = button("Create investigation", self._create, True, "new")
        row.addWidget(self.create_btn)
        lay.addLayout(row)
        self.body.addWidget(c)
        self.body.addWidget(banner("After creating the case, connect the device and record the legal authorization "
                                   "(warrant, consent or policy reference) in the Device Manager before acquiring.",
                                   "info"))
        self.body.addStretch()

    def refresh(self) -> None:
        u = self.ctx.user
        self.lead.setText(f"{u.full_name} ({u.username})")
        self.create_btn.setEnabled(self.ctx.can("case.create"))
        if not self.number.text():
            n = self.ctx.session.scalar(select(func.count(Case.id))) or 0
            self.number.setText(f"UMFS-{utcnow():%Y}-{n + 1:04d}")

    def _create(self) -> None:
        num, title = self.number.text().strip(), self.title_e.text().strip()
        if not num or not title:
            self.error("Case number and title are required.")
            return
        s = self.ctx.session
        if s.scalar(select(Case).where(Case.case_number == num)):
            self.error("A case with this number already exists.")
            return
        case = Case(case_number=num, title=title, agency=self.agency.text().strip(),
                    description=self.desc.toPlainText().strip(), lead_investigator_id=self.ctx.user.id)
        s.add(case)
        s.commit()
        s.add(CustodyEvent(case_id=case.id, event_type="case_opened", actor_id=self.ctx.user.id,
                           description=f"Case opened: {title}"))
        s.commit()
        self.ctx.audit("case.created", f"case:{num}", {"title": title})
        for w in (self.number, self.title_e, self.agency):
            w.clear()
        self.desc.clear()
        self.ctx.cases_changed.emit()
        self.ctx.set_case(case.id)
        self.ctx.navigate.emit("devices")


class CaseManagementPage(BasePage):
    title = "Case Management"
    subtitle = "Cases you can access. Select one to make it the active investigation."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.header_actions.addWidget(search_box("Filter cases…", lambda t: self.table.set_filter_text(t)))
        self.header_actions.addWidget(button("New", lambda: ctx.navigate.emit("new"), True, "new"))
        split = QSplitter(Qt.Horizontal)
        self.table = DataTable(["Case number", "Title", "Status", "Lead", "Created", "Items"], status_column=2)
        self.table.clicked.connect(lambda _: self._show())
        self.table.activated_payload.connect(lambda cid: self._activate())
        split.addWidget(self.table)
        dc, dl = card()
        dl.addWidget(h2("Case details"))
        self.details = QTextBrowser()
        dl.addWidget(self.details, 1)
        row = QHBoxLayout()
        self.b_active = button("Set as active case", self._activate, True, "check")
        self.b_status = button("Close case", self._toggle_status)
        row.addWidget(self.b_active)
        row.addWidget(self.b_status)
        dl.addLayout(row)
        mrow = QHBoxLayout()
        self.member_combo = QComboBox()
        mrow.addWidget(label("Grant access:"))
        mrow.addWidget(self.member_combo, 1)
        self.b_member = button("Add member", self._add_member)
        mrow.addWidget(self.b_member)
        dl.addLayout(mrow)
        split.addWidget(dc)
        split.setSizes([700, 420])
        self.body.addWidget(split, 1)

    def refresh(self) -> None:
        self.ctx.fresh()
        s = self.ctx.session
        cases = s.scalars(visible_cases_query(self.ctx.user)).all()
        rows = []
        for c in cases:
            n = s.scalar(select(func.count(EvidenceItem.id)).where(EvidenceItem.case_id == c.id))
            rows.append([c.case_number, c.title, c.status, c.lead_investigator.full_name, self.ctx.fmt(c.created_at), n])
        self.table.set_rows(rows, [c.id for c in cases])
        self.member_combo.clear()
        for u in s.scalars(select(User).where(User.active.is_(True))):
            self.member_combo.addItem(f"{u.full_name} ({u.username}, {u.role.name})", u.id)
        self._show()

    def _selected(self) -> Case | None:
        cid = self.table.current_payload()
        return self.ctx.session.get(Case, cid) if cid else None

    def _show(self) -> None:
        c = self._selected()
        can_edit = self.ctx.can("case.edit") or (c is not None and c.lead_investigator_id == self.ctx.user.id)
        for b in (self.b_active,):
            b.setEnabled(c is not None)
        self.b_status.setEnabled(c is not None and can_edit)
        self.b_member.setEnabled(c is not None and can_edit)
        if c is None:
            self.details.setHtml("<p style='color:#8A96AD'>Select a case.</p>")
            return
        s = self.ctx.session
        jobs = s.scalar(select(func.count(AcquisitionJob.id)).where(AcquisitionJob.case_id == c.id))
        auths = s.scalar(select(func.count(Authorization.id)).where(Authorization.case_id == c.id))
        self.b_status.setText("Reopen case" if c.status != "open" else "Close case")
        members = ", ".join(m.full_name for m in c.members) or "—"
        esc = lambda t: (t or "—").replace("&", "&amp;").replace("<", "&lt;")
        self.details.setHtml(
            f"<h3>{esc(c.case_number)}</h3><p><b>{esc(c.title)}</b></p>"
            f"<p>Status: {c.status}<br>Agency: {esc(c.agency)}<br>Lead: {esc(c.lead_investigator.full_name)}<br>"
            f"Members: {esc(members)}<br>Created: {self.ctx.fmt(c.created_at)}<br>Updated: {self.ctx.fmt(c.updated_at)}"
            f"<br>Acquisitions: {jobs}<br>Authorizations recorded: {auths}</p><p>{esc(c.description)}</p>")

    def _activate(self) -> None:
        c = self._selected()
        if c and can_access_case(self.ctx.user, c):
            self.ctx.set_case(c.id)

    def _toggle_status(self) -> None:
        c = self._selected()
        if not c:
            return
        new = "open" if c.status != "open" else "closed"
        if QMessageBox.question(self, "Change case status", f"Set case {c.case_number} to '{new}'?") != QMessageBox.Yes:
            return
        c.status = new
        self.ctx.session.add(CustodyEvent(case_id=c.id, event_type=f"case_{new}", actor_id=self.ctx.user.id,
                                          description=f"Case status set to {new}"))
        self.ctx.session.commit()
        self.ctx.audit("case.status", f"case:{c.case_number}", {"status": new})
        self.ctx.cases_changed.emit()
        self.refresh()

    def _add_member(self) -> None:
        c = self._selected()
        uid = self.member_combo.currentData()
        if not c or uid is None:
            return
        u = self.ctx.session.get(User, uid)
        if u in c.members or u.id == c.lead_investigator_id:
            self.info(f"{u.full_name} already has access.")
            return
        c.members.append(u)
        self.ctx.session.commit()
        self.ctx.audit("case.member_added", f"case:{c.case_number}", {"user": u.username})
        self._show()
