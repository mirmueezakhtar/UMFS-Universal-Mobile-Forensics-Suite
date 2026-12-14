"""Reading iTunes/Finder-style iOS backups (unencrypted) and the core artifact databases."""
from __future__ import annotations

import plistlib
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterator

from backend.core.timeutil import from_mac_absolute, from_unix

# (domain, relativePath) of well-known artifact databases.
SMS_DB = ("HomeDomain", "Library/SMS/sms.db")
ADDRESSBOOK_DB = ("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb")
CALLHISTORY_DB = ("HomeDomain", "Library/CallHistoryDB/CallHistory.storedata")


@dataclass
class BackupInfo:
    path: Path
    encrypted: bool = False
    device_name: str = ""
    product_type: str = ""
    product_version: str = ""
    udid: str = ""
    serial: str = ""
    backup_date: datetime | None = None
    has_manifest_db: bool = False
    raw: dict = field(default_factory=dict)


def _load_plist(path: Path) -> dict:
    try:
        with open(path, "rb") as fh:
            return plistlib.load(fh)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return {}


def is_backup_dir(path: Path) -> bool:
    return (path / "Manifest.plist").is_file() and (path / "Info.plist").is_file()


def read_backup_info(path: Path) -> BackupInfo:
    path = Path(path)
    info = _load_plist(path / "Info.plist")
    manifest = _load_plist(path / "Manifest.plist")
    status = _load_plist(path / "Status.plist")
    date = info.get("Last Backup Date") or status.get("Date")
    bi = BackupInfo(path=path, encrypted=bool(manifest.get("IsEncrypted", False)),
                    device_name=str(info.get("Device Name", "")), product_type=str(info.get("Product Type", "")),
                    product_version=str(info.get("Product Version", "")),
                    udid=str(info.get("Unique Identifier", info.get("Target Identifier", ""))),
                    serial=str(info.get("Serial Number", "")),
                    backup_date=date.replace(tzinfo=None) if isinstance(date, datetime) else None,
                    has_manifest_db=(path / "Manifest.db").is_file())
    bi.raw = {k: str(v) for k, v in info.items() if not isinstance(v, (bytes, dict, list))}
    return bi


@dataclass
class ManifestEntry:
    file_id: str
    domain: str
    relative_path: str
    flags: int
    last_modified: datetime | None = None   # device-side times from the MBFile record (UTC)
    birth: datetime | None = None
    blob: bytes | None = field(default=None, repr=False)  # raw MBFile record (holds per-file keys if encrypted)

    @property
    def device_path(self) -> str:
        return f"{self.domain}::{self.relative_path}"


def mbfile_times(blob: bytes | None) -> tuple[datetime | None, datetime | None]:
    """(LastModified, Birth) from the NSKeyedArchiver MBFile blob in Manifest.db; (None, None) if absent."""
    if not blob:
        return None, None
    try:
        p = plistlib.loads(blob)
        objs = p["$objects"]
        root = objs[p["$top"]["root"].data]
    except Exception:
        return None, None

    def conv(v):
        return from_unix(v) if isinstance(v, (int, float)) and v > 0 else None

    return conv(root.get("LastModified")), conv(root.get("Birth"))


def iter_manifest(backup_dir: Path, manifest_db: Path | None = None) -> Iterator[ManifestEntry]:
    """Yield file entries (flags == 1) from Manifest.db (or a decrypted copy of it), opened read-only."""
    db = Path(manifest_db) if manifest_db else Path(backup_dir) / "Manifest.db"
    uri = f"file:{db.as_posix()}?mode=ro&immutable=1"
    con = sqlite3.connect(uri, uri=True)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(Files)")}
        sel = "fileID, domain, relativePath, flags" + (", file" if "file" in cols else ", NULL")
        for fid, dom, rel, flags, blob in con.execute(f"SELECT {sel} FROM Files"):
            if flags == 1:
                lm, birth = mbfile_times(blob)
                yield ManifestEntry(fid, dom or "", rel or "", flags, lm, birth, blob)
    finally:
        con.close()


def stored_file(backup_dir: Path, file_id: str) -> Path:
    return Path(backup_dir) / file_id[:2] / file_id


# ----------------------------------------------------------------- artifact parsers
def _connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    return con


def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


