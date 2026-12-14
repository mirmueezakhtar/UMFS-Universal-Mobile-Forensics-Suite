"""Tamper-evident (hash-chained) audit logging."""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.timeutil import utcnow
from backend.database.models import AuditLog, User

GENESIS = "0" * 64
_lock = threading.Lock()


def _digest(prev_hash: str, timestamp: str, user_id, username: str, action: str, target: str, details: str) -> str:
    payload = json.dumps([prev_hash, timestamp, user_id, username, action, target, details],
                         ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def audit(session: Session, user: User | None, action: str, target: str = "", details: str | dict = "") -> AuditLog:
    """Append an entry and commit it immediately."""
    if isinstance(details, dict):
        details = json.dumps(details, ensure_ascii=False, sort_keys=True, default=str)
    with _lock:
        last = session.scalar(select(AuditLog).order_by(AuditLog.id.desc()).limit(1))
        prev = last.entry_hash if last else GENESIS
        ts = utcnow()
        uid = user.id if user else None
        uname = user.username if user else "system"
        entry = AuditLog(timestamp=ts, user_id=uid, username=uname, action=action, target=target, details=details,
                         prev_hash=prev,
                         entry_hash=_digest(prev, ts.isoformat(), uid, uname, action, target, details))
        session.add(entry)
        session.commit()
    return entry


@dataclass
class ChainResult:
    ok: bool
    checked: int
    first_bad_id: int | None = None
    message: str = ""


def verify_chain(session: Session) -> ChainResult:
    prev = GENESIS
    count = 0
    for e in session.scalars(select(AuditLog).order_by(AuditLog.id)):
        count += 1
        if e.prev_hash != prev:
            return ChainResult(False, count, e.id, f"Entry {e.id}: link to previous entry is broken (entry removed or reordered).")
        expected = _digest(e.prev_hash, e.timestamp.isoformat(), e.user_id, e.username, e.action, e.target, e.details)
        if expected != e.entry_hash:
            return ChainResult(False, count, e.id, f"Entry {e.id}: contents were modified after being written.")
        prev = e.entry_hash
    return ChainResult(True, count, None, f"All {count} audit entries verified.")
