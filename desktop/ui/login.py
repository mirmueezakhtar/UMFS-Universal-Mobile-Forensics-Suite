"""First-run administrator setup, login and session-unlock dialogs."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout)

from backend.core.config import APP_FULL_NAME, APP_NAME, APP_TAGLINE, APP_VERSION
from backend.security.audit import audit
from backend.security.auth import AuthError, authenticate, create_user, verify_password
from desktop.ui import theme


def _header(lay: QVBoxLayout, subtitle: str) -> None:
    logo = QLabel()
    logo.setPixmap(theme.glyph_icon("integrity", theme.ACCENT, 40).pixmap(46, 46))
    logo.setAlignment(Qt.AlignCenter)
    t = QLabel(APP_NAME)
    t.setObjectName("brand")
    t.setAlignment(Qt.AlignCenter)
    s = QLabel(f"{APP_FULL_NAME} · v{APP_VERSION}")
    s.setObjectName("brandSub")
    s.setAlignment(Qt.AlignCenter)
    tag = QLabel(APP_TAGLINE)
    tag.setObjectName("muted")
    tag.setAlignment(Qt.AlignCenter)
    sub = QLabel(subtitle)
    sub.setAlignment(Qt.AlignCenter)
    sub.setWordWrap(True)
    for w in (logo, t, s, tag):
        lay.addWidget(w)
    lay.addSpacing(12)
    lay.addWidget(sub)


class _Base(QDialog):
    def __init__(self, title: str, subtitle: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} — {title}")
        self.setMinimumWidth(440)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(36, 30, 36, 30)
        _header(self.lay, subtitle)
        self.form = QFormLayout()
        self.form.setSpacing(10)
        self.lay.addSpacing(8)
        self.lay.addLayout(self.form)
        self.err = QLabel("")
        self.err.setObjectName("danger")
        self.err.setWordWrap(True)
        self.lay.addWidget(self.err)
        row = QHBoxLayout()
        self.cancel = QPushButton("Exit")
        self.cancel.clicked.connect(self.reject)
        self.ok = QPushButton("Continue")
        self.ok.setObjectName("primary")
        self.ok.setDefault(True)
        row.addWidget(self.cancel)
        row.addStretch()
        row.addWidget(self.ok)
        self.lay.addLayout(row)

    @staticmethod
    def pw() -> QLineEdit:
        e = QLineEdit()
        e.setEchoMode(QLineEdit.Password)
        return e


class FirstRunDialog(_Base):
    """Creates the first Administrator account."""

    def __init__(self, session, parent=None):
        super().__init__("Initial setup", "No accounts exist yet. Create the administrator account. "
                                          "Every action in UMFS is attributed to a named investigator.", parent)
        self.session = session
        self.user = None
        self.full = QLineEdit()
        self.badge = QLineEdit()
        self.username = QLineEdit()
        self.p1, self.p2 = self.pw(), self.pw()
        self.form.addRow("Full name", self.full)
        self.form.addRow("Badge / staff ID", self.badge)
        self.form.addRow("Username", self.username)
        self.form.addRow("Password", self.p1)
        self.form.addRow("Confirm password", self.p2)
        self.ok.setText("Create administrator")
        self.ok.clicked.connect(self._create)

    def _create(self) -> None:
        if not self.full.text().strip():
            self.err.setText("Full name is required.")
            return
        if self.p1.text() != self.p2.text():
            self.err.setText("Passwords do not match.")
            return
        try:
            self.user = create_user(self.session, self.username.text(), self.full.text(), self.p1.text(),
                                    "Administrator", self.badge.text())
        except ValueError as exc:
            self.err.setText(str(exc))
            return
        audit(self.session, self.user, "user.created", f"user:{self.user.username}", {"role": "Administrator",
                                                                                     "first_run": True})
        self.accept()


class LoginDialog(_Base):
    def __init__(self, session, parent=None):
        super().__init__("Sign in", "Sign in with your investigator account.", parent)
        self.session = session
        self.user = None
        self.username = QLineEdit()
        self.password = self.pw()
        self.form.addRow("Username", self.username)
        self.form.addRow("Password", self.password)
        self.ok.setText("Sign in")
        self.ok.clicked.connect(self._login)

    def _login(self) -> None:
        try:
            self.user = authenticate(self.session, self.username.text(), self.password.text())
        except AuthError as exc:
            audit(self.session, None, "auth.failed", f"user:{self.username.text().strip().lower()}")
            self.err.setText(str(exc))
            self.password.clear()
            return
        audit(self.session, self.user, "auth.login", f"user:{self.user.username}")
        self.accept()


class UnlockDialog(_Base):
    def __init__(self, session, user, parent=None):
        super().__init__("Session locked", f"Session locked for {user.full_name}. Enter your password to continue.",
                         parent)
        self.session, self.user = session, user
        self.password = self.pw()
        self.form.addRow("Password", self.password)
        self.ok.setText("Unlock")
        self.cancel.setText("Sign out")
        self.ok.clicked.connect(self._unlock)

    def _unlock(self) -> None:
        if verify_password(self.password.text(), self.user.password_hash):
            audit(self.session, self.user, "session.unlocked")
            self.accept()
        else:
            audit(self.session, self.user, "session.unlock_failed")
            self.err.setText("Incorrect password.")
            self.password.clear()
