"""Builds a small, clearly synthetic iOS backup folder for tests (no real personal data)."""
from __future__ import annotations

import hashlib
import os
import struct
import io
import plistlib
import sqlite3
from datetime import datetime
from pathlib import Path

MAC_2024_01_01 = 725760000  # seconds since 2001-01-01 for 2024-01-01T00:00:00Z


def _file_id(domain: str, rel: str) -> str:
    return hashlib.sha1(f"{domain}-{rel}".encode()).hexdigest()


def _sms_db(path: Path, extra: bool = False) -> None:
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
        CREATE TABLE message (ROWID INTEGER PRIMARY KEY, text TEXT, date INTEGER, is_from_me INTEGER,
                              handle_id INTEGER, service TEXT, is_read INTEGER, attributedBody BLOB);
        CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, chat_identifier TEXT);
        CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
        INSERT INTO handle VALUES (1, '+15550000001');
        INSERT INTO chat VALUES (1, '+15550000001');
    """)
    ns = MAC_2024_01_01 * 1_000_000_000
    con.execute("INSERT INTO message VALUES (1, 'SYNTHETIC test message, with comma', ?, 0, 1, 'SMS', 1, NULL)", (ns,))
    con.execute("INSERT INTO message VALUES (2, 'SYNTHETIC reply', ?, 1, 1, 'iMessage', 1, NULL)", (ns + 60 * 10**9,))
    con.executemany("INSERT INTO chat_message_join VALUES (1, ?)", [(1,), (2,)])
    if extra:
        con.execute("INSERT INTO message VALUES (3, 'SYNTHETIC message only in the older backup', ?, 0, 1, 'SMS', 1, NULL)",
                    (ns - 3600 * 10**9,))
    con.commit()
    con.close()


def _address_book(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE ABPerson (ROWID INTEGER PRIMARY KEY, First TEXT, Last TEXT, Organization TEXT);
        CREATE TABLE ABMultiValue (UID INTEGER PRIMARY KEY, record_id INTEGER, property INTEGER, value TEXT);
        INSERT INTO ABPerson VALUES (1, 'Test', 'Contact', 'Synthetic Org');
        INSERT INTO ABMultiValue VALUES (1, 1, 3, '+15550000001');
        INSERT INTO ABMultiValue VALUES (2, 1, 4, 'test.contact@example.invalid');
    """)
    con.commit()
    con.close()


def _call_history(path: Path) -> None:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE ZCALLRECORD (Z_PK INTEGER PRIMARY KEY, ZADDRESS TEXT, ZDATE REAL, ZDURATION REAL, "
                "ZORIGINATED INTEGER, ZANSWERED INTEGER, ZNAME TEXT)")
    con.execute("INSERT INTO ZCALLRECORD VALUES (1, '+15550000001', ?, 42, 1, 1, NULL)", (MAC_2024_01_01 + 3600,))
    con.execute("INSERT INTO ZCALLRECORD VALUES (2, '+15550000002', ?, 0, 0, 0, NULL)", (MAC_2024_01_01 + 7200,))
    con.commit()
    con.close()


def _jpeg_with_exif() -> bytes:
    from PIL import Image
    img = Image.new("RGB", (32, 24), (30, 90, 200))
    exif = Image.Exif()
    exif[0x010F] = "SyntheticCam"
    exif[0x0110] = "Model T"
    exif.get_ifd(0x8769)[0x9003] = "2024:01:01 10:00:00"
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif.tobytes())
    return buf.getvalue()


SYNTHETIC_PASSWORD = "synthetic-backup-pass"


def _mbfile(last_modified: int, enc_key: bytes | None = None, size: int = 0) -> bytes:
    root = {"LastModified": last_modified, "Birth": last_modified - 86400, "Size": size, "ProtectionClass": 3,
            "$class": plistlib.UID(2)}
    objs = ["$null", root, {"$classname": "MBFile"}]
    if enc_key is not None:
        root["EncryptionKey"] = plistlib.UID(3)
        objs.append({"NS.data": enc_key, "$class": plistlib.UID(2)})
    return plistlib.dumps({"$version": 100000, "$archiver": "NSKeyedArchiver", "$top": {"root": plistlib.UID(1)},
                           "$objects": objs}, fmt=plistlib.FMT_BINARY)


def _aes_cbc(key: bytes, data: bytes) -> bytes:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    padder = padding.PKCS7(128).padder()
    padded = padder.update(data) + padder.finalize()
    enc = Cipher(algorithms.AES(key), modes.CBC(b"\x00" * 16)).encryptor()
    return enc.update(padded) + enc.finalize()


def _tlv(tag: bytes, value) -> bytes:
    if isinstance(value, int):
        value = struct.pack(">L", value)
    return tag + struct.pack(">L", len(value)) + value


