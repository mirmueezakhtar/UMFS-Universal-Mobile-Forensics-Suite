"""App Artifacts page: extract and view WhatsApp chats, browser history and accounts."""
from __future__ import annotations

import json

from sqlalchemy import select

from PySide6.QtWidgets import QProgressBar, QTabWidget, QWidget, QVBoxLayout

from backend.analysis.app_artifacts import ACCOUNT_RECORD, BROWSER_RECORD, run_app_artifacts
from backend.database.models import EvidenceItem, EvidenceRecord, Message, User
from desktop.components.widgets import BasePage, DataTable, banner, button, card, h2, label
from desktop.ui.workers import TaskWorker


class AppArtifactsPage(BasePage):
    title = "App Artifacts"
    subtitle = "Parse WhatsApp chats, web-browser history and accounts from already-acquired app databases."

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.b_run = button("Extract app artifacts", self._run, True, "search")
        self.header_actions.addWidget(self.b_run)
        self.bar = QProgressBar()
        self.bar.hide()
        self.body.addWidget(self.bar)
        self._w = None
        self.body.addWidget(banner(
            "Scans acquired SQLite databases for well-known apps and extracts readable records. Only data the "
            "acquisition already captured is read — no device is contacted and nothing is bypassed. WhatsApp chats "
            "also appear on the Messages page. Re-running replaces this engine's previous output.", "info"))

        self.tabs = QTabWidget()
        self.wa = DataTable(["Time", "Direction", "Contact / group", "Message"])
        self.wa.activated_payload.connect(lambda iid: iid and ctx.show_item.emit(iid))
        self.hist = DataTable(["Time", "Browser", "Title", "URL", "Visits"])
        self.hist.activated_payload.connect(lambda iid: iid and ctx.show_item.emit(iid))
        self.accts = DataTable(["Account", "Type"])
        self.accts.activated_payload.connect(lambda iid: iid and ctx.show_item.emit(iid))
        self.tabs.addTab(self._wrap(self.wa), "WhatsApp")
        self.tabs.addTab(self._wrap(self.hist), "Browser history")
        self.tabs.addTab(self._wrap(self.accts), "Accounts")
        c, l = card()
        l.addWidget(self.tabs, 1)
        self.state = label("", "muted", wrap=True)
        l.addWidget(self.state)
        self.body.addWidget(c, 1)

    @staticmethod
    def _wrap(table) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(table)
        return w

    def _records(self, record_type):
        cid = self.ctx.case_id
        q = (select(EvidenceRecord, EvidenceItem).join(EvidenceItem, EvidenceRecord.item_id == EvidenceItem.id)
             .where(EvidenceItem.case_id == cid, EvidenceRecord.record_type == record_type)
             .order_by(EvidenceRecord.timestamp))
        return self.ctx.session.execute(q).all()

    def refresh(self) -> None:
        self.ctx.fresh()
        s, cid = self.ctx.session, self.ctx.case_id
        if not cid:
            for t in (self.wa, self.hist, self.accts):
                t.set_rows([])
            self.state.setText("No active case.")
            return
        wa = s.scalars(select(Message).where(Message.case_id == cid, Message.service == "WhatsApp")
                       .order_by(Message.timestamp)).all()
        self.wa.set_rows([[self.ctx.fmt(m.timestamp), m.direction, m.address or m.thread,
                           (m.body or "").replace("\n", " ⏎ ")] for m in wa],
                         [m.item_id for m in wa], resize=len(wa) < 1500)
        hist = self._records(BROWSER_RECORD)
        rows = []
        for rec, item in hist:
            d = json.loads(rec.data_json or "{}")
            rows.append([self.ctx.fmt(rec.timestamp), d.get("browser", ""), d.get("title", ""),
                         d.get("url", ""), d.get("visit_count")])
        self.hist.set_rows(rows, [item.id for _, item in hist], resize=len(rows) < 1500)
        accts = self._records(ACCOUNT_RECORD)
        self.accts.set_rows([[json.loads(r.data_json or "{}").get("name", ""),
                              json.loads(r.data_json or "{}").get("type", "")] for r, _ in accts],
                            [item.id for _, item in accts])
        self.b_run.setEnabled(self._w is None and self.ctx.can("evidence.view"))
        self.state.setText(f"WhatsApp: {len(wa)} · Browser history: {len(hist)} · Accounts: {len(accts)}. "
                           "Double-click a row to open the source evidence."
                           if (wa or hist or accts) else
                           "Nothing extracted yet. Run an acquisition, then click 'Extract app artifacts'.")

    def _run(self) -> None:
        if not self.require_case():
            return
        cid, uid, db, store = self.ctx.case_id, self.ctx.user.id, self.ctx.db, self.ctx.store

        def task(progress):
            s = db.session()
            try:
                return run_app_artifacts(s, store, cid, s.get(User, uid), progress)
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
        self.ctx.audit("analysis.app_artifacts", f"case:{self.ctx.case.case_number}",
                       {k: v for k, v in summary.items() if k != "sources"})
        self._finish()
        self.info(f"Extracted {summary['whatsapp_messages']} WhatsApp messages, {summary['browser_history']} "
                  f"browser records and {summary['accounts']} accounts from {summary['databases_examined']} databases.")
