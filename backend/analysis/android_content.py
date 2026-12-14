"""Parsers for `adb shell content query` output (contacts, SMS, call log)."""
from __future__ import annotations

import re

from backend.core.timeutil import from_unix

CONTACT_PHONES_URI = "content://com.android.contacts/data/phones"
CONTACT_EMAILS_URI = "content://com.android.contacts/data/emails"
SMS_URI = "content://sms"
CALLS_URI = "content://call_log/calls"

CONTACT_COLS = ["_id", "contact_id", "display_name", "data1", "data2"]
SMS_COLS = ["_id", "thread_id", "address", "date", "date_sent", "type", "read", "body"]
CALL_COLS = ["_id", "number", "name", "type", "date", "duration"]

SMS_TYPES = {"1": "incoming", "2": "outgoing", "3": "draft", "4": "outbox", "5": "failed", "6": "queued"}
CALL_TYPES = {"1": "incoming", "2": "outgoing", "3": "missed", "4": "voicemail", "5": "rejected", "6": "blocked",
              "7": "answered_externally"}

FAILURE_MARKERS = ("Error while accessing provider", "SecurityException", "Permission Denial",
                   "Unknown URI", "IllegalArgumentException", "java.lang.")


def query_command(uri: str, columns: list[str]) -> str:
    return f"content query --uri {uri} --projection {':'.join(columns)}"


def output_failure(text: str) -> str | None:
    """Return an explanation if the provider refused the query, else None."""
    for marker in FAILURE_MARKERS:
        if marker in text:
            first = next((l for l in text.splitlines() if marker in l), marker)
            return first.strip()[:300]
    return None


def parse_rows(text: str, columns: list[str]) -> list[dict[str, str | None]]:
    """Parse 'Row: N col=value, col=value' lines. Values may contain commas and newlines.

    Splitting only happens before ', <known column>=' so message bodies with commas survive.
    """
    if not text.strip() or text.strip().startswith("No result found"):
        return []
    # Re-join continuation lines (bodies containing newlines).
    records: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if re.match(r"^Row: \d+ ", line):
            records.append(line)
        elif records:
            records[-1] += "\n" + line
    split_re = re.compile(r", (?=(?:%s)=)" % "|".join(re.escape(c) for c in columns))
    rows = []
    for rec in records:
        body = re.sub(r"^Row: \d+ ", "", rec.rstrip("\n"))
        row: dict[str, str | None] = {}
        for part in split_re.split(body):
            if "=" not in part:
                continue
            k, v = part.split("=", 1)
            row[k] = None if v == "NULL" else v
        rows.append(row)
    return rows


def to_contact(row: dict, kind: str) -> dict:
    return {"source_record_id": row.get("contact_id") or row.get("_id") or "",
            "name": row.get("display_name") or "",
            "phone": (row.get("data1") or "") if kind == "phone" else "",
            "email": (row.get("data1") or "") if kind == "email" else ""}


def to_message(row: dict) -> dict:
    return {"source_record_id": row.get("_id") or "", "thread": row.get("thread_id") or "",
            "address": row.get("address") or "", "body": row.get("body") or "",
            "direction": SMS_TYPES.get(row.get("type") or "", "unknown"), "timestamp": from_unix(row.get("date")),
            "read": (row.get("read") == "1") if row.get("read") is not None else None, "service": "SMS"}


def to_call(row: dict) -> dict:
    dur = row.get("duration")
    return {"source_record_id": row.get("_id") or "", "number": row.get("number") or "",
            "name": row.get("name") or "", "call_type": CALL_TYPES.get(row.get("type") or "", "unknown"),
            "timestamp": from_unix(row.get("date")),
            "duration_seconds": int(dur) if dur and dur.isdigit() else None}
