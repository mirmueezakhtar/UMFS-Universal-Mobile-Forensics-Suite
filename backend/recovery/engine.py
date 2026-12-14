"""Deleted Evidence Analysis engine.

Runs over legitimately acquired material of one case and produces classified results:
  * deleted_remnant: byte-level remnants carved from SQLite freelist pages, freeblocks, unallocated
                     space and stale WAL frames (text not present in any live row)
  * historical:      records/files present in an older acquisition or backup of the same device but
                     absent from the most recent one
  * unverified:      files whose content signature does not match their extension
Duplicates (identical SHA-256) are linked with evidence relationships.
Re-running is idempotent: previous engine output for the case is replaced.
"""
from __future__ import annotations

import json
from collections import defaultdict
from typing import Callable

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from backend.database.models import (AcquisitionJob, BackupSnapshot, CallLog, Contact, CustodyEvent, EvidenceItem,
                                     EvidenceRelationship, Message, RecoveryCandidate, User)
from backend.evidence.store import EvidenceStore, lp

from . import signatures
from .sqlite_carver import carve, is_sqlite

SKIP_CATEGORIES = {"encrypted"}


def _device_key(session: Session, job: AcquisitionJob) -> str | None:
    if job.device is not None:
        return f"udid:{job.device.serial}" if job.device.platform == "ios" else f"dev:{job.device_id}"
    snap = session.scalar(select(BackupSnapshot).where(BackupSnapshot.job_id == job.id))
    if snap:
        udid = json.loads(snap.info_json or "{}").get("udid")
        if udid:
            return f"udid:{udid}"
    return None


def _acq_time(session: Session, job: AcquisitionJob):
    snap = session.scalar(select(BackupSnapshot).where(BackupSnapshot.job_id == job.id))
    return (snap.backup_date if snap and snap.backup_date else None) or job.started_at