def attributed_body_text(blob: bytes | None) -> str:
    """Best-effort extraction of the plain string from an NSAttributedString typedstream (iOS 16+ messages)."""
    if not blob:
        return ""
    i = blob.find(b"NSString")
    if i < 0:
        return ""
    j = blob.find(b"\x2b", i)
    if j < 0 or j + 2 > len(blob):
        return ""
    n, start = blob[j + 1], j + 2
    if n == 0x81:
        n, start = int.from_bytes(blob[j + 2:j + 4], "little"), j + 4
    elif n == 0x82:
        n, start = int.from_bytes(blob[j + 2:j + 6], "little"), j + 6
    return blob[start:start + n].decode("utf-8", "replace")


def parse_sms_db(path: Path) -> list[dict]:
    con = _connect(path)
    try:
        cols = _columns(con, "message")
        sel = ["m.ROWID AS rowid", "m.text AS text", "m.date AS date", "m.is_from_me AS is_from_me",
               "h.id AS handle"]
        sel.append("m.service AS service" if "service" in cols else "'' AS service")
        sel.append("m.is_read AS is_read" if "is_read" in cols else "NULL AS is_read")
        sel.append("m.attributedBody AS attributed" if "attributedBody" in cols else "NULL AS attributed")
        has_chat = bool(_columns(con, "chat_message_join")) and bool(_columns(con, "chat"))
        sql = f"SELECT {', '.join(sel)}, {'c.chat_identifier' if has_chat else 'NULL'} AS chat FROM message m " \
              "LEFT JOIN handle h ON m.handle_id = h.ROWID "
        if has_chat:
            sql += "LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID LEFT JOIN chat c ON c.ROWID = cmj.chat_id "
        sql += "ORDER BY m.date"
        out = []
        for r in con.execute(sql):
            text = r["text"] or attributed_body_text(r["attributed"])
            out.append({"source_record_id": str(r["rowid"]), "thread": r["chat"] or "", "address": r["handle"] or "",
                        "body": text or "", "direction": "outgoing" if r["is_from_me"] else "incoming",
                        "timestamp": from_mac_absolute(r["date"]),
                        "read": bool(r["is_read"]) if r["is_read"] is not None else None,
                        "service": r["service"] or "SMS"})
        return out
    finally:
        con.close()


def parse_address_book(path: Path) -> list[dict]:
    con = _connect(path)
    try:
        people = {r["ROWID"]: r for r in con.execute("SELECT ROWID, First, Last, Organization FROM ABPerson")}
        phones: dict[int, list[str]] = {}
        emails: dict[int, list[str]] = {}
        for r in con.execute("SELECT record_id, property, value FROM ABMultiValue WHERE value IS NOT NULL"):
            if r["property"] == 3:
                phones.setdefault(r["record_id"], []).append(str(r["value"]))
            elif r["property"] == 4:
                emails.setdefault(r["record_id"], []).append(str(r["value"]))
        out = []
        for rid, p in people.items():
            name = " ".join(x for x in (p["First"], p["Last"]) if x)
            out.append({"source_record_id": str(rid), "name": name, "organization": p["Organization"] or "",
                        "phone": "; ".join(phones.get(rid, [])), "email": "; ".join(emails.get(rid, []))})
        return out
    finally:
        con.close()


def parse_call_history(path: Path) -> list[dict]:
    con = _connect(path)
    try:
        cols = _columns(con, "ZCALLRECORD")
        name_col = "ZNAME" if "ZNAME" in cols else "NULL"
        out = []
        for r in con.execute(f"SELECT Z_PK, ZADDRESS, ZDATE, ZDURATION, ZORIGINATED, ZANSWERED, {name_col} AS name "
                             "FROM ZCALLRECORD ORDER BY ZDATE"):
            addr = r["ZADDRESS"]
            if isinstance(addr, bytes):
                addr = addr.decode("utf-8", "replace")
            if r["ZORIGINATED"]:
                ctype = "outgoing"
            elif r["ZANSWERED"]:
                ctype = "incoming"
            else:
                ctype = "missed"
            out.append({"source_record_id": str(r["Z_PK"]), "number": addr or "", "name": r["name"] or "",
                        "call_type": ctype, "timestamp": from_mac_absolute(r["ZDATE"]),
                        "duration_seconds": int(r["ZDURATION"]) if r["ZDURATION"] is not None else None})
        return out
    finally:
        con.close()
