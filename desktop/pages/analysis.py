"""Deleted Evidence, Timeline, File Metadata and Search pages."""
from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import func, select

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QHBoxLayout, QLineEdit, QProgressBar, QSplitter,
                               QTextBrowser)

from backend.database.models import CallLog, Contact, EvidenceItem, MediaFile, Message, RecoveryCandidate
from backend.timeline.builder import EVENT_KINDS, build_timeline
from backend.database.models import User
from backend.recovery.engine import run_recovery
from desktop.components.widgets import BasePage, DataTable, banner, button, card, h2, label, search_box
from desktop.ui.workers import TaskWorker


class DeletedEvidencePage(BasePage):
    title = "Deleted Evidence"
    subtitle = "Recovery candidates found in legitimately acquired material, with strict classification."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.b_run = button("Run deleted-evidence analysis", self._run, True, "search")
        self.header_actions.addWidget(self.b_run)
        self.bar = QProgressBar()
        self.bar.hide()
        self.body.addWidget(self.bar)
        self._w = None
        self.body.addWidget(banner(
            "<b>What the analysis does</b>: carves SQLite freelist pages, freeblocks, unallocated space and stale WAL "
            "frames for text no longer present in live rows; compares acquisitions/backups of the same device; links "
            "byte-identical duplicates; flags files whose signature does not match their extension.<br>"
            "<b>How UMFS classifies results</b><br>"
            "<b>Existing</b> — present in the acquired source · <b>Historical</b> — only in an older backup · "
            "<b>Deleted remnant</b> — actual recoverable remnant (e.g. SQLite freelist / WAL record) · "
            "<b>Inferred</b> — derived from other evidence · <b>Unverified</b> — needs further examination.<br><br>"
            "Data is unrecoverable when it was deleted on an encrypted device (Android FBE / iOS Data Protection "
            "destroy per-file keys), overwritten, discarded by flash TRIM, or never exposed by the acquisition method. "
            "UMFS never presents inferred or partial data as recovered content.", "info"))
        tiles = QHBoxLayout()
        self.counts = DataTable(["Classification", "Evidence items", "Contacts", "Messages", "Calls"])
        self.counts.setMaximumHeight(200)
        tiles.addWidget(self.counts)
        self.body.addLayout(tiles)
        c, l = card()
        top = QHBoxLayout()
        top.addWidget(h2("Recovery candidates"))
        top.addStretch()
        self.f_class = QComboBox()
        self.f_class.addItem("All classifications", "")
        for cls in ("deleted_remnant", "historical", "unverified"):
            self.f_class.addItem(cls, cls)
        self.f_class.currentIndexChanged.connect(lambda _: self.table.set_filter_text(self.f_class.currentData()))
        top.addWidget(self.f_class)
        top.addWidget(search_box("Filter…", lambda t: self.table.set_filter_text(t)))
        l.addLayout(top)
        self.table = DataTable(["Classification", "Type", "Description", "Source", "Found"], status_column=0)
        self.table.activated_payload.connect(lambda iid: iid and ctx.show_item.emit(iid))
        l.addWidget(self.table, 1)
        self.state = label("", "muted", wrap=True)
        l.addWidget(self.state)
        self.body.addWidget(c, 1)

    def refresh(self) -> None:
        self.ctx.fresh()
        s, cid = self.ctx.session, self.ctx.case_id
        if not cid:
            self.counts.set_rows([])
            self.table.set_rows([])
            self.state.setText("No active case.")
            return

        def by(model, col):
            return dict(s.execute(select(col, func.count()).where(model.case_id == cid).group_by(col)).all())

        items, cons = by(EvidenceItem, EvidenceItem.classification), by(Contact, Contact.classification)
        msgs, calls = by(Message, Message.classification), by(CallLog, CallLog.classification)
        classes = ["existing", "historical", "deleted_remnant", "inferred", "unverified"]
        self.counts.set_rows([[c, items.get(c, 0), cons.get(c, 0), msgs.get(c, 0), calls.get(c, 0)] for c in classes])
        cands = s.scalars(select(RecoveryCandidate).where(RecoveryCandidate.case_id == cid)).all()
        self.table.set_rows([[r.classification, r.record_type, r.description, r.source_reference,
                              self.ctx.fmt(r.created_at)] for r in cands], [r.item_id for r in cands])
        self.b_run.setEnabled(self._w is None and self.ctx.can("evidence.view"))
        self.state.setText(f"{len(cands)} candidate(s). Double-click a row to open the source evidence."
                           if cands else "No candidates yet. Run the deleted-evidence analysis after acquisitions finish.")

    def _run(self) -> None:
        if not self.require_case():
            return
        cid, uid, db, store = self.ctx.case_id, self.ctx.user.id, self.ctx.db, self.ctx.store

        def task(progress):
            s = db.session()
            try:
                return run_recovery(s, store, cid, s.get(User, uid), progress)
            finally:
                s.close()

        self.b_run.setEnabled(False)
        self.bar.setValue(0)
        self.bar.show()
        self._w = TaskWorker(task, self)
        self._w.progress.connect(lambda p, m: (self.bar.setValue(p), self.state.setText(m)))
        self._w.done.connect(self._done)
        self._w.failed.connect(lambda e: (self.error(e), self._finish()))
        self._w.start()

    def _finish(self) -> None:
        self._w = None
        self.bar.hide()
        self.refresh()

    def _done(self, summary) -> None:
        self.ctx.audit("analysis.deleted_evidence", f"case:{self.ctx.case.case_number}",
                       {k: v for k, v in summary.items() if k != "carving"})
        self._finish()
        self.ctx.data_changed.emit()
        self.info("Deleted-evidence analysis finished.\n\n"
                  f"SQLite databases examined: {summary['databases_examined']}\n"
                  f"Deleted remnants (text fragments): {summary['deleted_remnants']}\n"
                  f"Historical records: {summary['historical_records']}\n"
                  f"Historical files: {summary['historical_files']}\n"
                  f"Duplicate links: {summary['duplicate_links']}\n"
                  f"Signature mismatches: {summary['signature_mismatches']}")


