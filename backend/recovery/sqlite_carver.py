"""Recovery of deleted-content remnants from SQLite databases.

Looks only at legitimately acquired files (working copies). Three regions can hold remnants of
deleted or superseded rows:
  * freelist pages:              whole pages released by DELETE / VACUUM-less shrinking
  * freeblocks / unallocated:    gaps inside live b-tree leaf pages left by deleted cells
  * stale WAL frames:            older page versions in the -wal file superseded by newer frames
Remnants are reported as text fragments with their exact location. Text that still exists in live
rows is dropped, so what remains is content no longer present in the database. A fragment is a real
byte-level remnant, but which row it belonged to is NOT asserted.
"""
from __future__ import annotations

import re
import sqlite3
import struct
from dataclasses import dataclass
from pathlib import Path

from backend.evidence.store import lp

HEADER = b"SQLite format 3\x00"
WAL_MAGIC = (0x377F0682, 0x377F0683)
TEXT_RE = re.compile(rb"(?:[\x20-\x7e]|[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3}){6,}")
MAX_FRAGMENTS = 2000


@dataclass
class Fragment:
    region: str        # freelist / freeblock / unallocated / wal_stale
    page: int
    offset: int        # byte offset within the file (db or wal)
    text: str


def is_sqlite(path: Path) -> bool:
    try:
        with open(lp(path), "rb") as fh:
            return fh.read(16) == HEADER
    except OSError:
        return False


def _page_size(data: bytes) -> int:
    ps = struct.unpack(">H", data[16:18])[0]
    return 65536 if ps == 1 else ps


def freelist_pages(data: bytes, ps: int) -> list[int]:
    trunk = struct.unpack(">I", data[32:36])[0]
    total_pages = len(data) // ps
    seen: set[int] = set()
    pages: list[int] = []
    while 0 < trunk <= total_pages and trunk not in seen:
        seen.add(trunk)
        pages.append(trunk)
        base = (trunk - 1) * ps
        nxt, count = struct.unpack(">II", data[base:base + 8])
        for i in range(min(count, (ps - 8) // 4)):
            leaf = struct.unpack(">I", data[base + 8 + 4 * i:base + 12 + 4 * i])[0]
            if 0 < leaf <= total_pages:
                pages.append(leaf)
        trunk = nxt
    return pages


def leaf_gaps(page: bytes, page_no: int) -> list[tuple[str, int, int]]:
    """(region, start, end) of freeblocks and the unallocated gap in a b-tree leaf page."""
    hdr = 100 if page_no == 1 else 0
    if len(page) < hdr + 8 or page[hdr] not in (0x0A, 0x0D):
        return []
    first_fb, ncells, content = struct.unpack(">HHH", page[hdr + 1:hdr + 7])
    content = content or 65536
    gaps = []
    ptr_end = hdr + 8 + 2 * ncells
    if ptr_end < content <= len(page):
        gaps.append(("unallocated", ptr_end, content))
    fb, guard = first_fb, 0
    while fb and fb + 4 <= len(page) and guard < 1000:
        nxt, size = struct.unpack(">HH", page[fb:fb + 4])
        if size < 4:
            break
        gaps.append(("freeblock", fb + 4, min(fb + size, len(page))))
        fb, guard = nxt, guard + 1
    return gaps


def _strings(buf: bytes, base_offset: int):
    for m in TEXT_RE.finditer(buf):
        raw = m.group()
        text = raw.decode("utf-8", "replace").strip()
        if len(text) >= 6 and len(set(text)) > 2:
            yield base_offset + m.start(), text


def live_text(db_path: Path) -> str:
    """All current text values (and schema SQL), joined, used to discard fragments of live data."""
    parts: list[str] = []
    try:
        con = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    except sqlite3.Error:
        return ""
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        parts += [r[0] or "" for r in con.execute("SELECT sql FROM sqlite_master")]
        for t in tables:
            try:
                for row in con.execute(f'SELECT * FROM "{t}" LIMIT 200000'):
                    for v in row:
                        if isinstance(v, str):
                            parts.append(v)
                        elif isinstance(v, bytes) and len(v) < 65536:
                            parts.append(v.decode("utf-8", "ignore"))
            except sqlite3.Error:
                continue
    except sqlite3.Error:
        pass
    finally:
        con.close()
    return "\x00".join(parts)


def _in_live(text: str, live: str) -> bool:
    n = len(text)
    return any(text[k:n - j] in live for k in range(4) for j in range(4) if n - k - j >= 6)


def carve(db_path: Path) -> tuple[list[Fragment], dict]:
    """Carve remnants from a SQLite working copy (and its -wal file if present)."""
    with open(lp(db_path), "rb") as fh:
        data = fh.read()
    stats = {"page_size": 0, "pages": 0, "freelist_pages": 0, "leaf_pages_with_gaps": 0, "wal_frames": 0,
             "wal_stale_frames": 0, "fragments_total": 0, "fragments_new": 0}
    if not data.startswith(HEADER):
        return [], stats
    ps = _page_size(data)
    stats["page_size"], stats["pages"] = ps, len(data) // ps
    raw: list[Fragment] = []
    free = set(freelist_pages(data, ps))
    stats["freelist_pages"] = len(free)
    for pno in sorted(free):
        base = (pno - 1) * ps
        for off, txt in _strings(data[base:base + ps], base):
            raw.append(Fragment("freelist", pno, off, txt))
    for pno in range(1, len(data) // ps + 1):
        if pno in free:
            continue
        base = (pno - 1) * ps
        gaps = leaf_gaps(data[base:base + ps], pno)
        if gaps:
            stats["leaf_pages_with_gaps"] += 1
        for region, a, b in gaps:
            for off, txt in _strings(data[base + a:base + b], base + a):
                raw.append(Fragment(region, pno, off, txt))

    wal = Path(str(db_path) + "-wal")
    if Path(lp(wal)).exists():
        with open(lp(wal), "rb") as fh:
            w = fh.read()
        if len(w) >= 32 and struct.unpack(">I", w[:4])[0] in WAL_MAGIC:
            wps = struct.unpack(">I", w[8:12])[0]
            salts = w[16:24]
            frames = []
            off = 32
            while off + 24 + wps <= len(w):
                pno = struct.unpack(">I", w[off:off + 4])[0]
                frames.append((off, pno, w[off + 8:off + 16] == salts))
                off += 24 + wps
            stats["wal_frames"] = len(frames)
            last_valid: dict[int, int] = {}
            for fo, pno, valid in frames:
                if valid:
                    last_valid[pno] = fo
            for fo, pno, valid in frames:
                if valid and last_valid.get(pno) == fo:
                    continue  # current version of the page; its live rows are in the database view
                stats["wal_stale_frames"] += 1
                for o, txt in _strings(w[fo + 24:fo + 24 + wps], fo + 24):
                    raw.append(Fragment("wal_stale", pno, o, txt))

    stats["fragments_total"] = len(raw)
    live = live_text(db_path)
    seen: set[str] = set()
    out: list[Fragment] = []
    for f in raw:
        # Record-header bytes adjacent to a string can be printable, so also test with up to 3 chars trimmed per side.
        if f.text in seen or _in_live(f.text, live):
            continue
        seen.add(f.text)
        out.append(f)
        if len(out) >= MAX_FRAGMENTS:
            break
    stats["fragments_new"] = len(out)
    return out, stats
