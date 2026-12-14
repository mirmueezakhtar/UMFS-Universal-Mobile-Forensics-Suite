"""Evidence vault: preservation of originals, hashing, analysis copies, verification and export."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from sqlalchemy.orm import Session

from backend.core.timeutil import utcnow
from backend.database.models import (AcquisitionJob, AcquisitionSource, CustodyEvent, EvidenceHash, EvidenceItem,
                                     IntegrityCheck, User)

CHUNK = 1024 * 1024

EXT_CATEGORY = {
    "image": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".heif", ".tif", ".tiff", ".dng", ".raw"},
    "video": {".mp4", ".mov", ".m4v", ".3gp", ".avi", ".mkv", ".webm"},
    "audio": {".mp3", ".m4a", ".aac", ".wav", ".amr", ".ogg", ".opus", ".flac", ".caf"},
    "document": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".rtf", ".odt", ".csv",
                 ".pages", ".numbers", ".key", ".epub"},
    "database": {".db", ".sqlite", ".sqlite3", ".sqlitedb", ".storedata", ".db-wal", ".db-journal", ".sqlite-wal"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz", ".apk", ".ipa"},
}

CATEGORIES = ["image", "video", "audio", "document", "download", "database", "archive", "contacts", "messages",
              "calls", "device_info", "app_list", "backup", "encrypted", "other"]

CLASSIFICATIONS = ["existing", "historical", "deleted_remnant", "inferred", "unverified"]


def lp(path) -> str:
    """Extended-length path so Windows' 260-character MAX_PATH limit does not break deep backup trees."""
    s = str(path)
    if sys.platform != "win32" or s.startswith("\\\\?\\"):
        return s
    s = os.path.abspath(s)
    if s.startswith("\\\\"):
        return "\\\\?\\UNC\\" + s[2:]
    return "\\\\?\\" + s


def exists(path) -> bool:
    return os.path.exists(lp(path))


