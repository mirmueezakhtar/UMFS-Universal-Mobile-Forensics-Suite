"""iOS identification and acquisition-capability assessment."""
from __future__ import annotations

from backend.devices.base import (CAP_AVAILABLE, CAP_NOT_SUPPORTED, CAP_REQUIRES_ACTION, CAP_UNAVAILABLE,
                                  STATE_AUTHORIZED, STATE_ERROR, STATE_UNPAIRED, Capability, DeviceInfo)

from .lockdown import IosClient, parse_key_values

DETAIL_KEYS = {
    "DeviceName": "Device name",
    "ProductType": "Product type",
    "HardwareModel": "Hardware model",
    "BuildVersion": "Build",
    "SerialNumber": "Serial number",
    "InternationalMobileEquipmentIdentity": "IMEI",
    "PhoneNumber": "Phone number",
    "DeviceClass": "Device class",
    "PasswordProtected": "Passcode set",
    "ActivationState": "Activation state",
}


class IosAdapter:
    platform = "ios"

    def __init__(self, client: IosClient):
        self.client = client

    def scan(self) -> tuple[list[DeviceInfo], str]:
        if not self.client.available:
            return [], "libimobiledevice not installed"
        udids, err = self.client.list_udids()
        return [self.identify(u) for u in udids], err

    def identify(self, udid: str) -> DeviceInfo:
        info = DeviceInfo(platform="ios", serial=udid, state=STATE_UNPAIRED, manufacturer="Apple")
        pair = self.client.validate_pair(udid)
        if pair.ok:
            res = self.client.info(udid)
            if res.ok:
                kv = parse_key_values(res.text)
                info.state = STATE_AUTHORIZED
                info.model = kv.get("ProductType", "")
                info.os_version = f"iOS {kv.get('ProductVersion', '?')}"
                info.details = {label: kv[k] for k, label in DETAIL_KEYS.items() if kv.get(k)}
                pw = kv.get("PasswordProtected", "").lower()
                info.lock_state = "passcode_set" if pw == "true" else ("no_passcode" if pw == "false" else "unknown")
                enc = self.client.info(udid, "com.apple.mobile.backup")
                if enc.ok:
                    will = parse_key_values(enc.text).get("WillEncrypt", "")
                    if will:
                        info.details["Backup encryption enabled"] = will
                return info
            info.state = STATE_ERROR
            info.error = res.stderr.strip() or "ideviceinfo failed"
            return info
        # Not paired: only the unauthenticated subset is readable.
        simple = self.client.info_simple(udid)
        if simple.ok:
            kv = parse_key_values(simple.text)
            info.model = kv.get("ProductType", "")
            info.os_version = f"iOS {kv['ProductVersion']}" if kv.get("ProductVersion") else ""
            info.details = {label: kv[k] for k, label in DETAIL_KEYS.items() if kv.get(k)}
        info.error = "Host is not trusted. Use 'Pair device', then tap 'Trust' and enter the passcode on the iPhone."
        return info

    def assess(self, info: DeviceInfo) -> list[Capability]:
        caps: list[Capability] = []
        if info.state == STATE_AUTHORIZED:
            caps.append(Capability("logical", "Device identification", CAP_AVAILABLE, "Lockdown values readable (paired)."))
            enc = info.details.get("Backup encryption enabled", "").lower() == "true"
            caps.append(Capability(
                "backup", "Full local backup (idevicebackup2)", CAP_AVAILABLE,
                "Creates an iTunes-style backup: contacts, SMS/iMessage, call history, camera roll, notes and "
                "app data that apps include in backups."
                + (" Backup encryption is ON: the owner's backup password is required to analyze content." if enc else "")))
            caps.append(Capability("logical", "Direct file-system browsing (AFC media)", CAP_REQUIRES_ACTION,
                                   "Media folder via AFC; planned for a later phase. Use backup acquisition."))
        elif info.state == STATE_UNPAIRED:
            caps.append(Capability("logical", "Device identification", CAP_REQUIRES_ACTION,
                                   "Only basic values readable until the device trusts this computer."))
            caps.append(Capability("backup", "Full local backup (idevicebackup2)", CAP_REQUIRES_ACTION,
                                   "Pair the device (owner must unlock it and tap Trust) to enable backups."))
        else:
            caps.append(Capability("logical", "Device identification", CAP_UNAVAILABLE, info.error or "Device error."))
            caps.append(Capability("backup", "Full local backup (idevicebackup2)", CAP_UNAVAILABLE, info.error or ""))
        caps.append(Capability("backup", "Import existing iTunes / Finder backup", CAP_AVAILABLE,
                               "Analyze a backup folder already on this computer (no device needed)."))
        caps.append(Capability("advanced", "Full file-system / keychain extraction", CAP_NOT_SUPPORTED,
                               "Requires validated vendor forensic tooling. UMFS does not jailbreak or exploit devices."))
        caps.append(Capability("advanced", "Deleted data recovery from flash", CAP_NOT_SUPPORTED,
                               "iOS per-file encryption keys are destroyed on deletion; unallocated space is unrecoverable."))
        return caps
