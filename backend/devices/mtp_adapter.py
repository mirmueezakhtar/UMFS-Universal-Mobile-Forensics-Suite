"""Adapter exposing MTP (File transfer) phones and USB-present phones to the scanner."""
from __future__ import annotations

from backend.devices import mtp, usb_presence
from backend.devices.base import (CAP_AVAILABLE, CAP_NOT_SUPPORTED, CAP_REQUIRES_ACTION, STATE_CONNECTED, STATE_MTP,
                                  Capability, DeviceInfo)

GUIDANCE = {
    "android_adb": ("Android phone connected. To read contacts, SMS and call logs, enable Developer options "
                    "(tap Build number 7 times), turn on USB debugging, then accept the prompt on the phone. "
                    "For photos and files, set the USB mode to 'File transfer'."),
    "mtp": ("Phone connected in File transfer mode. On the phone, unlock it and tap 'Allow access to device data' "
            "so Windows can read its storage, then rescan."),
    "apple": ("Apple device connected. Install libimobiledevice, then use 'Pair device' and tap 'Trust' on the "
              "iPhone to enable backup acquisition."),
    "usb": ("Phone connected but not in a data mode. On the phone, choose USB mode 'File transfer' (and, for full "
            "acquisition, enable USB debugging)."),
}


class MtpAdapter:
    platform = "android"

    def scan(self) -> tuple[list[DeviceInfo], str]:
        devices: list[DeviceInfo] = []
        for d in mtp.list_devices():
            info = DeviceInfo(platform="android", serial=d.serial, state=STATE_MTP, model=d.name,
                              connection="mtp", lock_state="unlocked")
            info.details["Access"] = "File transfer (MTP) storage readable"
            info.details["MTP device"] = d.name
            devices.append(info)
        return devices, ""

    def assess(self, info: DeviceInfo) -> list[Capability]:
        caps = [
            Capability("logical", "Photos, videos & audio (shared storage)", CAP_AVAILABLE,
                       "Readable over MTP from DCIM, Pictures, Movies, Music, WhatsApp media, etc. "
                       "File timestamps are preserved."),
            Capability("logical", "Documents & downloads", CAP_AVAILABLE,
                       "Readable over MTP from Documents, Download and similar folders."),
            Capability("logical", "Contacts / SMS / call history", CAP_NOT_SUPPORTED,
                       "Not exposed over MTP. Enable USB debugging for ADB logical acquisition, or import a backup."),
            Capability("logical", "Private application data", CAP_NOT_SUPPORTED,
                       "Android sandboxing hides other apps' private storage. UMFS does not root or exploit devices."),
            Capability("advanced", "Deleted data recovery from flash", CAP_NOT_SUPPORTED,
                       "File-based encryption and TRIM make deleted flash content unrecoverable over USB."),
        ]
        return caps


class PresenceAdapter:
    """Surfaces phones that are physically connected but not yet usable, so they are never invisible."""
    platform = "presence"

    def phantom_devices(self, already: set[tuple[str, str]]) -> list[DeviceInfo]:
        out: list[DeviceInfo] = []
        has_android = any(p == "android" for p, _ in already)
        has_ios = any(p == "ios" for p, _ in already)
        for ph in usb_presence.connected_phones():
            if ph.kind == "apple":
                if has_ios:
                    continue
                info = DeviceInfo(platform="ios", serial=f"usb:{ph.vid}:{ph.pid}", state=STATE_CONNECTED,
                                  manufacturer="Apple", model=ph.name, connection="usb")
                info.error = GUIDANCE["apple"]
            else:
                if has_android:
                    continue
                info = DeviceInfo(platform="android", serial=f"usb:{ph.vid}:{ph.pid}", state=STATE_CONNECTED,
                                  manufacturer=ph.vendor, model=ph.name, connection="usb")
                info.error = GUIDANCE.get(ph.kind, GUIDANCE["usb"])
            info.details["USB vendor:product"] = f"{ph.vid}:{ph.pid}"
            out.append(info)
            # One phantom per platform is enough to tell the examiner "a phone is plugged in".
            if info.platform == "android":
                has_android = True
            else:
                has_ios = True
        return out

    def assess(self, info: DeviceInfo) -> list[Capability]:
        return [Capability("logical", "Acquisition", CAP_REQUIRES_ACTION, info.error or
                           "The phone must be unlocked and set to a data mode before UMFS can acquire anything.")]
