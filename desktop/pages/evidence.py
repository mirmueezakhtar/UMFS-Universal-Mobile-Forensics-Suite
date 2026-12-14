from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices, QImageReader, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QSplitter, QTabWidget, QTextBrowser, QVBoxLayout)

from backend.database.models import (AcquisitionJob, CallLog, Contact, CustodyEvent, Device, EvidenceItem,
                                     IntegrityCheck, MediaFile, Message)
from backend.evidence.store import CATEGORIES, CLASSIFICATIONS, lp
from desktop.components.widgets import BasePage, DataTable, button, card, human_size, label, search_box

MAX_ROWS = 20000
TEXT_PREVIEW_EXT = {".txt", ".csv", ".json", ".xml", ".log", ".plist", ".html", ".md"}


class ExportDialog(QDialog):
    def __init__(self, count: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export evidence")
        lay = QVBoxLayout(self)
        lay.addWidget(label(f"Export {count} item(s). Copies are re-hashed and the export is recorded in the chain of "
                            "custody.", "muted", wrap=True))
        f = QFormLayout()
        self.recipient = QLineEdit()
        self.purpose = QLineEdit()
        f.addRow("Recipient", self.recipient)
        f.addRow("Purpose", self.purpose)
        lay.addLayout(f)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class EvidenceExplorerPage(BasePage):
    title = "Evidence Explorer"
    subtitle = "Every acquired item with its source, acquisition reference, classification and SHA-256."
    preset_categories: list[str] | None = None

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self._loading = True
        self.search = search_box("Search name, path or hash…", lambda _: self.refresh())
        self.header_actions.addWidget(self.search)
        filters = QHBoxLayout()
        self.f_cat = QComboBox()
        self.f_class = QComboBox()
        self.f_device = QComboBox()
        self.f_method = QComboBox()
        for w, lab in ((self.f_cat, "Category"), (self.f_class, "Classification"), (self.f_device, "Device"),
                       (self.f_method, "Method")):
            filters.addWidget(label(lab, "muted"))
            filters.addWidget(w, 1)
            w.currentIndexChanged.connect(lambda _=None: self.refresh())
        self.f_cat.addItem("All", None)
        cats = self.preset_categories or CATEGORIES
        for c in cats:
            self.f_cat.addItem(c, c)
        self.f_class.addItem("All", None)
        for c in CLASSIFICATIONS:
            self.f_class.addItem(c, c)
        self.body.addLayout(filters)

        split = QSplitter(Qt.Horizontal)
        tc, tl = card(margins=8)
        self.table = DataTable(["Name", "Category", "Class", "Size", "Modified (source)", "Device path", "Method",
                                "SHA-256"], status_column=2)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._show())
        tl.addWidget(self.table, 1)
        self.count = label("", "muted")
        tl.addWidget(self.count)
        split.addWidget(tc)

        dc, dl = card()
        self.preview = QLabel("Select an item")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumHeight(220)
        self.preview.setObjectName("muted")
        self.preview.setWordWrap(True)
        tabs = QTabWidget()
        self.meta = QTextBrowser()
        self.text_preview = QTextBrowser()
        self.custody = DataTable(["Time", "Event", "Actor", "Description"])
        tabs.addTab(self.meta, "Details")
        tabs.addTab(self.text_preview, "Content")
        tabs.addTab(self.custody, "Custody")
        dl.addWidget(self.preview)
        dl.addWidget(tabs, 1)
        row = QHBoxLayout()
        self.b_open = button("Open copy", self._open, icon="link")
        self.b_verify = button("Verify hash", self._verify, icon="check")
        self.b_export = button("Export selected…", self._export, True, "export")
        row.addWidget(self.b_open)
        row.addWidget(self.b_verify)
        row.addStretch()
        row.addWidget(self.b_export)
        dl.addLayout(row)
        split.addWidget(dc)
        split.setSizes([800, 460])
        self.body.addWidget(split, 1)
        self._loading = False
        ctx.data_changed.connect(self._reload_filters)

    def _reload_filters(self) -> None:
        self._loading = True
        cur_d, cur_m = self.f_device.currentData(), self.f_method.currentData()
        self.f_device.clear()
        self.f_method.clear()
        self.f_device.addItem("All", None)
        self.f_method.addItem("All", None)
        if self.ctx.case_id:
            jobs = self.ctx.session.scalars(select(AcquisitionJob).where(AcquisitionJob.case_id == self.ctx.case_id)).all()
            for dev in {j.device_id: j.device for j in jobs if j.device}.values():
                self.f_device.addItem(f"{dev.manufacturer} {dev.model} ({dev.serial})", dev.id)
            for m in sorted({j.method for j in jobs}):
                self.f_method.addItem(m, m)
        self.f_device.setCurrentIndex(max(self.f_device.findData(cur_d), 0))
        self.f_method.setCurrentIndex(max(self.f_method.findData(cur_m), 0))
        self._loading = False

    def showEvent(self, e) -> None:
        self._reload_filters()
        super().showEvent(e)

    def refresh(self) -> None:
        if self._loading:
            return
        self.ctx.fresh()
        if not self.ctx.case_id:
            self.table.set_rows([])
            self.count.setText("No active case.")
            return
        q = (select(EvidenceItem).join(AcquisitionJob, EvidenceItem.job_id == AcquisitionJob.id)
             .where(EvidenceItem.case_id == self.ctx.case_id))
        cat = self.f_cat.currentData()
        if cat:
            q = q.where(EvidenceItem.category == cat)
        elif self.preset_categories:
            q = q.where(EvidenceItem.category.in_(self.preset_categories))
        if self.f_class.currentData():
            q = q.where(EvidenceItem.classification == self.f_class.currentData())
        if self.f_device.currentData():
            q = q.where(AcquisitionJob.device_id == self.f_device.currentData())
        if self.f_method.currentData():
            q = q.where(AcquisitionJob.method == self.f_method.currentData())
        t = self.search.text().strip()
        if t:
            like = f"%{t}%"
            q = q.where(EvidenceItem.name.ilike(like) | EvidenceItem.device_path.ilike(like) |
                        EvidenceItem.sha256.ilike(like))
        items = self.ctx.session.scalars(q.order_by(EvidenceItem.id).limit(MAX_ROWS + 1)).all()
        more = len(items) > MAX_ROWS
        items = items[:MAX_ROWS]
        self.table.set_rows([[i.name, i.category, i.classification, human_size(i.size),
                              self.ctx.fmt(i.source_modified), i.device_path, i.job.method, i.sha256] for i in items],
                            [i.id for i in items], resize=len(items) < 500)
        self.count.setText(f"{len(items)} item(s)" + (f" — showing first {MAX_ROWS}; refine filters" if more else ""))
        self._show()

    def focus_item(self, item_id: int) -> None:
        self.f_cat.setCurrentIndex(0)
        self.f_class.setCurrentIndex(0)
        self.search.clear()
        self.refresh()
        for r, p in enumerate(self.table.model_.payloads):
            if p == item_id:
                idx = self.table.proxy.mapFromSource(self.table.model_.index(r, 0))
                self.table.selectRow(idx.row())
                self.table.scrollTo(idx)
                break

    def _item(self) -> EvidenceItem | None:
        iid = self.table.current_payload()
        return self.ctx.session.get(EvidenceItem, iid) if iid else None

    def _show(self) -> None:
        it = self._item()
        for b in (self.b_open, self.b_verify):
            b.setEnabled(it is not None)
        self.b_verify.setEnabled(it is not None and self.ctx.can("evidence.verify"))
        self.b_export.setEnabled(bool(self.table.selected_payloads()) and self.ctx.can("evidence.export"))
        if it is None:
            self.preview.setPixmap(QPixmap())
            self.preview.setText("Select an item")
            self.meta.clear()
            self.text_preview.clear()
            self.custody.set_rows([])
            return
        s = self.ctx.session
        path = Path(it.stored_path)
        self.preview.setPixmap(QPixmap())
        if it.category == "image":
            reader = QImageReader(lp(path))
            reader.setAutoTransform(True)
            img = reader.read()
            if not img.isNull():
                self.preview.setPixmap(QPixmap.fromImage(img).scaled(420, 260, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            else:
                self.preview.setText(f"Preview not supported for this image format ({reader.errorString()}). "
                                     "Use 'Open copy'.")
        elif it.category in ("video", "audio"):
            self.preview.setText(f"{it.category.title()} file — use 'Open copy' to play a working copy.")
        else:
            self.preview.setText(f"{it.category} · {human_size(it.size)}")
        job = it.job
        dev = s.get(Device, job.device_id) if job.device_id else None
        rows = [("Evidence UID", it.uid), ("Name", it.name), ("Category", it.category),
                ("Classification", it.classification), ("Size", f"{it.size:,} bytes"), ("MIME", it.mime_type),
                ("SHA-256", it.sha256), ("Source path", it.device_path), ("Vault path", it.stored_path),
                ("Source modified", self.ctx.fmt(it.source_modified)), ("Acquired", self.ctx.fmt(it.acquired_at)),
                ("Acquisition job", f"{job.uid} ({job.method}, {job.status})"),
                ("Source device", f"{dev.manufacturer} {dev.model} · {dev.serial}" if dev else "Imported backup")]
        mf = s.scalar(select(MediaFile).where(MediaFile.item_id == it.id))
        if mf:
            rows += [("Dimensions", f"{mf.width}×{mf.height}" if mf.width else ""),
                     ("Captured (EXIF, camera local time)", str(mf.captured_at or "")),
                     ("Camera", f"{mf.camera_make} {mf.camera_model}".strip()),
                     ("GPS", f"{mf.latitude}, {mf.longitude}" if mf.latitude is not None else "")]
        counts = [(n, s.query(m).filter(m.item_id == it.id).count()) for n, m in
                  (("Parsed contacts", Contact), ("Parsed messages", Message), ("Parsed calls", CallLog))]
        rows += [(n, c) for n, c in counts if c]
        chk = s.scalars(select(IntegrityCheck).where(IntegrityCheck.item_id == it.id)
                        .order_by(IntegrityCheck.id.desc())).first()
        rows.append(("Last verification", f"{chk.result} at {self.ctx.fmt(chk.checked_at)}" if chk else "Not re-verified"))
        esc = lambda v: str(v).replace("&", "&amp;").replace("<", "&lt;")
        self.meta.setHtml("<table cellspacing=4>" + "".join(
            f"<tr><td style='color:#8A96AD;padding-right:12px'>{k}</td><td>{esc(v) if v not in (None, '') else '—'}</td></tr>"
            for k, v in rows) + "</table>")
        if mf and mf.metadata_json and mf.metadata_json != "{}":
            self.meta.append("<p style='color:#8A96AD'>EXIF</p><pre>" + esc(json.dumps(json.loads(mf.metadata_json), indent=1)[:6000]) + "</pre>")
        try:
            with open(lp(path), "rb") as fh:
                data = fh.read(64 * 1024)
        except OSError as exc:
            data = None
            self.text_preview.setPlainText(f"Cannot read preserved file: {exc}")
        if data is not None and path.suffix.lower() in TEXT_PREVIEW_EXT:
            self.text_preview.setPlainText(data.decode("utf-8", "replace"))
        elif data is not None:
            head = data[:512]
            self.text_preview.setPlainText("Hex view (first 512 bytes):\n\n" + "\n".join(
                f"{o:08x}  {head[o:o + 16].hex(' '):<48}  {''.join(chr(b) if 32 <= b < 127 else '.' for b in head[o:o + 16])}"
                for o in range(0, len(head), 16)))
        evs = s.scalars(select(CustodyEvent).where(CustodyEvent.item_id == it.id).order_by(CustodyEvent.timestamp)).all()
        self.custody.set_rows([[self.ctx.fmt(e.timestamp), e.event_type, e.actor.username, e.description] for e in evs])

    def _open(self) -> None:
        it = self._item()
        if not it:
            return
        copy = self.ctx.store.analysis_copy(it)
        self.ctx.audit("evidence.opened", f"item:{it.uid}", {"working_copy": str(copy)})
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(copy)))

    def _verify(self) -> None:
        it = self._item()
        if not it:
            return
        chk = self.ctx.store.verify(self.ctx.session, it, self.ctx.user)
        self.ctx.session.commit()
        self.ctx.audit("evidence.verified", f"item:{it.uid}", {"result": chk.result})
        (self.info if chk.result == "match" else self.error)(
            f"SHA-256 verification: {chk.result.upper()}\nRecorded: {chk.expected}\nComputed: {chk.actual or '(file missing)'}")
        self._show()

    def _export(self) -> None:
        ids = self.table.selected_payloads()
        if not ids:
            return
        dlg = ExportDialog(len(ids), self)
        if dlg.exec() != QDialog.Accepted:
            return
        dest = QFileDialog.getExistingDirectory(self, "Export destination")
        if not dest:
            return
        items = [self.ctx.session.get(EvidenceItem, i) for i in ids]
        target = Path(dest) / f"UMFS_export_{self.ctx.case.case_number}"
        m = self.ctx.store.export(self.ctx.session, items, target, self.ctx.user, dlg.recipient.text(), dlg.purpose.text())
        self.ctx.session.commit()
        self.ctx.audit("evidence.exported", f"case:{self.ctx.case.case_number}",
                       {"count": len(items), "destination": str(target), "recipient": dlg.recipient.text()})
        self.info(f"Exported {len(items)} item(s) to\n{target}\nManifest: {m.name}")


class PhotosVideosPage(EvidenceExplorerPage):
    title = "Photos & Videos"
    subtitle = "Images, videos and audio recovered from acquired sources, with EXIF capture data where present."
    preset_categories = ["image", "video", "audio"]


class DocumentsPage(EvidenceExplorerPage):
    title = "Documents"
    subtitle = "Documents, downloads and archives from acquired sources."
    preset_categories = ["document", "download", "archive"]


class ApplicationEvidencePage(EvidenceExplorerPage):
    title = "Application Evidence"
    subtitle = ("Installed-application lists and application databases that were legitimately accessible. "
                "Private app sandboxes are not readable through logical acquisition.")
    preset_categories = ["app_list", "database", "other"]
