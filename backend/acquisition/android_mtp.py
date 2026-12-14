"""Android media acquisition over MTP (File transfer mode), without USB debugging.

Owner-consented: the owner unlocked the phone, chose File transfer and granted data access. UMFS
copies media and document files from the phone's shared storage into the evidence vault, hashing
each file and preserving the device's file timestamp. No debugging, rooting or security bypass.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from backend.devices import mtp
from backend.evidence.store import lp

from .base import JobContext, ingest_media


def _safe(name: str) -> str:
    keep = "".join(c if (c.isalnum() or c in "._- ") else "_" for c in name).strip()
    return keep[:120] or "file"

DEFAULT_OPTIONS = {"roots": None, "include_docs": True}


class MtpMediaAcquisition:
    def __init__(self, ctx: JobContext, serial: str, options: dict):
        self.ctx = ctx
        self.serial = serial
        self.opts = {**DEFAULT_OPTIONS, **options}
        self.raw_dir = ctx.job_dir / "original" / "mtp"

    def run(self) -> None:
        if not mtp.available():
            raise RuntimeError("MTP support is unavailable on this system (pywin32 not installed).")
        try:
            roots = self.opts.get("roots") or mtp.storage_roots(self.serial)
        except mtp.MtpError as exc:
            raise RuntimeError(str(exc))
        self.ctx.progress(0, f"Scanning device storage: {', '.join(roots)}")
        files = mtp.walk_media(self.serial, roots, bool(self.opts["include_docs"]),
                               should_cancel=self.ctx.should_cancel)
        self.ctx.check_cancel()
        if not files:
            src = self.ctx.begin_source("MTP media scan", "filesystem", "/".join(roots))
            self.ctx.end_source(src, "skipped", "No media or document files were found in the selected storage.")
            return

        total = len(files)
        self.ctx.log(f"MTP scan found {total} candidate files across roots: {roots}")
        # Group by top-level folder so each shows as its own source with its own outcome.
        groups: dict[str, list[mtp.MtpFile]] = {}
        for f in files:
            top = "/".join(f.rel_path.split("/")[:2]) or f.rel_path
            groups.setdefault(top, []).append(f)

        done = 0
        # Shell CopyHere cannot write to vault paths longer than MAX_PATH, so copy into a short-lived
        # staging dir first, then move the file into the vault (which handles long paths via lp()).
        stage_root = Path(tempfile.mkdtemp(prefix="umfs_mtp_"))
        try:
            for top, group in groups.items():
                src = self.ctx.begin_source(f"MTP: {top}", "filesystem", top)
                copied = failed = 0
                for i, f in enumerate(group):
                    self.ctx.check_cancel()
                    try:
                        staged = mtp.copy_file(self.serial, f, stage_root)
                    except mtp.MtpError as exc:
                        failed += 1
                        self.ctx.log(f"Copy failed: {f.rel_path}: {exc}")
                        continue
                    # Move into the vault under a flattened, unique name; full provenance is in device_path.
                    dest = self.raw_dir / Path(f.rel_path).parent
                    dest_file = dest / f"{done:05d}_{_safe(f.name)}"
                    os.makedirs(lp(dest), exist_ok=True)
                    shutil.move(lp(staged), lp(dest_file))
                    got = os.stat(lp(dest_file)).st_size
                    if got != f.size and f.size:
                        self.ctx.log(f"Size mismatch for {f.rel_path}: got {got}, expected {f.size}")
                    # MTP copy time is not the device time; pass the device's own timestamp explicitly.
                    item = self.ctx.store.register(self.ctx.session, job=self.ctx.job, source=src, path=dest_file,
                                                   device_path=f"MTP::{f.rel_path}", actor_id=self.ctx.actor_id,
                                                   source_modified=f.modified_dt, use_fs_mtime=False)
                    ingest_media(self.ctx, item)
                    copied += 1
                    done += 1
                    if done % 10 == 0:
                        self.ctx.session.commit()
                        self.ctx.progress(int(100 * done / total), f"Copied {done}/{total}: {f.name}")
                status = "success" if not failed else ("partial" if copied else "failed")
                self.ctx.end_source(src, status, f"{failed} file(s) could not be copied" if failed else "",
                                    items=copied)
        finally:
            shutil.rmtree(stage_root, ignore_errors=True)
        self.ctx.progress(100, f"MTP media acquisition finished ({done} files)")