def _keybag(password: str) -> tuple[bytes, dict[int, bytes]]:
    """Backup keybag in Apple's TLV format with class keys wrapped by the password-derived key."""
    from cryptography.hazmat.primitives.keywrap import aes_key_wrap
    dpsl, salt = os.urandom(20), os.urandom(20)
    dpic, iters = 10, 10  # tiny iteration counts keep tests fast; real backups use far larger values
    k1 = hashlib.pbkdf2_hmac("sha256", password.encode(), dpsl, dpic, 32)
    pkey = hashlib.pbkdf2_hmac("sha1", k1, salt, iters, 32)
    blob = b"".join([_tlv(b"VERS", 3), _tlv(b"TYPE", 1), _tlv(b"UUID", os.urandom(16)), _tlv(b"HMCK", os.urandom(40)),
                     _tlv(b"WRAP", 0), _tlv(b"SALT", salt), _tlv(b"ITER", iters), _tlv(b"DPWT", 1),
                     _tlv(b"DPIC", dpic), _tlv(b"DPSL", dpsl)])
    keys = {}
    for cls in (1, 2, 3, 4):
        keys[cls] = os.urandom(32)
        blob += b"".join([_tlv(b"UUID", os.urandom(16)), _tlv(b"CLAS", cls), _tlv(b"WRAP", 2), _tlv(b"KTYP", 0),
                          _tlv(b"WPKY", aes_key_wrap(pkey, keys[cls]))])
    return blob, keys


def build_backup(root: Path, encrypted: bool = False, password: str = SYNTHETIC_PASSWORD, older: bool = False) -> Path:
    """older=True: a backup dated a day earlier that also contains one message deleted before the later backup."""
    from cryptography.hazmat.primitives.keywrap import aes_key_wrap
    backup = Path(root) / "00008030-SYNTHETIC0000000"
    backup.mkdir(parents=True)
    with open(backup / "Info.plist", "wb") as fh:
        plistlib.dump({"Device Name": "Synthetic iPhone", "Product Type": "iPhone12,1", "Product Version": "17.2",
                       "Unique Identifier": "00008030-SYNTHETIC0000000", "Serial Number": "SYNTH0001",
                       "Last Backup Date": datetime(2024, 1, 1, 12, 0, 0) if older else datetime(2024, 1, 2, 12, 0, 0)}, fh)
    manifest = {"IsEncrypted": encrypted, "Version": "10.0"}
    class_keys: dict[int, bytes] = {}
    manifest_key = os.urandom(32)
    if encrypted:
        manifest["BackupKeyBag"], class_keys = _keybag(password)
        manifest["ManifestKey"] = struct.pack("<l", 4) + aes_key_wrap(class_keys[4], manifest_key)
    with open(backup / "Manifest.plist", "wb") as fh:
        plistlib.dump(manifest, fh)
    with open(backup / "Status.plist", "wb") as fh:
        plistlib.dump({"IsFullBackup": True, "Date": datetime(2024, 1, 2, 12, 0, 0)}, fh)

    tmp = Path(root) / "_build"
    tmp.mkdir()
    _sms_db(tmp / "sms.db", extra=older)
    _address_book(tmp / "ab.db")
    _call_history(tmp / "calls.db")
    (tmp / "IMG_0001.JPG").write_bytes(_jpeg_with_exif())
    files = [("HomeDomain", "Library/SMS/sms.db", tmp / "sms.db"),
             ("HomeDomain", "Library/AddressBook/AddressBook.sqlitedb", tmp / "ab.db"),
             ("HomeDomain", "Library/CallHistoryDB/CallHistory.storedata", tmp / "calls.db"),
             ("CameraRollDomain", "Media/DCIM/100APPLE/IMG_0001.JPG", tmp / "IMG_0001.JPG")]
    if older:
        (tmp / "IMG_0000.JPG").write_bytes(_jpeg_with_exif())
        files.append(("CameraRollDomain", "Media/DCIM/100APPLE/IMG_0000.JPG", tmp / "IMG_0000.JPG"))
    man_path = tmp / "Manifest.db"
    man = sqlite3.connect(man_path)
    man.execute("CREATE TABLE Files (fileID TEXT PRIMARY KEY, domain TEXT, relativePath TEXT, flags INTEGER, file BLOB)")
    man.execute("INSERT INTO Files VALUES (?, 'HomeDomain', 'Library/SMS', 2, NULL)", (_file_id("HomeDomain", "Library/SMS"),))
    for domain, rel, src in files:
        fid = _file_id(domain, rel)
        dest = backup / fid[:2] / fid
        dest.parent.mkdir(exist_ok=True)
        data = src.read_bytes()
        if encrypted:
            fkey = os.urandom(32)
            dest.write_bytes(_aes_cbc(fkey, data))
            blob = _mbfile(1704067200, struct.pack("<l", 3) + aes_key_wrap(class_keys[3], fkey), len(data))
        else:
            dest.write_bytes(data)
            blob = _mbfile(1704067200, None, len(data))
        man.execute("INSERT INTO Files VALUES (?, ?, ?, 1, ?)", (fid, domain, rel, blob))
    man.commit()
    man.close()
    mdata = man_path.read_bytes()
    (backup / "Manifest.db").write_bytes(_aes_cbc(manifest_key, mdata) if encrypted else mdata)
    for f in tmp.iterdir():
        f.unlink()
    tmp.rmdir()
    return backup
