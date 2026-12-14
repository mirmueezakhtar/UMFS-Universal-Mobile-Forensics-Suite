"""MTP / Windows Portable Device access for phones connected in 'File transfer' mode.

This is an owner-consented path: the device owner unlocks the phone, selects the USB 'File transfer'
(MTP) mode and taps 'Allow access to device data'. Windows then exposes the phone's storage as a
portable device. UMFS reads media and document files from it over the standard Windows shell, with
no USB debugging, no rooting and no security bypass. Private app data, contacts, SMS and call logs
are NOT exposed over MTP; those still require authorized ADB or a backup.

Only available on Windows (needs pywin32). Every operation initializes COM for its thread.
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

try:
    import pythoncom
    import win32com.client
    _HAVE = sys.platform == "win32"
except ImportError:  # pragma: no cover - non-Windows / missing pywin32
    _HAVE = False

SSF_DRIVES = 17  # "This PC" shell namespace

# CopyHere option flags: no progress UI, yes-to-all, no dir-create confirm, no error UI, no recycle.
_COPY_FLAGS = 4 | 16 | 512 | 1024

_DRIVE_RE = re.compile(r"^[A-Za-z]:\\?$")
# The device's real USB serial sits between the vid&pid token and the next '#' in the MTP shell path,
# e.g. ...usb#vid_22d9&pid_200b#8HDMT8HIGQBE6TSO#{guid}. Extracting it gives a stable device identity.
_SERIAL_RE = re.compile(r"vid_[0-9a-f]{4}&pid_[0-9a-f]{4}#([^#\\/]+)", re.I)

MEDIA_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".heif", ".tif", ".tiff", ".dng",
              ".mp4", ".mov", ".m4v", ".3gp", ".avi", ".mkv", ".webm",
              ".mp3", ".m4a", ".aac", ".wav", ".amr", ".ogg", ".opus", ".flac"}
DOC_EXTS = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".rtf", ".csv", ".epub", ".vcf"}

# Folders not worth (or not able) to pull over MTP.
SKIP_DIRS = {"android/data", "android/obb"}


def available() -> bool:
    return _HAVE


class MtpError(Exception):
    pass


@contextmanager
def _com():
    pythoncom.CoInitialize()
    try:
        yield win32com.client.Dispatch("Shell.Application")
    finally:
        pythoncom.CoUninitialize()


@dataclass
class MtpDeviceInfo:
    name: str
    serial: str
    shell_path: str


@dataclass
class MtpFile:
    name: str                # real filename WITH extension (from System.FileName; shell Name hides it)
    rel_path: str            # path within the device, e.g. "Internal Storage/DCIM/Camera/IMG.jpg"
    size: int
    is_folder: bool
    modified: str
    shell_name: str = ""     # the extension-less display name the shell uses for ParseName/navigation
    modified_dt: datetime | None = None  # device-side last-modified time (naive UTC), never the copy time
    item: object = field(default=None, repr=False)  # the live COM FolderItem


def _is_portable(folder_item) -> bool:
    try:
        return bool(folder_item.IsFolder) and not _DRIVE_RE.match(folder_item.Path or "")
    except Exception:
        return False


def _serial_from_path(path: str) -> str:
    m = _SERIAL_RE.search(path or "")
    if m:
        return m.group(1).upper()
    # Stable fallback (hashlib, not the per-process-randomized built-in hash) so identity never shifts.
    return "MTP" + hashlib.sha1((path or "").encode("utf-8", "replace")).hexdigest()[:13].upper()


def list_devices() -> list[MtpDeviceInfo]:
    """Portable devices whose storage Windows can currently read (phone unlocked, access granted)."""
    if not _HAVE:
        return []
    out: list[MtpDeviceInfo] = []
    with _com() as shell:
        ns = shell.NameSpace(SSF_DRIVES)
        if ns is None:
            return []
        for it in ns.Items():
            if _is_portable(it):
                path = it.Path or it.Name
                out.append(MtpDeviceInfo(name=str(it.Name), serial=_serial_from_path(path), shell_path=path))
    return out


def _find_device_folder(shell, serial: str):
    ns = shell.NameSpace(SSF_DRIVES)
    if ns is None:
        return None
    for it in ns.Items():
        if _is_portable(it) and _serial_from_path(it.Path or it.Name) == serial:
            return it.GetFolder
    return None


def list_children(serial: str, rel_path: str = "") -> list[MtpFile]:
    """Immediate children of a folder inside the device (rel_path uses '/' separators)."""
    if not _HAVE:
        return []
    with _com() as shell:
        folder = _find_device_folder(shell, serial)
        if folder is None:
            raise MtpError("Device is not accessible. Unlock the phone and tap 'Allow access to device data'.")
        for part in [p for p in rel_path.split("/") if p]:
            nxt = folder.ParseName(part)
            if nxt is None or not nxt.IsFolder:
                raise MtpError(f"Folder not found on device: {rel_path}")
            folder = nxt.GetFolder
        return _children(folder, rel_path)


def _real_name(it) -> str:
    """The true filename with extension. The shell Name hides known extensions for MTP items."""
    try:
        fn = it.ExtendedProperty("System.FileName")
        if fn:
            return str(fn)
    except Exception:
        pass
    return str(it.Name)


def _device_modified(it) -> datetime | None:
    """The file's last-modified time as stored ON THE DEVICE (not the copy time). Best effort."""
    try:
        val = it.ExtendedProperty("System.DateModified")
    except Exception:
        return None
    if not val:
        return None
    try:
        # pywin32 returns a COM time (PyTime) that behaves as a Unix timestamp via int().
        ts = int(val)
        if ts > 0:
            return datetime.fromtimestamp(ts, timezone.utc).replace(tzinfo=None, microsecond=0)
    except (TypeError, ValueError, OSError):
        pass
    return None


