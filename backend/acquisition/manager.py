"""Acquisition Manager: creates jobs, enforces authorization, dispatches to platform adapters, summarizes coverage."""
from __future__ import annotations

import json
import logging
import traceback
from pathlib import Path
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core import tools
from backend.core.config import Settings
from backend.core.timeutil import utcnow
from backend.database.models import (AcquisitionJob, AcquisitionSource, Authorization, Case, CustodyEvent,
                                     EvidenceItem, User)
from backend.database.session import Database
from backend.devices.android.adb import AdbClient
from backend.devices.ios.lockdown import IosClient
from backend.evidence.store import EvidenceStore, sha256_file
from backend.security.audit import audit

from .android_logical import AndroidLogicalAcquisition
from .base import Cancelled, JobContext
from .ios_backup import IosBackupAcquisition

log = logging.getLogger(__name__)

# method -> (category, needs connected device, description)
METHODS = {
    "android_adb_logical": ("logical", True, "Android logical acquisition via authorized ADB"),
    "android_mtp_media": ("logical", True, "Android media acquisition over MTP (File transfer mode)"),
    "ios_backup": ("backup", True, "iOS full local backup via idevicebackup2"),
    "ios_backup_import": ("backup", False, "Import of an existing iOS backup folder"),
}

LIMITATIONS = {
    "android_adb_logical": [
        "Only data exposed to the adb shell user is acquired; private app storage (/data/data) is not accessible.",
        "Content-provider access varies by Android version and OEM; refused providers are listed as failed sources.",
        "No deleted-data recovery from flash storage is possible through logical acquisition.",
    ],
    "android_mtp_media": [
        "MTP exposes only shared storage media and documents; contacts, SMS, call logs and private app data are not "
        "accessible this way. Use authorized ADB or a backup for those.",
        "The acquisition reflects files the owner's File-transfer session makes visible; it is not a full file system.",
        "No deleted-data recovery is possible over MTP.",
    ],
    "ios_backup": [
        "Backup contents are limited to what iOS and individual apps include in local backups.",
        "Encrypted backups are analyzed only with the owner-provided backup password (never guessed or bypassed).",
        "Unallocated / deleted flash data is not included in backups.",
    ],
    "ios_backup_import": [
        "The imported backup reflects the device at the backup date, not its current state.",
        "Provenance of the imported folder must be documented by the examiner.",
    ],
}


class AcquisitionError(Exception):
    pass


