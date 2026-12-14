"""Contacts, Messages and Call History views over parsed records."""
from __future__ import annotations

from sqlalchemy import select

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSplitter, QTextBrowser

from backend.database.models import CallLog, Contact, Message
from desktop.components.widgets import BasePage, DataTable, button, card, label, search_box


class _RecordsPage(BasePage):
    model = None
    headers: list[str] = []

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.header_actions.addWidget(search_box("Filter…", lambda t: self._filter(t)))
        self.header_actions.addWidget(button("Show source evidence", self._source, icon="explorer"))
        split = QSplitter(Qt.Vertical)
        tc, tl = card(margins=8)
        self.table = DataTable(self.headers, status_column=self.headers.index("Class"))
        self.table.clicked.connect(lambda _: self._detail())
        self.table.activated_payload.connect(lambda _: self._source())
        tl.addWidget(self.table, 1)
        self.count = label("", "muted")
        tl.addWidget(self.count)
        split.addWidget(tc)
        self.detail = QTextBrowser()
        split.addWidget(self.detail)
        split.setSizes([600, 180])
        self.body.addWidget(split, 1)

    def _filter(self, t: str) -> None:
        self.table.set_filter_text(t)
        self.count.setText(f"{self.table.proxy.rowCount()} of {self.table.model_.rowCount()} record(s)")

    def rows(self, recs) -> list[list]:
        raise NotImplementedError

    def refresh(self) -> None:
        self.ctx.fresh()
        if not self.ctx.case_id:
            self.table.set_rows([])
            self.count.setText("No active case.")
            return
        recs = self.ctx.session.scalars(select(self.model).where(self.model.case_id == self.ctx.case_id)
                                        .order_by(self.model.id)).all()
        self._recs = {r.id: r for r in recs}
        self.table.set_rows(self.rows(recs), [r.id for r in recs], resize=len(recs) < 1500)
        self.count.setText(f"{len(recs)} record(s)")
        self.detail.clear()

    def _rec(self):
        rid = self.table.current_payload()
        return self._recs.get(rid) if rid else None

    def _detail(self) -> None:
        r = self._rec()
        if not r:
            return
        it = r.item
        import json
        raw = json.dumps(json.loads(r.raw_json or "{}"), indent=1, ensure_ascii=False)
        esc = lambda v: str(v).replace("&", "&amp;").replace("<", "&lt;")
        self.detail.setHtml(f"<p><b>Source:</b> {esc(it.device_path)}<br><b>Evidence item:</b> {it.uid} · "
                            f"SHA-256 {it.sha256}<br><b>Source record id:</b> {esc(r.source_record_id)}</p>"
                            f"<pre>{esc(raw)}</pre>")

    def _source(self) -> None:
        r = self._rec()
        if r:
            self.ctx.show_item.emit(r.item_id)


class ContactsPage(_RecordsPage):
    title = "Contacts"
    subtitle = "Contacts parsed from Android content providers and iOS AddressBook databases."
    model = Contact
    headers = ["Name", "Phone", "Email", "Organization", "Class", "Source"]

    def rows(self, recs):
        return [[c.name, c.phone, c.email, c.organization, c.classification, c.item.device_path] for c in recs]


class MessagesPage(_RecordsPage):
    title = "Messages"
    subtitle = "SMS / MMS / iMessage records available from the acquired sources. Times shown in the display time zone."
    model = Message
    headers = ["Time", "Direction", "Address", "Service", "Body", "Thread", "Class"]

    def rows(self, recs):
        return [[self.ctx.fmt(m.timestamp), m.direction, m.address, m.service, (m.body or "").replace("\n", " ⏎ "),
                 m.thread, m.classification] for m in recs]

    def _detail(self) -> None:
        super()._detail()
        m = self._rec()
        if m:
            esc = lambda v: str(v).replace("&", "&amp;").replace("<", "&lt;").replace("\n", "<br>")
            self.detail.setHtml(f"<p style='font-size:14px'>{esc(m.body) or '<i>(no text)</i>'}</p><hr>"
                                + self.detail.toHtml())


class CallsPage(_RecordsPage):
    title = "Call History"
    subtitle = "Call log records from the acquired sources."
    model = CallLog
    headers = ["Time", "Type", "Number", "Name", "Duration (s)", "Class", "Source"]

    def rows(self, recs):
        return [[self.ctx.fmt(c.timestamp), c.call_type, c.number, c.name, c.duration_seconds, c.classification,
                 c.item.device_path] for c in recs]