class TimelinePage(BasePage):
    title = "Timeline Analysis"
    subtitle = "Chronological events built only from timestamps present in the evidence. Missing times are never invented."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.header_actions.addWidget(search_box("Filter events…", lambda t: self.table.set_filter_text(t)))
        row = QHBoxLayout()
        self.kinds = {}
        for k, v in EVENT_KINDS.items():
            cb = QCheckBox(v)
            cb.setChecked(k != "acquired")
            cb.toggled.connect(lambda _=None: self.refresh())
            self.kinds[k] = cb
            row.addWidget(cb)
        row.addStretch()
        self.body.addLayout(row)
        drow = QHBoxLayout()
        self.use_range = QCheckBox("Date range")
        self.d_from = QDateEdit(QDate.currentDate().addYears(-1))
        self.d_to = QDateEdit(QDate.currentDate())
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("yyyy-MM-dd")
        drow.addWidget(self.use_range)
        drow.addWidget(self.d_from)
        drow.addWidget(label("to"))
        drow.addWidget(self.d_to)
        drow.addWidget(button("Apply", self.refresh, icon="refresh"))
        drow.addStretch()
        self.tz = label("", "muted")
        drow.addWidget(self.tz)
        self.body.addLayout(drow)
        self.table = DataTable(["Time", "Event", "Title", "Detail", "Time basis", "Source"])
        self.table.activated_payload.connect(lambda iid: iid and ctx.show_item.emit(iid))
        self.body.addWidget(self.table, 1)
        self.count = label("Double-click an event to open its source evidence.", "muted")
        self.body.addWidget(self.count)

    def refresh(self) -> None:
        self.ctx.fresh()
        self.tz.setText(f"Display time zone: {self.ctx.settings.display_timezone}")
        if not self.ctx.case_id:
            self.table.set_rows([])
            return
        start = end = None
        if self.use_range.isChecked():
            a, b = self.d_from.date(), self.d_to.date()
            start, end = datetime(a.year(), a.month(), a.day()), datetime(b.year(), b.month(), b.day(), 23, 59, 59)
        kinds = {k for k, cb in self.kinds.items() if cb.isChecked()}
        ev = build_timeline(self.ctx.session, self.ctx.case_id, kinds, start, end)
        fmt = self.ctx.fmt
        self.table.set_rows([[fmt(e.timestamp) if e.timezone_note.startswith("Absolute") else e.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                              EVENT_KINDS[e.kind], e.title, e.detail.replace("\n", " "), e.timezone_note, e.source]
                             for e in ev], [e.item_id for e in ev], resize=len(ev) < 1500)
        self.count.setText(f"{len(ev)} event(s). Double-click an event to open its source evidence.")


