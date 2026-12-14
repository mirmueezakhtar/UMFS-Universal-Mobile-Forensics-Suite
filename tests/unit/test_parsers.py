from datetime import datetime

from backend.analysis import android_content as ac
from backend.analysis.ios_backup import attributed_body_text
from backend.core.timeutil import from_mac_absolute, from_unix
from backend.devices.android.adapter import detect_lock_state
from backend.devices.android.adb import parse_devices_l, parse_getprop
from backend.devices.ios.lockdown import parse_key_values


def test_parse_devices_l():
    out = ("* daemon not running; starting now at tcp:5037\n* daemon started successfully\n"
           "List of devices attached\n"
           "R58M00TEST     device usb:1-1 product:x model:SM_G973F device:beyond1 transport_id:1\n"
           "ZY22TEST       unauthorized usb:1-2 transport_id:2\n\n")
    devs = parse_devices_l(out)
    assert [(d.serial, d.state) for d in devs] == [("R58M00TEST", "device"), ("ZY22TEST", "unauthorized")]
    assert devs[0].attrs["model"] == "SM_G973F"


def test_parse_getprop():
    props = parse_getprop("[ro.product.model]: [Pixel 7]\n[ro.build.version.release]: [14]\n[empty]: []\n")
    assert props == {"ro.product.model": "Pixel 7", "ro.build.version.release": "14", "empty": ""}


def test_content_query_handles_commas_and_newlines():
    text = ("Row: 0 _id=5, thread_id=2, address=+15550000001, date=1704067200000, date_sent=0, type=1, read=1, "
            "body=Hello, world\nsecond line\n"
            "Row: 1 _id=6, thread_id=2, address=+15550000001, date=1704067260000, date_sent=0, type=2, read=NULL, body=Hi\n")
    rows = ac.parse_rows(text, ac.SMS_COLS)
    assert len(rows) == 2
    assert rows[0]["body"] == "Hello, world\nsecond line"
    assert rows[1]["body"] == "Hi" and rows[1]["read"] is None
    msg = ac.to_message(rows[1])
    assert msg["direction"] == "outgoing"
    assert msg["timestamp"] == datetime(2024, 1, 1, 0, 1, 0)


def test_content_query_commas_in_body():
    text = "Row: 0 _id=1, thread_id=1, address=123, date=1704067200000, date_sent=0, type=1, read=1, body=a, b, c\n"
    rows = ac.parse_rows(text, ac.SMS_COLS)
    assert rows[0]["body"] == "a, b, c"


def test_content_query_failure_detection():
    assert ac.output_failure("Error while accessing provider:sms\njava.lang.SecurityException: Permission Denial")
    assert ac.output_failure("No result found.") is None
    assert ac.parse_rows("No result found.\n", ac.SMS_COLS) == []


def test_lock_state():
    assert detect_lock_state("  mDreamingLockscreen=true mDreaming=false") == "locked"
    assert detect_lock_state("isStatusBarKeyguard=false") == "unlocked"
    assert detect_lock_state("nothing relevant") == "unknown"


def test_time_conversions():
    assert from_unix(1704067200) == datetime(2024, 1, 1)
    assert from_unix(1704067200000) == datetime(2024, 1, 1)
    assert from_unix(0) is None
    assert from_mac_absolute(725760000) == datetime(2024, 1, 1)
    assert from_mac_absolute(725760000 * 10**9) == datetime(2024, 1, 1)


def test_ideviceinfo_parse():
    kv = parse_key_values("ProductType: iPhone12,1\nProductVersion: 17.2\nSomeDict:\n  Nested: 1\n")
    assert kv["ProductType"] == "iPhone12,1" and "Nested" not in kv


def test_attributed_body():
    blob = b"streamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00\x84\x84\x08NSObject\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01\x2b\x05Hello\x86"
    assert attributed_body_text(blob) == "Hello"
