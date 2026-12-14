"""UMFS — Universal Mobile Forensics Suite. Application entry point."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox

from backend.core.config import APP_FULL_NAME, APP_NAME, APP_VERSION, Settings
from backend.core.logging_setup import configure_logging
from backend.database.session import Database
from backend.security.audit import audit
from backend.security.auth import create_user, seed_roles, user_count


def main() -> int:
    configure_logging()
    log = logging.getLogger("umfs")
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setFont(QFont("Segoe UI", 10))

    from desktop.ui import theme
    app.setStyleSheet(theme.STYLESHEET)
    app.setWindowIcon(theme.glyph_icon("integrity", theme.ACCENT, 64))

    settings = Settings.load()
    try:
        db = Database(Settings.database_path())
    except Exception as exc:
        log.exception("Database initialisation failed")
        QMessageBox.critical(None, APP_NAME, f"Could not open the case database:\n{exc}")
        return 1
    log.info("%s %s started; database schema v%s at %s", APP_FULL_NAME, APP_VERSION, db.version, db.path)

    session = db.session()
    seed_roles(session)
    audit(session, None, "app.start", "", {"version": APP_VERSION, "schema": db.version})

    # Simple mode: no login screen. A default local examiner is created on first run (for report
    # attribution and custody); the full multi-user workflow is still available via Advanced mode.
    import getpass
    if user_count(session) == 0:
        try:
            full = getpass.getuser() or "Examiner"
        except Exception:
            full = "Examiner"
        user = create_user(session, "examiner", full, "umfs-local-examiner", "Administrator")
        session.commit()
    else:
        from backend.database.models import User
        from sqlalchemy import select
        user = session.scalar(select(User).where(User.active.is_(True)).order_by(User.id)) \
            or session.scalar(select(User).order_by(User.id))
    session.close()

    from desktop.ui.context import AppContext
    from desktop.ui.simple_window import SimpleWindow
    ctx = AppContext(settings, db, user)
    win = SimpleWindow(ctx)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