class MetadataPage(BasePage):
    title = "File Metadata"
    subtitle = "Media metadata extracted from preserved originals (EXIF, dimensions, camera, GPS)."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.header_actions.addWidget(search_box("Filter…", lambda t: self.table.set_filter_text(t)))
        self.gps_only = QCheckBox("Only items with GPS")
        self.gps_only.toggled.connect(lambda _: self.refresh())
        self.header_actions.addWidget(self.gps_only)
        split = QSplitter(Qt.Horizontal)
        self.table = DataTable(["Name", "Type", "Dimensions", "Captured (camera time)", "Camera", "Latitude",
                                "Longitude", "Source"])
        self.table.clicked.connect(lambda _: self._show())
        self.table.activated_payload.connect(lambda mid: self._open())
        split.addWidget(self.table)
        self.detail = QTextBrowser()
        self.detail.setOpenExternalLinks(True)
        split.addWidget(self.detail)
        split.setSizes([850, 400])
        self.body.addWidget(split, 1)

    def refresh(self) -> None:
        self.ctx.fresh()
        if not self.ctx.case_id:
            self.table.set_rows([])
            return
        q = (select(MediaFile).join(EvidenceItem, MediaFile.item_id == EvidenceItem.id)
             .where(EvidenceItem.case_id == self.ctx.case_id))
        if self.gps_only.isChecked():
            q = q.where(MediaFile.latitude.is_not(None))
        rows = self.ctx.session.scalars(q).all()
        self._rows = {m.id: m for m in rows}
        self.table.set_rows([[m.item.name, m.media_type, f"{m.width}×{m.height}" if m.width else "",
                              str(m.captured_at or ""), f"{m.camera_make} {m.camera_model}".strip(), m.latitude,
                              m.longitude, m.item.device_path] for m in rows], [m.id for m in rows], resize=len(rows) < 1500)

    def _show(self) -> None:
        m = self._rows.get(self.table.current_payload())
        if not m:
            return
        esc = lambda v: str(v).replace("&", "&amp;").replace("<", "&lt;")
        gps = ""
        if m.latitude is not None:
            gps = (f"<p>GPS: {m.latitude}, {m.longitude}<br><span style='color:#8A96AD'>Opening the map sends the "
                   f"coordinates to OpenStreetMap; do so only if policy allows.</span><br>"
                   f"<a href='https://www.openstreetmap.org/?mlat={m.latitude}&mlon={m.longitude}#map=16/"
                   f"{m.latitude}/{m.longitude}'>Open in OpenStreetMap</a></p>")
        self.detail.setHtml(f"<h3>{esc(m.item.name)}</h3><p>SHA-256 {m.item.sha256}</p>{gps}<pre>"
                            + esc(json.dumps(json.loads(m.metadata_json or "{}"), indent=1)) + "</pre>")

    def _open(self) -> None:
        m = self._rows.get(self.table.current_payload())
        if m:
            self.ctx.show_item.emit(m.item_id)


class SearchPage(BasePage):
    title = "Search & Investigation"
    subtitle = "Search across messages, contacts, calls and evidence files in the active case."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        row = QHBoxLayout()
        self.q = QLineEdit()
        self.q.setPlaceholderText("Phone number, name, keyword, file name or SHA-256…")
        self.q.returnPressed.connect(self._search)
        row.addWidget(self.q, 1)
        row.addWidget(button("Search", self._search, True, "search"))
        self.body.addLayout(row)
        self.table = DataTable(["Type", "Match", "Time", "Source"])
        self.table.activated_payload.connect(lambda iid: iid and ctx.show_item.emit(iid))
        self.body.addWidget(self.table, 1)
        self.count = label("Double-click a result to open its source evidence.", "muted")
        self.body.addWidget(self.count)

    def _search(self) -> None:
        t = self.q.text().strip()
        if not t or not self.require_case():
            return
        s, cid, like = self.ctx.session, self.ctx.case_id, f"%{t}%"
        out, payload = [], []
        for m in s.scalars(select(Message).where(Message.case_id == cid, Message.body.ilike(like) |
                                                 Message.address.ilike(like)).limit(2000)):
            out.append(["Message", f"{m.direction} {m.address}: {(m.body or '')[:160]}", self.ctx.fmt(m.timestamp),
                        m.item.device_path])
            payload.append(m.item_id)
        for c in s.scalars(select(Contact).where(Contact.case_id == cid, Contact.name.ilike(like) |
                                                 Contact.phone.ilike(like) | Contact.email.ilike(like)).limit(2000)):
            out.append(["Contact", f"{c.name} {c.phone} {c.email}".strip(), "", c.item.device_path])
            payload.append(c.item_id)
        for c in s.scalars(select(CallLog).where(CallLog.case_id == cid, CallLog.number.ilike(like) |
                                                 CallLog.name.ilike(like)).limit(2000)):
            out.append(["Call", f"{c.call_type} {c.number} {c.name}".strip(), self.ctx.fmt(c.timestamp),
                        c.item.device_path])
            payload.append(c.item_id)
        for i in s.scalars(select(EvidenceItem).where(EvidenceItem.case_id == cid, EvidenceItem.name.ilike(like) |
                                                      EvidenceItem.device_path.ilike(like) |
                                                      EvidenceItem.sha256.ilike(like)).limit(2000)):
            out.append(["File", f"{i.name} ({i.category})", self.ctx.fmt(i.source_modified), i.device_path])
            payload.append(i.id)
        self.table.set_rows(out, payload)
        self.count.setText(f"{len(out)} result(s) for “{t}”. Double-click to open the source evidence.")
        self.ctx.audit("search", f"case:{self.ctx.case.case_number}", {"query": t, "results": len(out)})
