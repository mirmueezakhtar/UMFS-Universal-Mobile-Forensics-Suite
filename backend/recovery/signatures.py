"""File-signature (magic number) identification."""
from __future__ import annotations

EXPECTED = {
    ".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".gif": "gif", ".pdf": "pdf", ".bmp": "bmp", ".webp": "webp",
    ".zip": "zip", ".docx": "zip", ".xlsx": "zip", ".pptx": "zip", ".apk": "zip", ".odt": "zip", ".epub": "zip",
    ".ipa": "zip", ".db": "sqlite", ".sqlite": "sqlite", ".sqlite3": "sqlite", ".sqlitedb": "sqlite",
    ".storedata": "sqlite", ".mp4": "ftyp", ".mov": "ftyp", ".m4v": "ftyp", ".m4a": "ftyp", ".3gp": "ftyp",
    ".heic": "ftyp", ".heif": "ftyp", ".mp3": "mp3", ".ogg": "ogg", ".opus": "ogg", ".gz": "gzip", ".wav": "wav",
    ".amr": "amr", ".7z": "7z", ".rar": "rar", ".plist": "plist",
}


def detect(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        return "zip"
    if head.startswith(b"SQLite format 3\x00"):
        return "sqlite"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "ftyp"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "wav"
    if head.startswith(b"BM"):
        return "bmp"
    if head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3"
    if head.startswith(b"OggS"):
        return "ogg"
    if head.startswith(b"\x1f\x8b"):
        return "gzip"
    if head.startswith(b"#!AMR"):
        return "amr"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if head.startswith(b"Rar!"):
        return "rar"
    if head.startswith(b"bplist00") or head.lstrip().startswith(b"<?xml"):
        return "plist"
    return None


def check(name: str, head: bytes) -> tuple[str | None, str | None]:
    """(expected, detected) when the content does not match the extension, else (None, None)."""
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    expected = EXPECTED.get(ext)
    if not expected or not head:
        return None, None
    found = detect(head)
    if found == expected:
        return None, None
    return expected, found
