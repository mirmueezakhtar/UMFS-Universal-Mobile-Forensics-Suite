"""Android identification and acquisition-capability assessment."""
from __future__ import annotations

from backend.devices.base import (CAP_AVAILABLE, CAP_NOT_SUPPORTED, CAP_REQUIRES_ACTION, CAP_UNAVAILABLE,
                                  STATE_AUTHORIZED, STATE_OFFLINE, STATE_RECOVERY, STATE_UNAUTHORIZED, Capability,
                                  DeviceInfo)

from .adb import AdbClient, AdbListing

_STATE_MAP = {
    "device": STATE_AUTHORIZED,
    "unauthorized": STATE_UNAUTHORIZED,
    "offline": STATE_OFFLINE,
    "recovery": STATE_RECOVERY,
    "sideload": STATE_RECOVERY,
    "authorizing": STATE_UNAUTHORIZED,
}

DETAIL_PROPS = {
    "ro.product.brand": "Brand",
    "ro.product.device": "Device codename",
    "ro.build.version.sdk": "API level",
    "ro.build.version.security_patch": "Security patch",
    "ro.build.fingerprint": "Build fingerprint",
    "ro.build.id": "Build ID",
    "ro.crypto.state": "Encryption state",
    "ro.crypto.type": "Encryption type",
    "ro.boot.verifiedbootstate": "Verified boot",
    "ro.boot.flash.locked": "Bootloader locked",
    "ro.serialno": "Hardware serial",
    "gsm.operator.alpha": "Network operator",
}


def detect_lock_state(dumpsys_window: str) -> str:
    """Best-effort keyguard detection from `dumpsys window` output. Returns 'unknown' if not determinable."""
    text = dumpsys_window
    for marker in ("mDreamingLockscreen=true", "isStatusBarKeyguard=true", "mShowingLockscreen=true",
                   "KeyguardShowing=true", "keyguardShowing=true"):
        if marker in text:
            return "locked"
    for marker in ("mDreamingLockscreen=false", "isStatusBarKeyguard=false", "mShowingLockscreen=false",
                   "KeyguardShowing=false", "keyguardShowing=false"):
        if marker in text:
            return "unlocked"
    return "unknown"


class AndroidAdapter:
    platform = "android"

    def __init__(self, adb: AdbClient):
        self.adb = adb

    def scan(self) -> tuple[list[DeviceInfo], str]:
        if not self.adb.available:
            return [], "ADB not installed"
        listings, err = self.adb.devices()
        return [self.identify(l) for l in listings], err

    def identify(self, listing: AdbListing) -> DeviceInfo:
        state = _STATE_MAP.get(listing.state, listing.state)
        info = DeviceInfo(platform="android", serial=listing.serial, state=state,
                          model=listing.attrs.get("model", "").replace("_", " "),
                          connection="tcp" if ":" in listing.serial else "usb")
        if state != STATE_AUTHORIZED:
            # Without authorization we can only report what the USB/adb listing itself exposes.
            if state == STATE_UNAUTHORIZED:
                info.error = "Accept the 'Allow USB debugging' prompt on the device screen."
            return info
        props = self.adb.getprop(listing.serial)
        if not props:
            info.error = "Device is authorized but getprop returned no data."
            return info
        info.manufacturer = props.get("ro.product.manufacturer", "")
        info.model = props.get("ro.product.model", info.model)
        info.os_version = f"Android {props.get('ro.build.version.release', '?')}"
        info.details = {label: props[k] for k, label in DETAIL_PROPS.items() if props.get(k)}
        res = self.adb.shell(listing.serial, "dumpsys window", timeout=20)
        info.lock_state = detect_lock_state(res.text) if res.ok else "unknown"
        return info

    def assess(self, info: DeviceInfo) -> list[Capability]:
        caps: list[Capability] = []
        if info.state == STATE_UNAUTHORIZED:
            reason = "USB debugging authorization has not been accepted on the device."
            for name in ("Device identification", "Contacts", "SMS / MMS", "Call history", "Shared storage media"):
                caps.append(Capability("logical", name, CAP_REQUIRES_ACTION, reason))
        elif info.state != STATE_AUTHORIZED:
            for name in ("Device identification", "Logical acquisition"):
                caps.append(Capability("logical", name, CAP_UNAVAILABLE, f"Device state is '{info.state}'."))
        else:
            locked = info.lock_state == "locked"
            caps.append(Capability("logical", "Device identification", CAP_AVAILABLE, "System properties readable via adb."))
            provider_note = ("Read through Android content providers as the adb shell user. Availability depends on "
                             "Android version and OEM; failures are recorded per source.")
            if locked:
                provider_note += " Device appears locked: credential-encrypted user data may be unavailable until unlocked by the owner."
            for name in ("Contacts", "SMS / MMS", "Call history"):
                caps.append(Capability("logical", name, CAP_REQUIRES_ACTION if locked else CAP_AVAILABLE, provider_note))
            caps.append(Capability("logical", "Shared storage media (DCIM, Pictures, Downloads, Documents…)",
                                   CAP_REQUIRES_ACTION if locked else CAP_AVAILABLE,
                                   "Files in /sdcard readable by the shell user."))
            caps.append(Capability("logical", "Installed application list", CAP_AVAILABLE, "pm list packages."))
            caps.append(Capability("logical", "Private application databases (/data/data)", CAP_NOT_SUPPORTED,
                                   "Android sandboxing prevents the adb shell user from reading other apps' private "
                                   "storage on production builds. UMFS does not root or exploit devices."))
        caps.append(Capability("backup", "adb backup", CAP_UNAVAILABLE if info.state != STATE_AUTHORIZED else CAP_REQUIRES_ACTION,
                               "Deprecated since Android 12; most apps opt out. Import owner-exported backups instead."))
        caps.append(Capability("advanced", "Physical / full file-system extraction", CAP_NOT_SUPPORTED,
                               "Requires validated vendor-specific forensic hardware/software. UMFS provides an adapter "
                               "interface but ships no security-bypass methods."))
        caps.append(Capability("advanced", "Deleted data recovery from flash", CAP_NOT_SUPPORTED,
                               "File-based encryption and TRIM make unallocated flash unrecoverable via USB logical access."))
        return caps
