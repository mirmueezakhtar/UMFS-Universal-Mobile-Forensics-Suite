"""iOS backup acquisition: live backup through idevicebackup2, or import of an existing backup folder."""
from __future__ import annotations

import os
from pathlib import Path

from backend.analysis import ios_backup as ib
import json

from backend.analysis.ios_crypto import BackupCryptoError, EncryptedBackup, WrongPassword
from backend.database.models import BackupSnapshot, EvidenceItem, EvidenceRelationship
from backend.devices.ios.lockdown import IosClient
from backend.evidence.store import categorize, copy_with_hash, exists, lp

from .base import JobContext, ingest_calls, ingest_contacts, ingest_media, ingest_messages

ARTIFACTS = [
    (ib.SMS_DB, "messages", ib.parse_sms_db, ingest_messages, "Messages (sms.db)"),
    (ib.ADDRESSBOOK_DB, "contacts", ib.parse_address_book, ingest_contacts, "Contacts (AddressBook)"),
    (ib.CALLHISTORY_DB, "calls", ib.parse_call_history, ingest_calls, "Call history (CallHistory.storedata)"),
]

META_FILES = ("Info.plist", "Manifest.plist", "Status.plist", "Manifest.db")


class IosBackupAcquisition:
    def __init__(self, ctx: JobContext, client: IosClient | None = None, udid: str | None = None,
                 import_path: str | None = None, password: str | None = None):
        self.ctx, self.client, self.udid, self.import_path = ctx, client, udid, import_path
        self.password = password  # held in memory only; never written to the database or logs

    def run(self) -> None:
        backup_root = self.ctx.job_dir / "original" / "backup"
        backup_root.mkdir(parents=True, exist_ok=True)
        known_hashes: dict[str, str] = {}
        if self.import_path:
            backup_dir, known_hashes = self._import(Path(self.import_path), backup_root)
        else:
            backup_dir = self._live_backup(backup_root)
        if backup_dir is not None:
            self._ingest(backup_dir, known_hashes)
        self.ctx.progress(100, "iOS backup processing finished")

    # ------------------------------------------------------------ acquisition
    def _live_backup(self, backup_root: Path) -> Path | None:
        src = self.ctx.begin_source("idevicebackup2 full backup", "backup", f"idevicebackup2 -u {self.udid} backup --full")
        self.ctx.progress(0, "Creating backup on device… keep the iPhone unlocked and connected")

        def on_line(line: str) -> None:
            if line:
                self.ctx.progress(-1, line[:160])

        code, tail = self.client.backup(self.udid, backup_root, on_line, self.ctx.should_cancel)
        (self.ctx.job_dir / "logs" / "idevicebackup2.log").write_text(tail, encoding="utf-8")
        backup_dir = backup_root / self.udid
        if code != 0 or not ib.is_backup_dir(backup_dir):
            self.ctx.end_source(src, "failed", f"idevicebackup2 exit {code}: {tail[-500:]}")
            return None
        self.ctx.end_source(src, "success", "Backup created")
        return backup_dir

    def _import(self, source: Path, backup_root: Path) -> tuple[Path | None, dict[str, str]]:
        src = self.ctx.begin_source("Import existing backup", "backup", str(source))
        if not ib.is_backup_dir(source):
            self.ctx.end_source(src, "failed", "Folder is not an iOS backup (Info.plist / Manifest.plist missing).")
            return None, {}
        dest = backup_root / source.name
        long_src = Path(lp(source))
        files = [Path(dp) / f for dp, _d, fs in os.walk(long_src) for f in fs]
        hashes: dict[str, str] = {}
        for i, f in enumerate(files):
            self.ctx.check_cancel()
            rel = f.relative_to(long_src)
            hashes[rel.as_posix()] = copy_with_hash(f, dest / rel)
            if i % 100 == 0:
                self.ctx.progress(int(40 * i / max(len(files), 1)), f"Copying backup into vault: {i}/{len(files)}")
        self.ctx.end_source(src, "success", f"Copied {len(files)} files from {source} with SHA-256 verification",
                            items=len(files))
        return dest, hashes

    # ------------------------------------------------------------ analysis
    def _ingest(self, backup_dir: Path, known: dict[str, str]) -> None:
        info = ib.read_backup_info(backup_dir)
        snap = BackupSnapshot(case_id=self.ctx.job.case_id, job_id=self.ctx.job.id, device_id=self.ctx.job.device_id,
                              platform="ios", path=str(backup_dir), backup_date=info.backup_date,
                              encrypted=info.encrypted, product_version=info.product_version,
                              device_name=info.device_name,
                              info_json=json.dumps({"udid": info.udid, "serial": info.serial,
                                                    "product_type": info.product_type}))
        self.ctx.session.add(snap)
        src = self.ctx.begin_source("Backup metadata", "backup", str(backup_dir))
        n = 0
        for name in META_FILES:
            p = backup_dir / name
            if p.exists():
                self.ctx.store.register(self.ctx.session, job=self.ctx.job, source=src, path=p, device_path=f"backup::{name}",
                                        actor_id=self.ctx.actor_id, category="backup", known_sha256=known.get(name))
                n += 1
        self.ctx.end_source(src, "success", f"{info.device_name} {info.product_type} iOS {info.product_version}", items=n)

        if not info.has_manifest_db:
            src = self.ctx.begin_source("Backup content", "backup", str(backup_dir))
            self.ctx.end_source(src, "failed", "Manifest.db not found (backups older than iOS 10 are not supported).")
            return

        decryptor = None
        manifest_db = backup_dir / "Manifest.db"
        derived = self.ctx.job_dir / "derived"
        if info.encrypted:
            src = self.ctx.begin_source("Backup decryption (owner password)", "backup", str(backup_dir))
            if not self.password:
                self.ctx.end_source(src, "skipped",
                                    "Backup is encrypted and no backup password was supplied. The encrypted backup is "
                                    "preserved and hashed in the vault; re-run the import with the owner's password "
                                    "to analyze its content.")
                return
            try:
                decryptor = EncryptedBackup(backup_dir, self.password)
                manifest_db = decryptor.decrypt_manifest(derived / "Manifest.db")
            except WrongPassword:
                self.ctx.end_source(src, "failed", "Incorrect backup password; nothing was decrypted.")
                return
            except BackupCryptoError as exc:
                self.ctx.end_source(src, "failed", str(exc))
                return
            self.ctx.end_source(src, "success", "Keybag unlocked with the owner-provided password; Manifest.db "
                                                "decrypted into the derived evidence folder.")
            self.ctx.store.register(self.ctx.session, job=self.ctx.job, source=src, path=manifest_db,
                                    device_path="backup::Manifest.db (decrypted)", actor_id=self.ctx.actor_id,
                                    category="backup", use_fs_mtime=False)

        src = self.ctx.begin_source("Backup files (Manifest.db)", "backup", "Manifest.db")
        entries = list(ib.iter_manifest(backup_dir, manifest_db))
        by_path: dict[tuple[str, str], EvidenceItem] = {}
        count = missing = failed = 0
        for i, e in enumerate(entries):
            self.ctx.check_cancel()
            p = ib.stored_file(backup_dir, e.file_id)
            if not exists(p):
                missing += 1
                continue
            known_hash = known.get(f"{e.file_id[:2]}/{e.file_id}")
            name = Path(e.relative_path).name or e.file_id
            if decryptor is not None:
                enc_item = self.ctx.store.register(self.ctx.session, job=self.ctx.job, source=src, path=p,
                                                   device_path=e.device_path + " [encrypted]", actor_id=self.ctx.actor_id,
                                                   category="encrypted", known_sha256=known_hash, use_fs_mtime=False)
                enc_item.name = name + " (encrypted)"
                out = derived / e.file_id[:2] / e.file_id
                try:
                    decrypted = decryptor.decrypt_file(p, out, e.blob)
                except Exception as exc:
                    failed += 1
                    self.ctx.log(f"Decryption failed for {e.device_path}: {exc}")
                    continue
                if not decrypted:  # record had no key: the file is stored in plaintext
                    out, enc_item = p, None
                item = self.ctx.store.register(self.ctx.session, job=self.ctx.job, source=src, path=out,
                                               device_path=e.device_path, actor_id=self.ctx.actor_id,
                                               source_modified=e.last_modified, use_fs_mtime=False)
                if enc_item is not None:
                    self.ctx.session.add(EvidenceRelationship(parent_item_id=enc_item.id, child_item_id=item.id,
                                                              relation="decrypted_from"))
            else:
                item = self.ctx.store.register(self.ctx.session, job=self.ctx.job, source=src, path=p,
                                               device_path=e.device_path, actor_id=self.ctx.actor_id,
                                               known_sha256=known_hash, source_modified=e.last_modified,
                                               use_fs_mtime=False)
            item.name = name
            item.category = categorize(name)
            ingest_media(self.ctx, item)
            by_path[(e.domain, e.relative_path)] = item
            count += 1
            if i % 200 == 0:
                self.ctx.session.commit()
                self.ctx.progress(40 + int(45 * i / max(len(entries), 1)), f"Processing backup files: {i}/{len(entries)}")
        snap.file_count = count
        notes = []
        if missing:
            notes.append(f"{missing} manifest entries had no file in the backup")
        if failed:
            notes.append(f"{failed} files could not be decrypted (see acquisition log)")
        self.ctx.end_source(src, "partial" if notes else "success", "; ".join(notes), items=count)

        for key, category, parser, ingest, label in ARTIFACTS:
            self.ctx.progress(90, f"Parsing {label}")
            asrc = self.ctx.begin_source(label, "database", f"{key[0]}::{key[1]}")
            item = by_path.get(key)
            if item is None:
                self.ctx.end_source(asrc, "skipped", "Database not present in this backup.")
                continue
            item.category = category
            try:
                rows = parser(self.ctx.store.analysis_copy(item))
            except Exception as exc:
                self.ctx.end_source(asrc, "failed", f"Parser error: {exc}", items=1)
                continue
            n = ingest(self.ctx, item, rows)
            self.ctx.end_source(asrc, "success", items=1, records=n)
