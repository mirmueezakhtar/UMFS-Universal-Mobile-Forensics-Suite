"""Shared acquisition plumbing: job context, per-source bookkeeping and record ingestion."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from sqlalchemy.orm import Session

from backend.analysis.media import image_metadata
from backend.core.timeutil import utcnow
from backend.database.models import (AcquisitionJob, AcquisitionSource, CallLog, Contact, EvidenceItem, MediaFile,
                                     Message)
from backend.evidence.store import EvidenceStore

log = logging.getLogger(__name__)

ProgressFn = Callable[[int, str], None]


class Cancelled(Exception):
    pass


@dataclass
class JobContext:
    session: Session
    store: EvidenceStore
    job: AcquisitionJob
    actor_id: int
    job_dir: Path
    progress: ProgressFn
    should_cancel: Callable[[], bool]
    exiftool: str | None = None

    def log(self, msg: str) -> None:
        log.info("[job %s] %s", self.job.uid, msg)
        with open(self.job_dir / "logs" / "acquisition.log", "a", encoding="utf-8") as fh:
            fh.write(f"{utcnow().isoformat()}Z  {msg}\n")

    def check_cancel(self) -> None:
        if self.should_cancel():
            raise Cancelled()

    def begin_source(self, name: str, source_type: str, locator: str) -> AcquisitionSource:
        self.check_cancel()
        src = AcquisitionSource(job_id=self.job.id, name=name, source_type=source_type, locator=locator,
                                status="running", started_at=utcnow())
        self.session.add(src)
        self.session.flush()
        self.log(f"BEGIN {name} [{locator}]")
        return src

    def end_source(self, src: AcquisitionSource, status: str, detail: str = "", items: int = 0,
                   records: int = 0) -> None:
        src.status, src.detail, src.items_count, src.records_count = status, detail, items, records
        src.completed_at = utcnow()
        self.session.commit()
        self.log(f"END {src.name}: {status} items={items} records={records} {detail}")


def ingest_contacts(ctx: JobContext, item: EvidenceItem, rows: list[dict], classification: str = "existing") -> int:
    for r in rows:
        ctx.session.add(Contact(case_id=item.case_id, item_id=item.id, classification=classification,
                                source_record_id=r.get("source_record_id", ""), name=r.get("name", ""),
                                phone=r.get("phone", ""), email=r.get("email", ""),
                                organization=r.get("organization", ""), raw_json=json.dumps(r, default=str)))
    return len(rows)


def ingest_messages(ctx: JobContext, item: EvidenceItem, rows: list[dict], classification: str = "existing") -> int:
    for r in rows:
        ctx.session.add(Message(case_id=item.case_id, item_id=item.id, classification=classification,
                                source_record_id=r.get("source_record_id", ""), service=r.get("service", "SMS"),
                                thread=r.get("thread", ""), address=r.get("address", ""),
                                direction=r.get("direction", ""), body=r.get("body", ""),
                                timestamp=r.get("timestamp"), read=r.get("read"),
                                raw_json=json.dumps(r, default=str)))
    return len(rows)


def ingest_calls(ctx: JobContext, item: EvidenceItem, rows: list[dict], classification: str = "existing") -> int:
    for r in rows:
        ctx.session.add(CallLog(case_id=item.case_id, item_id=item.id, classification=classification,
                                source_record_id=r.get("source_record_id", ""), number=r.get("number", ""),
                                name=r.get("name", ""), call_type=r.get("call_type", ""),
                                timestamp=r.get("timestamp"), duration_seconds=r.get("duration_seconds"),
                                raw_json=json.dumps(r, default=str)))
    return len(rows)


def ingest_media(ctx: JobContext, item: EvidenceItem) -> None:
    if item.category not in ("image", "video", "audio"):
        return
    path = Path(item.stored_path)
    if item.category == "image":
        md = image_metadata(path)
        mf = MediaFile(item_id=item.id, media_type="image", width=md["width"], height=md["height"],
                       captured_at=md["captured_at"], camera_make=md["camera_make"], camera_model=md["camera_model"],
                       latitude=md["latitude"], longitude=md["longitude"],
                       metadata_json=json.dumps(md["tags"], default=str))
    else:
        mf = MediaFile(item_id=item.id, media_type=item.category)
    ctx.session.add(mf)
