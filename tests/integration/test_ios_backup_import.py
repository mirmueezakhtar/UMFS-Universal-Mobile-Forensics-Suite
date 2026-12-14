"""End-to-end: import a synthetic iOS backup, verify parsed records, integrity, timeline and reports."""
import json
import os
import stat
from pathlib import Path

import pytest
from sqlalchemy import func, select

from backend.acquisition.manager import AcquisitionError, AcquisitionManager
from backend.database.models import (CallLog, Contact, CustodyEvent, EvidenceItem, MediaFile, Message, Report)
from backend.evidence.store import lp
from backend.reports.generator import export_csv, export_json, generate_pdf
from backend.timeline.builder import build_timeline
from tests.conftest import make_case
from tests.fixtures.synthetic_ios_backup import build_backup


def _run_import(env, tmp_path, encrypted=False, password=None):
    s, user = env["session"], env["user"]
    case = make_case(s, user)
    backup = build_backup(tmp_path / "src", encrypted=encrypted)
    mgr = AcquisitionManager(env["db"], env["store"], env["settings"])
    job = mgr.create_job(s, case=case, user=user, method="ios_backup_import", device_id=None,
                         authorization_id=None, options={"path": str(backup)})
    events = []
    secrets = {"backup_password": password} if password else None
    done = mgr.run(job.id, user.id, lambda p, m: events.append((p, m)), lambda: False, secrets)
    s.expire_all()
    return s, case, done, events


def test_import_parses_artifacts(env, tmp_path):
    s, case, job, events = _run_import(env, tmp_path)
    assert job.status == "completed", job.coverage_json
    assert s.scalar(select(func.count(Message.id))) == 2
    bodies = {m.body for m in s.scalars(select(Message))}
    assert "SYNTHETIC test message, with comma" in bodies
    contact = s.scalars(select(Contact)).one()
    assert contact.name == "Test Contact" and contact.email == "test.contact@example.invalid"
    calls = {c.call_type: c for c in s.scalars(select(CallLog))}
    assert calls["outgoing"].duration_seconds == 42 and "missed" in calls
    media = s.scalars(select(MediaFile)).one()
    assert media.camera_make == "SyntheticCam" and media.width == 32
    # Every preserved original is read-only and has an acquisition custody event.
    items = s.scalars(select(EvidenceItem)).all()
    assert items and all(not os.access(lp(i.stored_path), os.W_OK) for i in items)
    assert s.scalar(select(func.count(CustodyEvent.id)).where(CustodyEvent.event_type == "acquired")) == len(items)
    cov = json.loads(job.coverage_json)
    assert Path(cov["manifest"]["path"]).exists()
    # Device-side modification time comes from the MBFile record, never from the vault copy time.
    from datetime import datetime
    sms = s.scalars(select(EvidenceItem).where(EvidenceItem.category == "messages")).one()
    assert sms.source_modified == datetime(2024, 1, 1)


def test_integrity_verification_detects_change(env, tmp_path):
    s, case, job, _ = _run_import(env, tmp_path)
    item = s.scalars(select(EvidenceItem).where(EvidenceItem.category == "messages")).first()
    assert env["store"].verify(s, item, env["user"]).result == "match"
    os.chmod(lp(item.stored_path), stat.S_IREAD | stat.S_IWRITE)
    with open(lp(item.stored_path), "ab") as fh:
        fh.write(b"tamper")
    assert env["store"].verify(s, item, env["user"]).result == "mismatch"


def test_encrypted_backup_is_preserved_but_not_parsed(env, tmp_path):
    s, case, job, _ = _run_import(env, tmp_path, encrypted=True)
    assert job.status == "completed"
    cov = json.loads(job.coverage_json)
    skipped = [x for x in cov["sources"] if x["status"] == "skipped"]
    assert skipped and "encrypted" in skipped[0]["detail"].lower()
    assert s.scalar(select(func.count(Message.id))) == 0


