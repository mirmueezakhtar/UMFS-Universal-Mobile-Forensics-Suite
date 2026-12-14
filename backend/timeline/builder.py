"""Unified forensic timeline built only from timestamps that actually exist in acquired evidence."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database.models import BackupSnapshot, CallLog, EvidenceItem, MediaFile, Message

EVENT_KINDS = {
    "message": "Message",
    "call": "Call",
    "media_captured": "Media captured (EXIF)",
    "file_modified": "File modified",
    "backup": "Backup created",
    "acquired": "Evidence acquired",
}


@dataclass
class TimelineEvent:
    timestamp: datetime
    kind: str
    title: str
    detail: str
    source: str
    item_id: int | None
    timezone_note: str = "Absolute (UTC-based)"


def build_timeline(session: Session, case_id: int, kinds: set[str] | None = None,
                   start: datetime | None = None, end: datetime | None = None) -> list[TimelineEvent]:
    kinds = kinds or set(EVENT_KINDS)
    ev: list[TimelineEvent] = []

    def within(ts):
        return ts is not None and (start is None or ts >= start) and (end is None or ts <= end)

    if "message" in kinds:
        for m in session.scalars(select(Message).where(Message.case_id == case_id, Message.timestamp.is_not(None))):
            if within(m.timestamp):
                ev.append(TimelineEvent(m.timestamp, "message", f"{m.service} {m.direction} · {m.address}",
                                        (m.body or "")[:200], m.item.device_path, m.item_id))
    if "call" in kinds:
        for c in session.scalars(select(CallLog).where(CallLog.case_id == case_id, CallLog.timestamp.is_not(None))):
            if within(c.timestamp):
                dur = f"{c.duration_seconds}s" if c.duration_seconds is not None else "duration n/a"
                ev.append(TimelineEvent(c.timestamp, "call", f"Call {c.call_type} · {c.number}",
                                        f"{c.name} {dur}".strip(), c.item.device_path, c.item_id))
    if "media_captured" in kinds:
        q = (select(MediaFile).join(EvidenceItem, MediaFile.item_id == EvidenceItem.id)
             .where(EvidenceItem.case_id == case_id, MediaFile.captured_at.is_not(None)))
        for mf in session.scalars(q):
            if within(mf.captured_at):
                cam = " ".join(x for x in (mf.camera_make, mf.camera_model) if x)
                ev.append(TimelineEvent(mf.captured_at, "media_captured", f"Photo taken · {mf.item.name}", cam,
                                        mf.item.device_path, mf.item_id,
                                        timezone_note="Camera local time (EXIF has no zone)"))
    if "file_modified" in kinds or "acquired" in kinds:
        for it in session.scalars(select(EvidenceItem).where(EvidenceItem.case_id == case_id)):
            if "file_modified" in kinds and within(it.source_modified):
                ev.append(TimelineEvent(it.source_modified, "file_modified", f"File modified · {it.name}",
                                        it.category, it.device_path, it.id))
            if "acquired" in kinds and within(it.acquired_at):
                ev.append(TimelineEvent(it.acquired_at, "acquired", f"Acquired · {it.name}", it.sha256[:16] + "…",
                                        it.device_path, it.id))
    if "backup" in kinds:
        for b in session.scalars(select(BackupSnapshot).where(BackupSnapshot.case_id == case_id)):
            if within(b.backup_date):
                ev.append(TimelineEvent(b.backup_date, "backup", f"Backup · {b.device_name}",
                                        f"iOS {b.product_version}{' (encrypted)' if b.encrypted else ''}", b.path, None))
    ev.sort(key=lambda e: e.timestamp)
    return ev
