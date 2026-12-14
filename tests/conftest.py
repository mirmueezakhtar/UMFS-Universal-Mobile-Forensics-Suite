import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "umfsdata"
    d.mkdir()
    monkeypatch.setenv("UMFS_DATA_DIR", str(d))
    return d


@pytest.fixture()
def env(data_dir):
    """Fresh database, store and an admin user."""
    from backend.core.config import Settings
    from backend.database.session import Database
    from backend.evidence.store import EvidenceStore
    from backend.security.auth import create_user, seed_roles

    settings = Settings()
    db = Database(data_dir / "test.db")
    s = db.session()
    seed_roles(s)
    user = create_user(s, "examiner1", "Test Examiner", "Str0ng-pass!", "Administrator")
    store = EvidenceStore(settings.evidence_dir())
    yield {"db": db, "session": s, "user": user, "store": store, "settings": settings}
    s.close()
    db.engine.dispose()


def make_case(session, user, number="CASE-001"):
    from backend.database.models import Case
    c = Case(case_number=number, title="Synthetic test case", lead_investigator_id=user.id)
    session.add(c)
    session.commit()
    return c