def run_recovery(session: Session, store: EvidenceStore, case_id: int, user: User,
                 progress: Callable[[int, str], None] = lambda p, m: None) -> dict:
    summary = {"databases_examined": 0, "deleted_remnants": 0, "historical_records": 0, "historical_files": 0,
               "signature_mismatches": 0, "duplicate_links": 0, "carving": []}

    # Reset previous engine output for an idempotent re-run.
    session.execute(delete(RecoveryCandidate).where(RecoveryCandidate.case_id == case_id))
    item_ids = select(EvidenceItem.id).where(EvidenceItem.case_id == case_id)
    session.execute(delete(EvidenceRelationship).where(EvidenceRelationship.relation == "duplicate_of",
                                                       EvidenceRelationship.child_item_id.in_(item_ids)))
    for model in (Message, Contact, CallLog, EvidenceItem):
        session.execute(update(model).where(model.case_id == case_id, model.classification == "historical")
                        .values(classification="existing"))
    session.flush()

    items = session.scalars(select(EvidenceItem).where(EvidenceItem.case_id == case_id)).all()

    # 1. SQLite carving ------------------------------------------------------------
    dbs = [i for i in items if i.category not in SKIP_CATEGORIES and is_sqlite(i.stored_path)]
    for n, it in enumerate(dbs, 1):
        progress(int(50 * n / max(len(dbs), 1)), f"Carving SQLite: {it.name}")
        work = store.analysis_copy(it)
        try:
            frags, stats = carve(work)
        except Exception as exc:
            summary["carving"].append({"item": it.uid, "name": it.name, "error": str(exc)})
            continue
        summary["databases_examined"] += 1
        summary["carving"].append({"item": it.uid, "name": it.name, **stats})
        for f in frags:
            where = "the -wal file" if f.region == "wal_stale" else "the database file"
            session.add(RecoveryCandidate(
                case_id=case_id, item_id=it.id, classification="deleted_remnant",
                record_type=f"sqlite_{f.region}_fragment", description=f.text[:1000],
                source_reference=f"{it.device_path} · {f.region} page {f.page} · offset {f.offset} in {where}",
                data_json=json.dumps({"region": f.region, "page": f.page, "offset": f.offset,
                                      "source_sha256": it.sha256,
                                      "note": "Text fragment no longer present in live rows; the row it belonged "
                                              "to is not asserted."})))
        summary["deleted_remnants"] += len(frags)

    # 2. Historical comparison across acquisitions of the same device -----------------
    progress(60, "Comparing acquisitions / backups of the same device")
    jobs = session.scalars(select(AcquisitionJob).where(AcquisitionJob.case_id == case_id,
                                                        AcquisitionJob.status.in_(("completed", "partial")))).all()
    groups: dict[str, list[AcquisitionJob]] = defaultdict(list)
    for j in jobs:
        k = _device_key(session, j)
        if k:
            groups[k].append(j)
    record_kinds = [
        (Message, "message", lambda m: (m.service, m.address, m.timestamp, m.body),
         lambda m: f"{m.direction} {m.address} {m.timestamp}: {(m.body or '')[:200]}"),
        (Contact, "contact", lambda c: (c.name, c.phone, c.email), lambda c: f"{c.name} {c.phone} {c.email}".strip()),
        (CallLog, "call", lambda c: (c.number, c.timestamp, c.call_type),
         lambda c: f"{c.call_type} {c.number} {c.timestamp}"),
    ]
    for key, js in groups.items():
        if len(js) < 2:
            continue
        js.sort(key=lambda j: _acq_time(session, j) or j.started_at)
        latest = js[-1]
        for model, kind, keyfn, descfn in record_kinds:
            rows = session.execute(select(model, EvidenceItem.job_id).join(EvidenceItem, model.item_id == EvidenceItem.id)
                                   .where(model.case_id == case_id)).all()
            current = {keyfn(r) for r, jid in rows if jid == latest.id}
            for r, jid in rows:
                if jid != latest.id and jid in {j.id for j in js} and keyfn(r) not in current:
                    r.classification = "historical"
                    session.add(RecoveryCandidate(
                        case_id=case_id, item_id=r.item_id, classification="historical", record_type=kind,
                        description=descfn(r),
                        source_reference=f"Present in acquisition {session.get(AcquisitionJob, jid).uid[:12]}, absent "
                                         f"from the latest acquisition {latest.uid[:12]} of the same device"))
                    summary["historical_records"] += 1
        latest_paths = {i.device_path for i in items if i.job_id == latest.id}
        for i in items:
            if i.job_id != latest.id and i.job_id in {j.id for j in js} and i.category not in ("backup", "encrypted") \
                    and i.device_path not in latest_paths:
                i.classification = "historical"
                summary["historical_files"] += 1
                session.add(RecoveryCandidate(
                    case_id=case_id, item_id=i.id, classification="historical", record_type="file",
                    description=f"{i.name} ({i.category})",
                    source_reference=f"{i.device_path} — not present in the latest acquisition {latest.uid[:12]}"))

    # 3. Duplicates -----------------------------------------------------------------------
    progress(75, "Linking duplicates")
    first_by_hash: dict[str, EvidenceItem] = {}
    for it in sorted(items, key=lambda i: i.id):
        if it.size == 0 or it.category in ("backup", "encrypted"):
            continue
        if it.sha256 in first_by_hash:
            session.add(EvidenceRelationship(parent_item_id=first_by_hash[it.sha256].id, child_item_id=it.id,
                                             relation="duplicate_of"))
            summary["duplicate_links"] += 1
        else:
            first_by_hash[it.sha256] = it

    # 4. File signatures -------------------------------------------------------------------
    progress(85, "Checking file signatures")
    for it in items:
        if it.category in SKIP_CATEGORIES or it.size == 0:
            continue
        try:
            with open(lp(it.stored_path), "rb") as fh:
                head = fh.read(32)
        except OSError:
            continue
        expected, found = signatures.check(it.name, head)
        if expected:
            summary["signature_mismatches"] += 1
            session.add(RecoveryCandidate(
                case_id=case_id, item_id=it.id, classification="unverified", record_type="signature_mismatch",
                description=f"{it.name}: extension suggests {expected}, content signature is {found or 'unknown'}",
                source_reference=it.device_path))

    session.add(CustodyEvent(case_id=case_id, event_type="analysis_deleted_evidence", actor_id=user.id,
                             description=json.dumps({k: v for k, v in summary.items() if k != "carving"})))
    session.commit()
    progress(100, "Deleted-evidence analysis finished")
    return summary
