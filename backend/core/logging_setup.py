"""Application-wide diagnostic logging (separate from the tamper-evident audit log)."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from .config import data_root


def configure_logging(level: int = logging.INFO) -> None:
    log_dir = data_root() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    if any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        return
    root.setLevel(level)
    fh = RotatingFileHandler(log_dir / "umfs.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.addHandler(sh)
