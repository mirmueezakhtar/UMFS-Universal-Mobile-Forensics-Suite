"""Application-artifact extraction engine.

Runs over legitimately acquired material of one case and parses well-known app databases into readable
records: WhatsApp chats, web-browser history and device accounts. It only reads data the acquisition
already captured; it never contacts a device, roots, or bypasses anything.

Re-running is idempotent: the previous app-artifact output for the case is replaced.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Callable

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.acquisition.base import ingest_messages
from backend.core.timeutil import from_mac_absolute, from_unix
from backend.database.models import CustodyEvent, EvidenceItem, EvidenceRecord, Message, User
from backend.evidence.store import EvidenceStore, lp
from backend.recovery.sqlite_carver import is_sqlite

# WebKit/Chrome time is microseconds since 1601-01-01; this many seconds separate it from the Unix epoch.
_WEBKIT_OFFSET = 11644473600

BROWSER_RECORD = "browser_history"
ACCOUNT_RECORD = "account"


def _from_webkit(value) -> datetime | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    return from_unix(v / 1_000_000 - _WEBKIT_OFFSET)


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {r[1] for r in conn.execute(f"PRAGMA table_info('{table}')")}
    except sqlite3.DatabaseError:
        return set()


def _open(path) -> sqlite3.Connection | None:
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.text_factory = lambda b: b.decode("utf-8", "replace")
        return conn
    except sqlite3.Error:
        return None


# --------------------------------------------------------------------------- WhatsApp
def parse_whatsapp(conn: sqlite3.Connection) -> list[dict]:
    tables = _tables(conn)
    rows: list[dict] = []
    # Legacy schema: a single `messages` table.
    if "messages" in tables:
        c = _cols(conn, "messages")
        if {"key_remote_jid", "key_from_me", "data"} <= c:
            q = ("SELECT key_remote_jid, key_from_me, data, timestamp FROM messages "
                 "WHERE data IS NOT NULL AND data != ''")
            for jid, from_me, data, ts in conn.execute(q):
                rows.append(_wa_row(jid, from_me, data, ts))
    # Modern schema: `message` + `chat` + `jid`.
    elif {"message", "chat", "jid"} <= tables:
        mc = _cols(conn, "message")
        text_col = "text_data" if "text_data" in mc else ("data" if "data" in mc else None)
        if text_col and {"from_me", "chat_row_id", "timestamp"} <= mc:
            jc = _cols(conn, "jid")
            jid_expr = "j.raw_string" if "raw_string" in jc else "(j.user || '@' || j.server)"
            q = (f"SELECT {jid_expr}, m.from_me, m.{text_col}, m.timestamp FROM message m "
                 "JOIN chat c ON m.chat_row_id = c._id JOIN jid j ON c.jid_row_id = j._id "
                 f"WHERE m.{text_col} IS NOT NULL AND m.{text_col} != ''")
            try:
                for jid, from_me, data, ts in conn.execute(q):
                    rows.append(_wa_row(jid, from_me, data, ts))
            except sqlite3.DatabaseError:
                pass
    return rows


def _wa_row(jid, from_me, data, ts) -> dict:
    jid = jid or ""
    return {"service": "WhatsApp", "thread": jid, "address": jid.split("@")[0] if jid else "",
            "direction": "outgoing" if from_me else "incoming", "body": data or "",
            "timestamp": from_unix(ts), "source_record_id": ""}


# --------------------------------------------------------------------------- Browsers
def parse_chrome(conn: sqlite3.Connection) -> list[dict]:
    """Chrome / Android Chromium `urls` table (WebKit timestamps)."""
    if "urls" not in _tables(conn):
        return []
    c = _cols(conn, "urls")
    if not ({"url", "last_visit_time"} <= c):
        return []
    title = "title" if "title" in c else "url"
    visits = "visit_count" if "visit_count" in c else "0"
    out = []
    for url, ttl, vc, lvt in conn.execute(f"SELECT url, {title}, {visits}, last_visit_time FROM urls"):
        out.append({"url": url, "title": ttl, "visit_count": vc, "browser": "Chromium",
                    "timestamp": _from_webkit(lvt)})
    return out


def parse_safari(conn: sqlite3.Connection) -> list[dict]:
    """Safari History.db: history_items + history_visits (Mac-absolute timestamps)."""
    t = _tables(conn)
    if not ({"history_items", "history_visits"} <= t):
        return []
    tv = "title" if "title" in _cols(conn, "history_visits") else "NULL"
    q = (f"SELECT i.url, v.{tv}, v.visit_time FROM history_visits v "
         "JOIN history_items i ON v.history_item = i.id")
    out = []
    try:
        for url, ttl, vt in conn.execute(q):
            out.append({"url": url, "title": ttl, "visit_count": None, "browser": "Safari",
                        "timestamp": from_mac_absolute(vt)})
    except sqlite3.DatabaseError:
        return []
    return out


# --------------------------------------------------------------------------- Accounts
def parse_accounts(conn: sqlite3.Connection) -> list[dict]:
    """Android accounts.db: registered device accounts (name + type)."""
    if "accounts" not in _tables(conn):
        return []
    c = _cols(conn, "accounts")
    if not ({"name", "type"} <= c):
        return []
    return [{"name": n, "type": tp} for n, tp in conn.execute("SELECT name, type FROM accounts")]


# --------------------------------------------------------------------------- Engine
def run_app_artifacts(session: Session, store: EvidenceStore, case_id: int, user: User,
                      progress: Callable[[int, str], None] = lambda p, m: None) -> dict:
    summary = {"databases_examined": 0, "whatsapp_messages": 0, "browser_history": 0, "accounts": 0, "sources": []}

    item_ids = select(EvidenceItem.id).where(EvidenceItem.case_id == case_id)
    # Idempotent reset of this engine's prior output only.
    session.execute(delete(Message).where(Message.case_id == case_id, Message.service == "WhatsApp"))
    session.execute(delete(EvidenceRecord).where(EvidenceRecord.item_id.in_(item_ids),
                                                 EvidenceRecord.record_type.in_([BROWSER_RECORD, ACCOUNT_RECORD])))
    session.flush()

    items = session.scalars(select(EvidenceItem).where(EvidenceItem.case_id == case_id,
                                                       EvidenceItem.category != "encrypted")).all()
    total = len(items) or 1
    for i, item in enumerate(items):
        progress(int(100 * i / total), f"Examining {item.name}")
        if not is_sqlite(item.stored_path):
            continue
        work = store.analysis_copy(item)
        conn = _open(work)
        if conn is None:
            continue
        try:
            summary["databases_examined"] += 1
            wa = parse_whatsapp(conn)
            if wa:
                summary["whatsapp_messages"] += ingest_messages(_Ctx(session), item, wa)
                summary["sources"].append({"item": item.name, "artifact": "WhatsApp", "records": len(wa)})
            for parser, kind in ((parse_chrome, "Browser history"), (parse_safari, "Browser history")):
                recs = parser(conn)
                for r in recs:
                    ts = r.pop("timestamp", None)
                    session.add(EvidenceRecord(item_id=item.id, record_type=BROWSER_RECORD,
                                               data_json=json.dumps(r, default=str), timestamp=ts))
                if recs:
                    summary["browser_history"] += len(recs)
                    summary["sources"].append({"item": item.name, "artifact": kind, "records": len(recs)})
            accts = parse_accounts(conn)
            for r in accts:
                session.add(EvidenceRecord(item_id=item.id, record_type=ACCOUNT_RECORD,
                                           data_json=json.dumps(r, default=str), timestamp=None))
            if accts:
                summary["accounts"] += len(accts)
                summary["sources"].append({"item": item.name, "artifact": "Accounts", "records": len(accts)})
        finally:
            conn.close()

    session.add(CustodyEvent(case_id=case_id, actor_id=user.id, event_type="analysis",
                             description=f"App-artifact extraction: {summary['whatsapp_messages']} WhatsApp messages, "
                                         f"{summary['browser_history']} browser records, {summary['accounts']} accounts "
                                         f"from {summary['databases_examined']} databases."))
    session.commit()
    progress(100, "App-artifact extraction complete")
    return summary


class _Ctx:
    """Minimal shim so the shared ingest_messages helper can be reused outside an acquisition job."""
    def __init__(self, session: Session):
        self.session = session