def categorize(name: str) -> str:
    ext = Path(name).suffix.lower()
    for cat, exts in EXT_CATEGORY.items():
        if ext in exts:
            return cat
    return "other"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(lp(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_with_hash(src: Path, dst: Path) -> str:
    """Copy src to dst while hashing the bytes read; preserves timestamps. Returns SHA-256 of the source."""
    os.makedirs(lp(Path(dst).parent), exist_ok=True)
    h = hashlib.sha256()
    with open(lp(src), "rb") as fi, open(lp(dst), "wb") as fo:
        for chunk in iter(lambda: fi.read(CHUNK), b""):
            h.update(chunk)
            fo.write(chunk)
    shutil.copystat(lp(src), lp(dst))
    return h.hexdigest()


def make_read_only(path: Path) -> None:
    try:
        os.chmod(lp(path), stat.S_IREAD)
    except OSError:
        pass


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_") or "case"


class EvidenceStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ layout
    def job_root(self, case_number: str, job_uid: str) -> Path:
        p = self.root / safe_name(case_number) / job_uid
        for sub in ("original", "analysis", "logs"):
            (p / sub).mkdir(parents=True, exist_ok=True)
        return p

    # ------------------------------------------------------------ registration
    def register(self, session: Session, *, job: AcquisitionJob, source: AcquisitionSource | None, path: Path,
                 device_path: str, actor_id: int, category: str | None = None, classification: str = "existing",
                 known_sha256: str | None = None, source_modified: datetime | None = None,
                 use_fs_mtime: bool = True) -> EvidenceItem:
        """Register a preserved original file. The file is marked read-only. Does not commit.

        use_fs_mtime: take the file-system mtime as the source modification time. Only valid when the
        acquisition preserved the device timestamp (e.g. `adb pull -a`); pass False otherwise so that a copy
        time is never presented as a device time.
        """
        path = Path(path)
        digest = known_sha256 or sha256_file(path)
        st = os.stat(lp(path))
        if source_modified is None and use_fs_mtime and st.st_mtime > 0:
            source_modified = datetime.fromtimestamp(st.st_mtime, timezone.utc).replace(tzinfo=None, microsecond=0)
        cat = category or categorize(path.name)
        if cat == "other" and "/download" in device_path.lower():
            cat = "download"
        item = EvidenceItem(case_id=job.case_id, job_id=job.id, source_id=source.id if source else None,
                            category=cat, name=path.name, device_path=device_path, stored_path=str(path),
                            size=st.st_size, mime_type=mimetypes.guess_type(path.name)[0] or "",
                            sha256=digest, classification=classification, source_modified=source_modified,
                            acquired_at=utcnow())
        session.add(item)
        session.flush()
        session.add(EvidenceHash(item_id=item.id, algorithm="SHA-256", value=digest, context="acquisition"))
        session.add(CustodyEvent(case_id=job.case_id, item_id=item.id, job_id=job.id, event_type="acquired",
                                 actor_id=actor_id, description=f"Acquired from {device_path}"))
        make_read_only(path)
        return item

    def analysis_copy(self, item: EvidenceItem) -> Path:
        """Writable working copy for parsers (e.g. SQLite may write WAL/journal files). Originals stay untouched."""
        src = Path(item.stored_path)
        job_dir = self._job_dir_from_original(src)
        dst = job_dir / "analysis" / f"{item.id}_{src.name}"
        if not dst.exists():
            shutil.copy2(lp(src), dst)
            os.chmod(dst, stat.S_IREAD | stat.S_IWRITE)
            # Bring SQLite companions along so uncommitted WAL records are visible to the parser.
            for suffix in ("-wal", "-shm", "-journal"):
                comp = src.with_name(src.name + suffix)
                if exists(comp):
                    shutil.copy2(lp(comp), dst.with_name(dst.name + suffix))
                    os.chmod(dst.with_name(dst.name + suffix), stat.S_IREAD | stat.S_IWRITE)
        return dst

    @staticmethod
    def _job_dir_from_original(path: Path) -> Path:
        for parent in path.parents:
            if parent.name in ("original", "derived"):
                return parent.parent
        return path.parent

    # ------------------------------------------------------------ verification
    def verify(self, session: Session, item: EvidenceItem, user: User) -> IntegrityCheck:
        p = Path(item.stored_path)
        if not exists(p):
            chk = IntegrityCheck(item_id=item.id, expected=item.sha256, actual="", result="missing", checked_by_id=user.id)
        else:
            actual = sha256_file(p)
            chk = IntegrityCheck(item_id=item.id, expected=item.sha256, actual=actual,
                                 result="match" if actual == item.sha256 else "mismatch", checked_by_id=user.id)
        session.add(chk)
        session.add(CustodyEvent(case_id=item.case_id, item_id=item.id, event_type="verified", actor_id=user.id,
                                 description=f"SHA-256 verification: {chk.result}"))
        return chk

    # ------------------------------------------------------------ export
    def export(self, session: Session, items: Iterable[EvidenceItem], dest: Path, user: User,
               recipient: str = "", purpose: str = "") -> Path:
        """Copy items out with a signed-off manifest; each export is recorded in the chain of custody."""
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        manifest = {"exported_at": utcnow().isoformat() + "Z", "exported_by": user.username,
                    "recipient": recipient, "purpose": purpose, "items": []}
        for item in items:
            target = dest / f"{item.uid}_{item.name}"
            digest = copy_with_hash(Path(item.stored_path), target)
            manifest["items"].append({"uid": item.uid, "name": item.name, "device_path": item.device_path,
                                      "sha256_recorded": item.sha256, "sha256_exported": digest,
                                      "match": digest == item.sha256, "file": target.name})
            session.add(CustodyEvent(case_id=item.case_id, item_id=item.id, event_type="exported", actor_id=user.id,
                                     recipient=recipient, description=f"Exported to {dest} ({purpose})"))
        mpath = dest / "export_manifest.json"
        mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        (dest / "export_manifest.json.sha256").write_text(f"{sha256_file(mpath)}  export_manifest.json\n")
        return mpath
