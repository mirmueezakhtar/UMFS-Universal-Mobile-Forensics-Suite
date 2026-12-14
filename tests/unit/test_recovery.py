import shutil
import sqlite3

from backend.recovery import signatures
from backend.recovery.sqlite_carver import carve


def _make_db(path, journal="DELETE"):
    con = sqlite3.connect(path)
    con.execute(f"PRAGMA journal_mode={journal}")
    con.execute("PRAGMA secure_delete=OFF")
    con.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
    return con


def test_carves_deleted_rows_but_not_live_rows(tmp_path):
    db = tmp_path / "a.db"
    con = _make_db(db)
    con.executemany("INSERT INTO notes (body) VALUES (?)",
                    [(f"KEEP-live-row-{i:04d}-" + "x" * 50,) for i in range(40)] +
                    [(f"GONE-deleted-row-{i:04d}-" + "y" * 50,) for i in range(400)])
    con.commit()
    con.execute("DELETE FROM notes WHERE body LIKE 'GONE%'")
    con.commit()
    con.close()
    frags, stats = carve(db)
    texts = " ".join(f.text for f in frags)
    assert "GONE-deleted-row" in texts
    assert "KEEP-live-row" not in texts
    assert stats["freelist_pages"] > 0 or stats["leaf_pages_with_gaps"] > 0


def test_carves_stale_wal_frames(tmp_path):
    src = tmp_path / "w.db"
    con = _make_db(src, "WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("INSERT INTO notes (body) VALUES ('ORIGINAL-wal-version-of-the-text')")
    con.commit()
    con.execute("UPDATE notes SET body='REPLACED-current-text-value'")
    con.commit()
    work = tmp_path / "copy.db"
    shutil.copy(src, work)
    shutil.copy(str(src) + "-wal", str(work) + "-wal")
    con.close()
    frags, stats = carve(work)
    assert stats["wal_stale_frames"] >= 1
    regions = {f.region for f in frags if "ORIGINAL-wal-version" in f.text}
    assert "wal_stale" in regions
    assert not any("REPLACED-current" in f.text for f in frags)


def test_signature_check():
    assert signatures.check("photo.jpg", b"\xff\xd8\xff\xe0rest") == (None, None)
    assert signatures.check("photo.jpg", b"%PDF-1.7") == ("jpeg", "pdf")
    assert signatures.check("video.mp4", b"\x00\x00\x00\x18ftypmp42") == (None, None)
    assert signatures.check("noext", b"%PDF") == (None, None)
