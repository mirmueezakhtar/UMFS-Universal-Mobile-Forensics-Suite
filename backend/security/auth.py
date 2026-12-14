"""Password hashing, users, roles and permission checks."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.timeutil import utcnow
from backend.database.models import Case, Permission, Role, User

PERMISSIONS = {
    "case.create": "Create investigations",
    "case.view_all": "View every case, not only assigned ones",
    "case.edit": "Edit case details and status",
    "device.acquire": "Run acquisitions from connected devices",
    "evidence.view": "View evidence",
    "evidence.export": "Export evidence outside the vault",
    "evidence.verify": "Run integrity verification",
    "report.generate": "Generate forensic reports",
    "audit.view": "View audit logs",
    "user.manage": "Manage users and roles",
    "settings.manage": "Change application settings",
}

ROLES = {
    "Administrator": list(PERMISSIONS),
    "Lead Investigator": ["case.create", "case.view_all", "case.edit", "device.acquire", "evidence.view",
                          "evidence.export", "evidence.verify", "report.generate", "audit.view"],
    "Examiner": ["case.create", "device.acquire", "evidence.view", "evidence.verify", "report.generate"],
    "Reviewer": ["evidence.view", "evidence.verify"],
}

MIN_PASSWORD_LENGTH = 10
MAX_FAILED_LOGINS = 5

_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64), n=int(n), r=int(r), p=int(p),
                            dklen=len(base64.b64decode(dk_b64)))
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except (ValueError, TypeError):
        return False


def validate_password(password: str) -> str | None:
    """Return an error message, or None if the password is acceptable."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if password.isalpha() or password.isdigit():
        return "Password must mix letters with digits or symbols."
    return None


def seed_roles(session: Session) -> None:
    perms = {p.code: p for p in session.scalars(select(Permission))}
    for code, desc in PERMISSIONS.items():
        if code not in perms:
            perms[code] = Permission(code=code, description=desc)
            session.add(perms[code])
    for name, codes in ROLES.items():
        role = session.scalar(select(Role).where(Role.name == name))
        if role is None:
            role = Role(name=name)
            session.add(role)
        role.permissions = [perms[c] for c in codes]
    session.commit()


def user_count(session: Session) -> int:
    return session.scalar(select(func.count(User.id))) or 0


def create_user(session: Session, username: str, full_name: str, password: str, role_name: str,
                badge_id: str = "") -> User:
    err = validate_password(password)
    if err:
        raise ValueError(err)
    username = username.strip().lower()
    if not username:
        raise ValueError("Username is required.")
    if session.scalar(select(User).where(User.username == username)):
        raise ValueError("That username already exists.")
    role = session.scalar(select(Role).where(Role.name == role_name))
    if role is None:
        raise ValueError(f"Unknown role {role_name}")
    user = User(username=username, full_name=full_name.strip(), badge_id=badge_id.strip(),
                password_hash=hash_password(password), role=role)
    session.add(user)
    session.commit()
    return user


class AuthError(Exception):
    pass


def authenticate(session: Session, username: str, password: str) -> User:
    user = session.scalar(select(User).where(User.username == username.strip().lower()))
    if user is None:
        raise AuthError("Invalid username or password.")
    if not user.active:
        raise AuthError("This account is disabled.")
    if user.failed_logins >= MAX_FAILED_LOGINS:
        raise AuthError("Account locked after repeated failed logins. An administrator must re-enable it.")
    if not verify_password(password, user.password_hash):
        user.failed_logins += 1
        session.commit()
        raise AuthError("Invalid username or password.")
    user.failed_logins = 0
    user.last_login = utcnow()
    session.commit()
    return user


def visible_cases_query(user: User):
    """Cases the user may open: all with case.view_all, otherwise lead or member cases."""
    q = select(Case).order_by(Case.created_at.desc())
    if user.has("case.view_all"):
        return q
    return q.where((Case.lead_investigator_id == user.id) | Case.members.any(User.id == user.id))


def can_access_case(user: User, case: Case) -> bool:
    return (user.has("case.view_all") or case.lead_investigator_id == user.id
            or any(m.id == user.id for m in case.members))