def _children(folder, rel_prefix: str) -> list[MtpFile]:
    out = []
    for it in folder.Items():
        try:
            size = int(it.ExtendedProperty("System.Size") or 0)
        except Exception:
            size = int(getattr(it, "Size", 0) or 0)
        is_folder = bool(it.IsFolder)
        name = str(it.Name) if is_folder else _real_name(it)
        rel = f"{rel_prefix}/{name}".strip("/")
        out.append(MtpFile(name=name, rel_path=rel, size=size, is_folder=is_folder,
                           modified=str(getattr(it, "ModifyDate", "") or ""), shell_name=str(it.Name),
                           modified_dt=None if is_folder else _device_modified(it), item=it))
    return out


def storage_roots(serial: str) -> list[str]:
    """Top-level storage names on the device, e.g. ['Internal Storage', 'SD card']."""
    return [f.name for f in list_children(serial) if f.is_folder]


def _wait_for_copy(dest_dir: Path, before: set[str], size: int, timeout: float = 300.0) -> Path | None:
    """CopyHere is asynchronous and names the file itself; wait for the new entry to appear and stabilize."""
    deadline = time.time() + timeout
    last, stable = -1, 0
    while time.time() < deadline:
        new = [dest_dir / n for n in set(os.listdir(dest_dir)) - before]
        if new:
            target = max(new, key=lambda p: p.stat().st_size if p.exists() else 0)
            cur = target.stat().st_size if target.exists() else -1
            if cur == last and (size == 0 or cur >= size):
                stable += 1
                if stable >= 2:
                    return target
            else:
                stable = 0
            last = cur
        time.sleep(0.3)
    new = [dest_dir / n for n in set(os.listdir(dest_dir)) - before]
    return new[0] if new else None


def copy_file(serial: str, mtp_file: MtpFile, dest_dir: Path) -> Path:
    """Copy one file from the device into dest_dir. CopyHere sets the name; returns the local path."""
    if not _HAVE:
        raise MtpError("MTP support is unavailable (pywin32 not installed).")
    dest_dir.mkdir(parents=True, exist_ok=True)
    with _com() as shell:
        folder = _find_device_folder(shell, serial)
        if folder is None:
            raise MtpError("Device became inaccessible during acquisition.")
        # Navigate the parent folders (folder names carry no hidden extension, so rel_path parts match).
        for part in [p for p in mtp_file.rel_path.split("/") if p][:-1]:
            nxt = folder.ParseName(part)
            if nxt is None:
                raise MtpError(f"Path disappeared on device: {mtp_file.rel_path}")
            folder = nxt.GetFolder
        # ParseName is unreliable for MTP file leaves, so match the item by its shell/real name directly.
        item = None
        for it in folder.Items():
            if str(it.Name) == mtp_file.shell_name or _real_name(it) == mtp_file.name:
                item = it
                break
        if item is None:
            raise MtpError(f"File disappeared on device: {mtp_file.rel_path}")
        before = set(os.listdir(dest_dir))
        shell.NameSpace(str(dest_dir)).CopyHere(item, _COPY_FLAGS)
        result = _wait_for_copy(dest_dir, before, mtp_file.size)
    if result is None or not result.exists():
        raise MtpError(f"Copy did not complete for {mtp_file.name}")
    return result


def walk_media(serial: str, roots: list[str] | None, include_docs: bool, max_files: int = 100000,
               should_cancel=lambda: False) -> list[MtpFile]:
    """Depth-first collection of media (and optionally document) files from the given storage roots."""
    collected: list[MtpFile] = []
    start = [r for r in (roots or storage_roots(serial))]
    stack = list(start)
    wanted = MEDIA_EXTS | (DOC_EXTS if include_docs else set())
    while stack and len(collected) < max_files:
        if should_cancel():
            break
        rel = stack.pop()
        try:
            children = list_children(serial, rel)
        except MtpError:
            continue
        for ch in children:
            if ch.is_folder:
                if ch.rel_path.lower().split("/", 1)[-1] in SKIP_DIRS or ch.rel_path.lower() in SKIP_DIRS:
                    continue
                stack.append(ch.rel_path)
            elif os.path.splitext(ch.name)[1].lower() in wanted:
                collected.append(ch)
    return collected
