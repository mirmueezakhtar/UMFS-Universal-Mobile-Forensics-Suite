"""Tests for MTP / USB-presence detection logic (no physical device required)."""
from backend.core.config import Settings
from backend.devices import mtp, usb_presence
from backend.devices.base import STATE_AUTHORIZED, STATE_CONNECTED, STATE_MTP, DeviceInfo
from backend.devices.mtp_adapter import MtpAdapter, PresenceAdapter
from backend.devices.usb_presence import UsbPhone


def test_serial_from_path_is_stable():
    p = r"::{20D04FE0-3AEA-1069-A2D8-08002B30309D}\\\\?\\usb#vid_22d9&pid_200b#8hdmt8higqbe6tso"
    assert mtp._serial_from_path(p) == mtp._serial_from_path(p)
    assert mtp._serial_from_path(p) != mtp._serial_from_path("other")


def test_mtp_adapter_capabilities():
    caps = MtpAdapter().assess(DeviceInfo("android", "S1", STATE_MTP, model="OPPO A16e"))
    media = next(c for c in caps if "Photos" in c.name)
    assert media.status == "available"
    contacts = next(c for c in caps if "Contacts" in c.name)
    assert contacts.status == "not_supported"  # never claim MTP exposes contacts/SMS


def test_presence_phantom_shows_connected_phone(monkeypatch):
    monkeypatch.setattr(usb_presence, "connected_phones",
                        lambda: [UsbPhone("OPPO/Realme", "OPPO A16e", "22D9", "200B", "mtp", "USB\\...")])
    phantoms = PresenceAdapter().phantom_devices(already=set())
    assert len(phantoms) == 1
    d = phantoms[0]
    assert d.platform == "android" and d.state == STATE_CONNECTED
    assert "Allow access" in d.error  # guidance for the owner


def test_presence_suppressed_when_real_device_present(monkeypatch):
    monkeypatch.setattr(usb_presence, "connected_phones",
                        lambda: [UsbPhone("OPPO", "OPPO A16e", "22D9", "200B", "android_adb", "USB\\...")])
    # A real authorized android device is already listed -> no duplicate phantom.
    assert PresenceAdapter().phantom_devices(already={("android", "ABC123")}) == []


def test_presence_apple_phantom(monkeypatch):
    monkeypatch.setattr(usb_presence, "connected_phones",
                        lambda: [UsbPhone("Apple", "Apple iPhone", "05AC", "12A8", "apple", "USB\\...")])
    phantoms = PresenceAdapter().phantom_devices(already=set())
    assert phantoms[0].platform == "ios" and "Trust" in phantoms[0].error


def test_scanner_merges_phantoms(monkeypatch):
    from backend.devices.detection import DeviceScanner
    monkeypatch.setattr(usb_presence, "connected_phones",
                        lambda: [UsbPhone("Samsung", "Galaxy", "04E8", "6860", "usb", "USB\\...")])
    monkeypatch.setattr(mtp, "list_devices", lambda: [])
    sc = DeviceScanner(Settings())
    # Force the adb/ios adapters to see nothing so only the phantom remains.
    monkeypatch.setattr(sc.android, "scan", lambda: ([], ""))
    monkeypatch.setattr(sc.ios, "scan", lambda: ([], ""))
    devs = sc.scan().devices
    assert [d.model for d in devs] == ["Galaxy"]
    assert devs[0].state == STATE_CONNECTED
