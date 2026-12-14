import pytest
from sqlalchemy import update

from backend.database.models import AuditLog
from backend.security.audit import audit, verify_chain
from backend.security.auth import AuthError, authenticate, hash_password, validate_password, verify_password


def test_password_hash_roundtrip():
    h = hash_password("Correct-horse-1")
    assert verify_password("Correct-horse-1", h)
    assert not verify_password("wrong", h)
    assert validate_password("short") and validate_password("onlyletterslong")
    assert validate_password("Good-pass-123") is None


def test_authenticate_and_lockout(env):
    s = env["session"]
    assert authenticate(s, "EXAMINER1", "Str0ng-pass!").username == "examiner1"
    for _ in range(5):
        with pytest.raises(AuthError):
            authenticate(s, "examiner1", "bad")
    with pytest.raises(AuthError, match="locked"):
        authenticate(s, "examiner1", "Str0ng-pass!")


def test_audit_chain_detects_tampering(env):
    s, u = env["session"], env["user"]
    for i in range(3):
        audit(s, u, "test.action", f"t{i}", {"n": i})
    assert verify_chain(s).ok
    s.execute(update(AuditLog).where(AuditLog.target == "t1").values(details='{"n": 99}'))
    s.commit()
    res = verify_chain(s)
    assert not res.ok and "modified" in res.message


def test_role_permissions(env):
    from backend.security.auth import create_user
    reviewer = create_user(env["session"], "rev", "Reviewer", "Review-pass-1", "Reviewer")
    assert reviewer.has("evidence.view") and not reviewer.has("device.acquire")
    assert env["user"].has("user.manage")
