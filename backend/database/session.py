"""Database engine, session factory and versioned schema migrations."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from .models import Base

log = logging.getLogger(__name__)


def _migration_1(conn) -> None:
    """Initial schema."""
    Base.metadata.create_all(conn)


# Append new migrations here; never edit an already released migration.
MIGRATIONS: list[tuple[int, str, Callable]] = [
    (1, "initial schema", _migration_1),
]


def make_engine(db_path: Path | str) -> Engine:
    url = "sqlite://" if str(db_path) == ":memory:" else f"sqlite:///{Path(db_path).as_posix()}"
    engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        if str(db_path) != ":memory:":
            cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

    return engine


def current_version(engine: Engine) -> int:
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, "
                          "description TEXT, applied_at TEXT DEFAULT CURRENT_TIMESTAMP)"))
        row = conn.execute(text("SELECT MAX(version) FROM schema_version")).scalar()
        return int(row or 0)


def migrate(engine: Engine) -> int:
    version = current_version(engine)
    for num, desc, fn in MIGRATIONS:
        if num > version:
            log.info("Applying migration %s: %s", num, desc)
            with engine.begin() as conn:
                fn(conn)
                conn.execute(text("INSERT INTO schema_version (version, description) VALUES (:v, :d)"),
                             {"v": num, "d": desc})
            version = num
    return version


class Database:
    def __init__(self, db_path: Path | str):
        self.path = db_path
        self.engine = make_engine(db_path)
        self.version = migrate(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)

    def session(self) -> Session:
        return self.Session()
