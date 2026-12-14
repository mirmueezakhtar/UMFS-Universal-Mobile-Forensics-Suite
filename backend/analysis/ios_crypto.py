"""Decryption of encrypted iOS backups (iOS 10.2+) using the owner-provided backup password.

This implements Apple's documented backup keybag scheme: the password unwraps the class keys in
Manifest.plist's BackupKeyBag, the class keys unwrap the ManifestKey and per-file keys, and the
files are AES-256-CBC encrypted. Nothing here bypasses security: without the correct password
nothing can be decrypted.
"""
from __future__ import annotations

import hashlib
import plistlib
import struct
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.keywrap import InvalidUnwrap, aes_key_unwrap

from backend.evidence.store import lp

WRAP_PASSCODE = 2
CLASSKEY_TAGS = {b"CLAS", b"WRAP", b"WPKY", b"KTYP", b"PBKY"}
CHUNK = 1024 * 1024


class WrongPassword(Exception):
    pass


class BackupCryptoError(Exception):
    pass


def _tlv(blob: bytes):
    i = 0
    while i + 8 <= len(blob):
        tag = blob[i:i + 4]
        length = struct.unpack(">L", blob[i + 4:i + 8])[0]
        yield tag, blob[i + 8:i + 8 + length]
        i += 8 + length


class Keybag:
    def __init__(self, blob: bytes):
        self.attrs: dict[bytes, object] = {}
        self.class_keys: dict[int, dict] = {}
        self.uuid = None
        self.wrap = None
        current = None
        for tag, data in _tlv(blob):
            value = struct.unpack(">L", data)[0] if len(data) == 4 else data
            if tag == b"UUID" and self.uuid is None:
                self.uuid = value
            elif tag == b"WRAP" and self.wrap is None:
                self.wrap = value
            elif tag == b"UUID":
                if current is not None:
                    self.class_keys[current[b"CLAS"]] = current
                current = {b"UUID": value}
            elif tag in CLASSKEY_TAGS and current is not None:
                current[tag] = value
            else:
                self.attrs[tag] = value
        if current is not None:
            self.class_keys[current[b"CLAS"]] = current

    def unlock(self, password: str) -> None:
        try:
            dpsl, dpic = self.attrs[b"DPSL"], self.attrs[b"DPIC"]
            salt, iters = self.attrs[b"SALT"], self.attrs[b"ITER"]
        except KeyError as exc:
            raise BackupCryptoError(f"Keybag is missing attribute {exc}; unsupported backup format (pre-iOS 10.2?)")
        k1 = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), dpsl, dpic, 32)
        passcode_key = hashlib.pbkdf2_hmac("sha1", k1, salt, iters, 32)
        unlocked = 0
        for ck in self.class_keys.values():
            if b"WPKY" in ck and ck.get(b"WRAP", 0) & WRAP_PASSCODE:
                try:
                    ck[b"KEY"] = aes_key_unwrap(passcode_key, ck[b"WPKY"])
                except InvalidUnwrap:
                    raise WrongPassword("Incorrect backup password.")
                unlocked += 1
        if not unlocked:
            raise BackupCryptoError("No password-protected class keys found in the keybag.")

    def unwrap(self, protection_class: int, wrapped: bytes) -> bytes:
        ck = self.class_keys.get(protection_class)
        if not ck or b"KEY" not in ck:
            raise BackupCryptoError(f"Class key {protection_class} is not available.")
        return aes_key_unwrap(ck[b"KEY"], wrapped)


def _decrypt_stream(key: bytes, src: Path, dst: Path, size: int | None) -> None:
    dec = Cipher(algorithms.AES(key), modes.CBC(b"\x00" * 16)).decryptor()
    Path(lp(dst)).parent.mkdir(parents=True, exist_ok=True)
    out = bytearray()
    with open(lp(src), "rb") as fi, open(lp(dst), "wb") as fo:
        for chunk in iter(lambda: fi.read(CHUNK), b""):
            out += dec.update(chunk)
            if len(out) > 2 * CHUNK:  # keep the last block back for unpadding
                fo.write(out[:-32])
                del out[:-32]
        out += dec.finalize()
        written = fo.tell()
        if size is not None:
            out = out[:max(0, size - written)]
        elif out and 1 <= out[-1] <= 16 and out.endswith(bytes([out[-1]]) * out[-1]):
            out = out[:-out[-1]]
        fo.write(out)


def mbfile_key(blob: bytes) -> tuple[int, bytes, int | None] | None:
    """(protection class, wrapped key, plaintext size) from an MBFile record; None if not encrypted."""
    try:
        p = plistlib.loads(blob)
        objs = p["$objects"]
        root = objs[p["$top"]["root"].data]
        ek = root.get("EncryptionKey")
        if ek is None:
            return None
        data = objs[ek.data]["NS.data"] if isinstance(ek, plistlib.UID) else ek
        return struct.unpack("<l", data[:4])[0], data[4:], root.get("Size")
    except Exception:
        return None


class EncryptedBackup:
    def __init__(self, backup_dir: Path, password: str):
        self.dir = Path(backup_dir)
        with open(self.dir / "Manifest.plist", "rb") as fh:
            manifest = plistlib.load(fh)
        if not manifest.get("IsEncrypted"):
            raise BackupCryptoError("Backup is not encrypted.")
        if "BackupKeyBag" not in manifest or "ManifestKey" not in manifest:
            raise BackupCryptoError("Encrypted backup lacks BackupKeyBag/ManifestKey (unsupported iOS version).")
        self.keybag = Keybag(manifest["BackupKeyBag"])
        self.keybag.unlock(password)
        mk = manifest["ManifestKey"]
        self.manifest_key = self.keybag.unwrap(struct.unpack("<l", mk[:4])[0], mk[4:])

    def decrypt_manifest(self, dest: Path) -> Path:
        _decrypt_stream(self.manifest_key, self.dir / "Manifest.db", dest, None)
        with open(dest, "rb") as fh:
            if fh.read(16) != b"SQLite format 3\x00":
                raise BackupCryptoError("Manifest.db did not decrypt to a SQLite database.")
        return dest

    def decrypt_file(self, src: Path, dest: Path, blob: bytes) -> bool:
        """Decrypt one backup file. Returns False when the record carries no key (stored unencrypted)."""
        info = mbfile_key(blob)
        if info is None:
            return False
        cls, wrapped, size = info
        key = self.keybag.unwrap(cls, wrapped)
        _decrypt_stream(key, src, dest, size)
        return True