class AcquisitionManager:
    def __init__(self, db: Database, store: EvidenceStore, settings: Settings):
        self.db, self.store, self.settings = db, store, settings

    # ------------------------------------------------------------ creation
    def create_job(self, session: Session, *, case: Case, user: User, method: str, device_id: int | None,
                   authorization_id: int | None, options: dict) -> AcquisitionJob:
        if method not in METHODS:
            raise AcquisitionError(f"Unknown acquisition method {method}")
        if not user.has("device.acquire"):
            raise AcquisitionError("Your role is not permitted to run acquisitions.")
        if case.status != "open":
            raise AcquisitionError("Acquisitions can only be added to open cases.")
        category, needs_device, _ = METHODS[method]
        if needs_device:
            if device_id is None:
                raise AcquisitionError("Select a connected device.")
            auth = session.get(Authorization, authorization_id) if authorization_id else None
            if auth is None or auth.device_id != device_id or auth.case_id != case.id:
                raise AcquisitionError("A recorded legal authorization for this device and case is required "
                                       "before acquisition.")
            if auth.valid_until and auth.valid_until < utcnow():
                raise AcquisitionError("The recorded authorization has expired.")
        job = AcquisitionJob(case_id=case.id, device_id=device_id, authorization_id=authorization_id,
                             category=category, method=method, options_json=json.dumps(options),
                             examiner_id=user.id, status="pending")
        session.add(job)
        session.flush()
        job.output_dir = str(self.store.job_root(case.case_number, job.uid))
        session.commit()
        audit(session, user, "acquisition.created", f"job:{job.uid}",
              {"case": case.case_number, "method": method, "device_id": device_id, "authorization_id": authorization_id})
        return job

    # ------------------------------------------------------------ execution (runs in a worker thread)
    def run(self, job_id: int, user_id: int, progress: Callable[[int, str], None],
            should_cancel: Callable[[], bool], secrets: dict | None = None) -> AcquisitionJob:
        """secrets: in-memory only values (e.g. backup_password); never persisted or logged."""
        secrets = secrets or {}
        session = self.db.session()
        try:
            job = session.get(AcquisitionJob, job_id)
            user = session.get(User, user_id)
            case = session.get(Case, job.case_id)
            job.status, job.started_at = "running", utcnow()
            session.commit()
            audit(session, user, "acquisition.started", f"job:{job.uid}", {"method": job.method})
            ctx = JobContext(session=session, store=self.store, job=job, actor_id=user.id,
                             job_dir=Path(job.output_dir), progress=progress, should_cancel=should_cancel,
                             exiftool=tools.find_exiftool(self.settings))
            ctx.log(f"Acquisition {job.uid} started by {user.username} for case {case.case_number} ({job.method})")
            options = json.loads(job.options_json or "{}")
            try:
                self._dispatch(ctx, job, options, secrets)
                session.commit()
            except Cancelled:
                session.commit()
                job.status, job.error = "cancelled", "Cancelled by examiner."
                ctx.log("Cancelled by examiner")
            except Exception as exc:
                session.rollback()
                log.exception("Acquisition %s failed", job.uid)
                job.status, job.error = "failed", f"{exc}\n{traceback.format_exc(limit=3)}"
                ctx.log(f"FAILED: {exc}")
            job.completed_at = utcnow()
            self._finalize(session, ctx, job)
            session.commit()
            audit(session, user, "acquisition.finished", f"job:{job.uid}",
                  {"status": job.status, "coverage": json.loads(job.coverage_json)["totals"]})
            return job
        finally:
            session.close()

    def _dispatch(self, ctx: JobContext, job: AcquisitionJob, options: dict, secrets: dict) -> None:
        password = secrets.get("backup_password") or None
        if job.method == "android_adb_logical":
            adb = AdbClient(tools.find_adb(self.settings))
            if not adb.available:
                raise AcquisitionError("adb not found")
            AndroidLogicalAcquisition(ctx, adb, job.device.serial, options).run()
        elif job.method == "android_mtp_media":
            from .android_mtp import MtpMediaAcquisition
            MtpMediaAcquisition(ctx, job.device.serial, options).run()
        elif job.method == "ios_backup":
            client = IosClient(self.settings)
            IosBackupAcquisition(ctx, client=client, udid=job.device.serial, password=password).run()
        elif job.method == "ios_backup_import":
            IosBackupAcquisition(ctx, import_path=options["path"], password=password).run()

    def _finalize(self, session: Session, ctx: JobContext, job: AcquisitionJob) -> None:
        sources = session.scalars(select(AcquisitionSource).where(AcquisitionSource.job_id == job.id)).all()
        for s in sources:
            if s.status == "running":
                s.status, s.detail = "failed", (s.detail or "Interrupted before completion.")
        statuses = [s.status for s in sources]
        if job.status == "running":
            if statuses and all(s in ("success", "skipped") for s in statuses):
                job.status = "completed"
            elif any(s in ("success", "partial") for s in statuses):
                job.status = "partial"
            else:
                job.status = "failed"
                job.error = job.error or "No source could be acquired."
        items = session.scalars(select(EvidenceItem).where(EvidenceItem.job_id == job.id)).all()
        coverage = {
            "sources": [{"name": s.name, "type": s.source_type, "status": s.status, "items": s.items_count,
                         "records": s.records_count, "detail": s.detail} for s in sources],
            "totals": {"sources": len(sources),
                       "succeeded": statuses.count("success"), "partial": statuses.count("partial"),
                       "failed": statuses.count("failed"), "skipped": statuses.count("skipped"),
                       "evidence_items": len(items), "bytes": sum(i.size for i in items),
                       "records": sum(s.records_count for s in sources)},
            "limitations": LIMITATIONS.get(job.method, []),
        }
        # Evidence manifest: every preserved file and its SHA-256, itself hashed.
        manifest = {"job_uid": job.uid, "case_id": job.case_id, "method": job.method,
                    "started_at": job.started_at.isoformat() + "Z" if job.started_at else None,
                    "completed_at": job.completed_at.isoformat() + "Z" if job.completed_at else None,
                    "items": [{"uid": i.uid, "device_path": i.device_path, "stored_path": i.stored_path,
                               "size": i.size, "sha256": i.sha256} for i in items]}
        mpath = Path(job.output_dir) / "evidence_manifest.json"
        mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        coverage["manifest"] = {"path": str(mpath), "sha256": sha256_file(mpath)}
        job.coverage_json = json.dumps(coverage)
        session.add(CustodyEvent(case_id=job.case_id, job_id=job.id, event_type="acquisition_completed",
                                 actor_id=ctx.actor_id,
                                 description=f"{job.method} {job.status}: {len(items)} items; manifest SHA-256 "
                                             f"{coverage['manifest']['sha256']}"))
        ctx.log(f"Finished with status {job.status}; manifest {mpath} sha256={coverage['manifest']['sha256']}")