def test_encrypted_backup_decrypts_with_owner_password(env, tmp_path):
    from tests.fixtures.synthetic_ios_backup import SYNTHETIC_PASSWORD
    s, case, job, _ = _run_import(env, tmp_path, encrypted=True, password=SYNTHETIC_PASSWORD)
    assert job.status == "completed", job.coverage_json
    bodies = {m.body for m in s.scalars(select(Message))}
    assert "SYNTHETIC test message, with comma" in bodies
    assert s.scalars(select(Contact)).one().name == "Test Contact"
    media = s.scalars(select(MediaFile)).one()
    assert media.camera_make == "SyntheticCam"
    enc = s.scalars(select(EvidenceItem).where(EvidenceItem.category == "encrypted")).all()
    assert len(enc) == 4
    from backend.database.models import EvidenceRelationship
    assert s.scalar(select(func.count(EvidenceRelationship.id))
                    .where(EvidenceRelationship.relation == "decrypted_from")) == 4
    # The password is never persisted.
    assert SYNTHETIC_PASSWORD not in job.options_json
    from backend.database.models import AuditLog
    assert not any(SYNTHETIC_PASSWORD in (a.details or "") for a in s.scalars(select(AuditLog)))


def test_encrypted_backup_wrong_password(env, tmp_path):
    s, case, job, _ = _run_import(env, tmp_path, encrypted=True, password="not-the-password")
    cov = json.loads(job.coverage_json)
    failed = [x for x in cov["sources"] if x["status"] == "failed"]
    assert failed and "Incorrect backup password" in failed[0]["detail"]
    assert s.scalar(select(func.count(Message.id))) == 0


def test_timeline_and_reports(env, tmp_path):
    s, case, job, _ = _run_import(env, tmp_path)
    tl = build_timeline(s, case.id)
    kinds = {e.kind for e in tl}
    assert {"message", "call", "media_captured", "backup"} <= kinds
    assert [e.timestamp for e in tl] == sorted(e.timestamp for e in tl)
    out = tmp_path / "reports"
    out.mkdir()
    generate_pdf(s, case, env["user"], out / "r.pdf")
    export_csv(s, case, env["user"], out / "r.csv")
    export_json(s, case, env["user"], out / "r.json")
    assert (out / "r.pdf").read_bytes().startswith(b"%PDF")
    assert s.scalar(select(func.count(Report.id))) == 3
    data = json.loads((out / "r.json").read_text(encoding="utf-8"))
    assert data["case"]["number"] == "CASE-001" and data["evidence"]


def test_device_acquisition_requires_authorization(env):
    s, user = env["session"], env["user"]
    case = make_case(s, user, "CASE-002")
    mgr = AcquisitionManager(env["db"], env["store"], env["settings"])
    with pytest.raises(AcquisitionError, match="authorization"):
        mgr.create_job(s, case=case, user=user, method="android_adb_logical", device_id=1, authorization_id=None,
                       options={})


def test_export_writes_manifest(env, tmp_path):
    s, case, job, _ = _run_import(env, tmp_path)
    items = s.scalars(select(EvidenceItem).limit(2)).all()
    m = env["store"].export(s, items, tmp_path / "export", env["user"], "Lab 2", "peer review")
    data = json.loads(m.read_text())
    assert all(x["match"] for x in data["items"]) and len(data["items"]) == 2


def test_deleted_evidence_engine_historical_and_duplicates(env, tmp_path):
    from backend.database.models import RecoveryCandidate
    from backend.recovery.engine import run_recovery
    s, user = env["session"], env["user"]
    case = make_case(s, user, "CASE-HIST")
    mgr = AcquisitionManager(env["db"], env["store"], env["settings"])
    for name, older in (("old", True), ("new", False)):
        backup = build_backup(tmp_path / name, older=older)
        job = mgr.create_job(s, case=case, user=user, method="ios_backup_import", device_id=None,
                             authorization_id=None, options={"path": str(backup)})
        mgr.run(job.id, user.id, lambda p, m: None, lambda: False)
    s.expire_all()
    summary = run_recovery(s, env["store"], case.id, user)
    s.expire_all()
    hist = s.scalars(select(Message).where(Message.classification == "historical")).all()
    assert [m.body for m in hist] == ["SYNTHETIC message only in the older backup"]
    assert summary["historical_files"] == 1  # IMG_0000.JPG only in the older backup
    assert summary["duplicate_links"] >= 4   # unchanged files are byte-identical across backups
    assert summary["databases_examined"] >= 6
    # Idempotent re-run.
    run_recovery(s, env["store"], case.id, user)
    s.expire_all()
    assert s.scalar(select(func.count(RecoveryCandidate.id)).where(
        RecoveryCandidate.classification == "historical")) == summary["historical_records"] + summary["historical_files"]
