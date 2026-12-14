"""Application configuration and data-directory resolution."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path

APP_NAME = "UMFS"
APP_FULL_NAME = "Universal Mobile Forensics Suite"
APP_VERSION = "0.6.0"
APP_TAGLINE = "Connect. Acquire. Analyze. Recover. Verify. Report."

# Source checkout: the UMFS folder. Frozen build (PyInstaller): the folder containing UMFS.exe,
# so external tools can be shipped next to the executable in tools\.
PROJECT_ROOT = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
                else Path(__file__).resolve().parents[2])


def data_root() -> Path:
    """Root folder for the database, logs and evidence vault.

    Overridable with the UMFS_DATA_DIR environment variable (used by tests).
    """
    override = os.environ.get("UMFS_DATA_DIR")
    if override:
        root = Path(override)
    else:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
        root = Path(base) / APP_NAME
    root.mkdir(parents=True, exist_ok=True)
    return root


@dataclass
class Settings:
    adb_path: str = ""
    libimobiledevice_dir: str = ""
    exiftool_path: str = ""
    evidence_root: str = ""
    session_lock_minutes: int = 15
    device_poll_seconds: float = 3.0
    display_timezone: str = "local"  # "local" or "utc"

    @staticmethod
    def path() -> Path:
        return data_root() / "settings.json"

    @classmethod
    def load(cls) -> "Settings":
        p = cls.path()
        if not p.exists():
            return cls()
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in known})

    def save(self) -> None:
        self.path().write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    def evidence_dir(self) -> Path:
        p = Path(self.evidence_root) if self.evidence_root else data_root() / "evidence"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @staticmethod
    def database_path() -> Path:
        return data_root() / "umfs.db"
