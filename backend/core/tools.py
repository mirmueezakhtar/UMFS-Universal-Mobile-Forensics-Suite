"""Locating and running external forensic tools (adb, libimobiledevice, exiftool)."""
from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .config import PROJECT_ROOT, Settings

log = logging.getLogger(__name__)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
_EXE = ".exe" if sys.platform == "win32" else ""


@dataclass
class CommandResult:
    args: list[str]
    returncode: int
    stdout: bytes
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def text(self) -> str:
        return self.stdout.decode("utf-8", errors="replace")


def run(args: Sequence[str], timeout: float | None = 60, stdout_file: Path | None = None) -> CommandResult:
    """Run a command without a shell. Never raises for process failures."""
    args = [str(a) for a in args]
    log.debug("exec: %s", args)
    try:
        if stdout_file is not None:
            with open(stdout_file, "wb") as fh:
                proc = subprocess.run(args, stdout=fh, stderr=subprocess.PIPE, timeout=timeout,
                                      creationflags=_NO_WINDOW, stdin=subprocess.DEVNULL)
            return CommandResult(args, proc.returncode, b"", proc.stderr.decode("utf-8", "replace"))
        proc = subprocess.run(args, capture_output=True, timeout=timeout,
                              creationflags=_NO_WINDOW, stdin=subprocess.DEVNULL)
        return CommandResult(args, proc.returncode, proc.stdout, proc.stderr.decode("utf-8", "replace"))
    except FileNotFoundError:
        return CommandResult(args, -2, b"", f"Executable not found: {args[0]}")
    except subprocess.TimeoutExpired:
        return CommandResult(args, -1, b"", f"Timed out after {timeout}s")
    except OSError as exc:
        return CommandResult(args, -3, b"", str(exc))


def _bundled(*parts: str) -> Path:
    return PROJECT_ROOT.joinpath("tools", *parts)


def find_adb(settings: Settings) -> str | None:
    candidates = [settings.adb_path] if settings.adb_path else []
    candidates.append(str(_bundled("platform-tools", "adb" + _EXE)))
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return shutil.which("adb")


def find_imobiledevice(settings: Settings, name: str) -> str | None:
    """Find a libimobiledevice executable such as idevice_id or ideviceinfo."""
    dirs = [settings.libimobiledevice_dir] if settings.libimobiledevice_dir else []
    dirs.append(str(_bundled("libimobiledevice")))
    for d in dirs:
        if d:
            p = Path(d) / (name + _EXE)
            if p.is_file():
                return str(p)
    return shutil.which(name)


def find_exiftool(settings: Settings) -> str | None:
    candidates = [settings.exiftool_path] if settings.exiftool_path else []
    candidates += [str(_bundled("exiftool", "exiftool" + _EXE)), str(_bundled("exiftool", "exiftool(-k)" + _EXE))]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return shutil.which("exiftool")


def tool_status(settings: Settings) -> dict[str, str | None]:
    return {
        "adb": find_adb(settings),
        "idevice_id": find_imobiledevice(settings, "idevice_id"),
        "ideviceinfo": find_imobiledevice(settings, "ideviceinfo"),
        "idevicepair": find_imobiledevice(settings, "idevicepair"),
        "idevicebackup2": find_imobiledevice(settings, "idevicebackup2"),
        "exiftool": find_exiftool(settings),
    }
