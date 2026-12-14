"""SQLAlchemy ORM models for the UMFS case database.

All datetimes are naive UTC (see backend.core.timeutil).
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Table, Text,
                        UniqueConstraint)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from backend.core.timeutil import utcnow


def new_uid() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------- users & access
role_permissions = Table(
    "role_permissions", Base.metadata,
    Column("role_id", ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_id", ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
)

case_access = Table(
    "case_access", Base.metadata,
    Column("case_id", ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    permissions: Mapped[list["Permission"]] = relationship(secondary=role_permissions, lazy="selectin")


class Permission(Base):
    __tablename__ = "permissions"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    full_name: Mapped[str] = mapped_column(String(128))
    badge_id: Mapped[str] = mapped_column(String(64), default="")
    password_hash: Mapped[str] = mapped_column(String(256))
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_login: Mapped[datetime | None] = mapped_column(DateTime)
    role: Mapped[Role] = relationship(lazy="selectin")

    def has(self, perm: str) -> bool:
        return any(p.code == perm for p in self.role.permissions)


# ---------------------------------------------------------------- cases & devices
class Case(Base):
    __tablename__ = "cases"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_number: Mapped[str] = mapped_column(String(64), unique=True)
    title: Mapped[str] = mapped_column(String(256))
    description: Mapped[str] = mapped_column(Text, default="")
    agency: Mapped[str] = mapped_column(String(256), default="")
    status: Mapped[str] = mapped_column(String(32), default="open")  # open / closed / archived
    lead_investigator_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    lead_investigator: Mapped[User] = relationship(lazy="selectin")
    members: Mapped[list[User]] = relationship(secondary=case_access, lazy="selectin")


class Device(Base):
    __tablename__ = "devices"
    __table_args__ = (UniqueConstraint("platform", "serial"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(16))  # android / ios
    serial: Mapped[str] = mapped_column(String(128))
    manufacturer: Mapped[str] = mapped_column(String(128), default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    os_version: Mapped[str] = mapped_column(String(64), default="")
    details_json: Mapped[str] = mapped_column(Text, default="{}")
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class DeviceSession(Base):
    __tablename__ = "device_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    connected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    disconnected_at: Mapped[datetime | None] = mapped_column(DateTime)
    connection_state: Mapped[str] = mapped_column(String(32), default="")
    device: Mapped[Device] = relationship(lazy="selectin")


class Authorization(Base):
    """Legal / owner authorization recorded before any acquisition is allowed."""
    __tablename__ = "authorizations"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"))
    authority_type: Mapped[str] = mapped_column(String(64))  # warrant / owner_consent / court_order / corporate_policy
    reference: Mapped[str] = mapped_column(String(256))
    granted_by: Mapped[str] = mapped_column(String(256))
    scope: Mapped[str] = mapped_column(Text, default="")
    valid_until: Mapped[datetime | None] = mapped_column(DateTime)
    recorded_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    device: Mapped[Device] = relationship(lazy="selectin")


class AcquisitionCapability(Base):
    __tablename__ = "acquisition_capabilities"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    assessed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    category: Mapped[str] = mapped_column(String(32))  # logical / backup / advanced
    name: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32))  # available / requires_action / unavailable / not_supported
    reason: Mapped[str] = mapped_column(Text, default="")


class AcquisitionJob(Base):
    __tablename__ = "acquisition_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(32), unique=True, default=new_uid)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"))
    authorization_id: Mapped[int | None] = mapped_column(ForeignKey("authorizations.id"))
    category: Mapped[str] = mapped_column(String(32))  # logical / backup / advanced
    method: Mapped[str] = mapped_column(String(64))  # android_adb_logical / ios_backup / ios_backup_import
    options_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(32), default="pending")  # pending/running/completed/partial/failed/cancelled
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    output_dir: Mapped[str] = mapped_column(Text, default="")
    coverage_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str] = mapped_column(Text, default="")
    examiner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    device: Mapped[Device | None] = relationship(lazy="selectin")


class AcquisitionSource(Base):
    """One acquisition operation (e.g. 'SMS content provider') and its outcome."""
    __tablename__ = "acquisition_sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("acquisition_jobs.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(128))
    source_type: Mapped[str] = mapped_column(String(64))  # content_provider / filesystem / backup / device_property
    locator: Mapped[str] = mapped_column(Text, default="")  # URI / path / command
    status: Mapped[str] = mapped_column(String(32), default="pending")  # success / failed / skipped / partial
    detail: Mapped[str] = mapped_column(Text, default="")
    items_count: Mapped[int] = mapped_column(Integer, default=0)
    records_count: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)


# ---------------------------------------------------------------- evidence
class EvidenceItem(Base):
    __tablename__ = "evidence_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    uid: Mapped[str] = mapped_column(String(32), unique=True, default=new_uid)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("acquisition_jobs.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("acquisition_sources.id"))
    category: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(512))
    device_path: Mapped[str] = mapped_column(Text, default="")  # path / URI on the source device or backup
    stored_path: Mapped[str] = mapped_column(Text)  # preserved original in the evidence vault
    size: Mapped[int] = mapped_column(Integer, default=0)
    mime_type: Mapped[str] = mapped_column(String(128), default="")
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    classification: Mapped[str] = mapped_column(String(32), default="existing")
    source_modified: Mapped[datetime | None] = mapped_column(DateTime)
    acquired_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    job: Mapped[AcquisitionJob] = relationship(lazy="selectin")


class EvidenceRecord(Base):
    """Generic parsed record (e.g. a row from an app database) linked to its source item."""
    __tablename__ = "evidence_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("evidence_items.id", ondelete="CASCADE"), index=True)
    record_type: Mapped[str] = mapped_column(String(64))
    data_json: Mapped[str] = mapped_column(Text)
    timestamp: Mapped[datetime | None] = mapped_column(DateTime)


class Contact(Base):
    __tablename__ = "contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("evidence_items.id", ondelete="CASCADE"))
    source_record_id: Mapped[str] = mapped_column(String(64), default="")
    name: Mapped[str] = mapped_column(String(256), default="")
    phone: Mapped[str] = mapped_column(String(128), default="")
    email: Mapped[str] = mapped_column(String(256), default="")
    organization: Mapped[str] = mapped_column(String(256), default="")
    classification: Mapped[str] = mapped_column(String(32), default="existing")
    raw_json: Mapped[str] = mapped_column(Text, default="{}")
    item: Mapped[EvidenceItem] = relationship(lazy="selectin")


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("evidence_items.id", ondelete="CASCADE"))
    source_record_id: Mapped[str] = mapped_column(String(64), default="")
    service: Mapped[str] = mapped_column(String(32), default="SMS")
    thread: Mapped[str] = mapped_column(String(128), default="")
    address: Mapped[str] = mapped_column(String(256), default="")
    direction: Mapped[str] = mapped_column(String(16), default="")  # incoming / outgoing / draft / unknown
    body: Mapped[str] = mapped_column(Text, default="")
    timestamp: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    read: Mapped[bool | None] = mapped_column(Boolean)
    classification: Mapped[str] = mapped_column(String(32), default="existing")
    raw_json: Mapped[str] = mapped_column(Text, default="{}")
    item: Mapped[EvidenceItem] = relationship(lazy="selectin")


class CallLog(Base):
    __tablename__ = "call_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("evidence_items.id", ondelete="CASCADE"))
    source_record_id: Mapped[str] = mapped_column(String(64), default="")
    number: Mapped[str] = mapped_column(String(128), default="")
    name: Mapped[str] = mapped_column(String(256), default="")
    call_type: Mapped[str] = mapped_column(String(32), default="")  # incoming / outgoing / missed / rejected / ...
    timestamp: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    classification: Mapped[str] = mapped_column(String(32), default="existing")
    raw_json: Mapped[str] = mapped_column(Text, default="{}")
    item: Mapped[EvidenceItem] = relationship(lazy="selectin")


class MediaFile(Base):
    __tablename__ = "media_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("evidence_items.id", ondelete="CASCADE"), unique=True)
    media_type: Mapped[str] = mapped_column(String(16))  # image / video / audio
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime)
    camera_make: Mapped[str] = mapped_column(String(128), default="")
    camera_model: Mapped[str] = mapped_column(String(128), default="")
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    item: Mapped[EvidenceItem] = relationship(lazy="selectin")


class BackupSnapshot(Base):
    __tablename__ = "backup_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    job_id: Mapped[int] = mapped_column(ForeignKey("acquisition_jobs.id", ondelete="CASCADE"))
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"))
    platform: Mapped[str] = mapped_column(String(16))
    path: Mapped[str] = mapped_column(Text)
    backup_date: Mapped[datetime | None] = mapped_column(DateTime)
    encrypted: Mapped[bool] = mapped_column(Boolean, default=False)
    product_version: Mapped[str] = mapped_column(String(32), default="")
    device_name: Mapped[str] = mapped_column(String(256), default="")
    file_count: Mapped[int] = mapped_column(Integer, default=0)
    info_json: Mapped[str] = mapped_column(Text, default="{}")


class RecoveryCandidate(Base):
    __tablename__ = "recovery_candidates"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    item_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_items.id", ondelete="CASCADE"))
    classification: Mapped[str] = mapped_column(String(32))  # existing/historical/deleted_remnant/inferred/unverified
    record_type: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text)
    source_reference: Mapped[str] = mapped_column(Text, default="")
    data_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EvidenceHash(Base):
    __tablename__ = "evidence_hashes"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("evidence_items.id", ondelete="CASCADE"), index=True)
    algorithm: Mapped[str] = mapped_column(String(16), default="SHA-256")
    value: Mapped[str] = mapped_column(String(128))
    context: Mapped[str] = mapped_column(String(64), default="acquisition")
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EvidenceRelationship(Base):
    __tablename__ = "evidence_relationships"
    id: Mapped[int] = mapped_column(primary_key=True)
    parent_item_id: Mapped[int] = mapped_column(ForeignKey("evidence_items.id", ondelete="CASCADE"))
    child_item_id: Mapped[int] = mapped_column(ForeignKey("evidence_items.id", ondelete="CASCADE"))
    relation: Mapped[str] = mapped_column(String(64))  # derived_from / duplicate_of / contained_in / attachment_of


class CustodyEvent(Base):
    __tablename__ = "custody_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_items.id", ondelete="CASCADE"))
    job_id: Mapped[int | None] = mapped_column(ForeignKey("acquisition_jobs.id", ondelete="CASCADE"))
    event_type: Mapped[str] = mapped_column(String(64))  # acquired / verified / exported / transferred / reported
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    description: Mapped[str] = mapped_column(Text, default="")
    recipient: Mapped[str] = mapped_column(String(256), default="")
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    actor: Mapped[User] = relationship(lazy="selectin")


class IntegrityCheck(Base):
    __tablename__ = "integrity_checks"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("evidence_items.id", ondelete="CASCADE"), index=True)
    expected: Mapped[str] = mapped_column(String(64))
    actual: Mapped[str] = mapped_column(String(64), default="")
    result: Mapped[str] = mapped_column(String(16))  # match / mismatch / missing
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    checked_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))


class AuditLog(Base):
    """Hash-chained audit log: each entry commits to the previous entry's hash."""
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    username: Mapped[str] = mapped_column(String(64), default="")
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(256), default="")
    details: Mapped[str] = mapped_column(Text, default="")
    prev_hash: Mapped[str] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64))


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    report_format: Mapped[str] = mapped_column(String(16))  # pdf / csv / json
    path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    generated_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
