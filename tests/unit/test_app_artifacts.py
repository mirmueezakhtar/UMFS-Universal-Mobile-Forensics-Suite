"""Tests for the app-artifact extraction engine (WhatsApp, browser history, accounts)."""
import sqlite3

from sqlalchemy import select

from backend.analysis.app_artifacts import run_app_artifacts
from backend.database.models import AcquisitionJob, EvidenceRecord, Message


def _case_job(env):
    from tests.conftest import make_case
    case = make_case(env["session"], env["user"])
    job = AcquisitionJob(case_id=case.id, category="logical", method="android_mtp_media",
                         examiner_id=env["user"].id, status="success")
    env["session"].add(job)
    env["session"].commit()
    job.output_dir = str(env["store"].job_root(case.case_number, job.uid))
    env["session"].commit()
    return case, job


def _register(env, job, path, name):
    import shutil
    dest = env["store"].job_root(job.case_id and "CASE-001", job.uid) / "original" / name
    shutil.copy(path, dest)
    return env["store"].register(env["session"], job=job, source=None, path=dest,
                                 device_path=f"MTP::{name}", actor_id=env["user"].id)


def _whatsapp_db(path):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE messages (key_remote_jid TEXT, key_from_me INTEGER, data TEXT, timestamp INTEGER)")
    c.executemany("INSERT INTO messages VALUES (?,?,?,?)", [
        ("923001234567@s.whatsapp.net", 0, "Deal is tonight at the dock", 1700000000000),
        ("923001234567@s.whatsapp.net", 1, "Understood, bringing the package", 1700000100000),
        ("group-xyz@g.us", 0, "", 1700000200000),  # empty body -> skipped
    ])
    c.commit(); c.close()


def _chrome_db(path):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE urls (id INTEGER, url TEXT, title TEXT, visit_count INTEGER, last_visit_time INTEGER)")
    # WebKit microseconds for 2023-11-14T22:13:20Z
    c.execute("INSERT INTO urls VALUES (1,'http://darkmarket.example/login','Market login',4,13345344800000000)")
    c.commit(); c.close()


def test_extracts_whatsapp_and_browser(env, tmp_path):
    case, job = _case_job(env)
    wa = tmp_path / "msgstore.db"; _whatsapp_db(wa)
    ch = tmp_path / "History"; _chrome_db(ch)
    _register(env, job, wa, "msgstore.db")
    _register(env, job, ch, "History")
    env["session"].commit()

    summary = run_app_artifacts(env["session"], env["store"], case.id, env["user"])
    assert summary["whatsapp_messages"] == 2  # empty-body row skipped
    assert summary["browser_history"] == 1

    msgs = env["session"].scalars(select(Message).where(Message.service == "WhatsApp")
                                  .order_by(Message.timestamp)).all()
    assert [m.direction for m in msgs] == ["incoming", "outgoing"]
    assert msgs[0].address == "923001234567"
    assert "dock" in msgs[0].body
    assert msgs[0].timestamp is not None  # millisecond timestamp parsed

    hist = env["session"].scalars(select(EvidenceRecord)
                                  .where(EvidenceRecord.record_type == "browser_history")).all()
    assert len(hist) == 1
    assert hist[0].timestamp is not None and hist[0].timestamp.year == 2023


def test_rerun_is_idempotent(env, tmp_path):
    case, job = _case_job(env)
    wa = tmp_path / "msgstore.db"; _whatsapp_db(wa)
    _register(env, job, wa, "msgstore.db")
    env["session"].commit()
    run_app_artifacts(env["session"], env["store"], case.id, env["user"])
    run_app_artifacts(env["session"], env["store"], case.id, env["user"])
    msgs = env["session"].scalars(select(Message).where(Message.service == "WhatsApp")).all()
    assert len(msgs) == 2  # not duplicated on the second run


def test_dumpsys_account_parser():
    from backend.acquisition.android_logical import _ACCOUNT_RE, LOG_CAPTURES
    text = ("Accounts: 2\n"
            "  Account {name=suspect@gmail.com, type=com.google}\n"
            "  Account {name=+923001234567, type=com.whatsapp}\n")
    found = [(m.group('name'), m.group('type')) for m in _ACCOUNT_RE.finditer(text)]
    assert ("suspect@gmail.com", "com.google") in found
    assert ("+923001234567", "com.whatsapp") in found
    # logcat and dumpsys account are part of the standard log capture set.
    cmds = [c for _, c, _ in LOG_CAPTURES]
    assert "logcat -d -v threadtime" in cmds and "dumpsys account" in cmds
