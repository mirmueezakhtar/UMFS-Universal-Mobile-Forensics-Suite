"""Detect phones physically connected over USB, independent of ADB / MTP data access.

Lets UMFS show 'a phone is connected but not yet authorized' instead of an empty list when the
owner has not yet enabled USB debugging or granted file-transfer access. Windows-only; best effort.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass

try:
    import pythoncom
    import win32com.client
    _HAVE = sys.platform == "win32"
except ImportError:  # pragma: no cover
    _HAVE = False

# USB vendor IDs commonly used by phone makers (identification only; never used to bypass anything).
VENDORS = {
    "18D1": "Google", "22B8": "Motorola", "04E8": "Samsung", "2717": "Xiaomi", "2A70": "OnePlus",
    "22D9": "OPPO/Realme/OnePlus", "2D95": "Vivo", "0BB4": "HTC/legacy Android", "12D1": "Huawei",
    "19D2": "ZTE", "1004": "LG", "0FCE": "Sony", "2916": "Infinix/Tecno/itel", "1BBB": "Alcatel",
    "05C6": "Qualcomm (generic Android)", "0E8D": "MediaTek (generic Android)", "05AC": "Apple",
}


@dataclass
class UsbPhone:
    vendor: str
    name: str
    vid: str
    pid: str
    kind: str          # "android_adb" | "mtp" | "apple" | "usb"
    device_id: str


def _wmi():
    pythoncom.CoInitialize()
    try:
        return win32com.client.GetObject("winmgmts:\\\\.\\root\\cimv2")
    except Exception:
        return None


_VIDPID = re.compile(r"VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})")


def connected_phones() -> list[UsbPhone]:
    if not _HAVE:
        return []
    svc = _wmi()
    if svc is None:
        pythoncom.CoUninitialize()
        return []
    seen: dict[str, UsbPhone] = {}
    try:
        for e in svc.ExecQuery("SELECT Name, PNPClass, Service, DeviceID, Status FROM Win32_PnPEntity "
                               "WHERE PNPDeviceID LIKE 'USB%'"):
            did = str(e.DeviceID or "")
            m = _VIDPID.search(did)
            if not m:
                continue
            vid, pid = m.group(1).upper(), m.group(2).upper()
            vendor = VENDORS.get(vid)
            pnpclass = str(e.PNPClass or "")
            service = str(e.Service or "")
            name = str(e.Name or "")
            if vid == "05AC":
                kind = "apple"
            elif service.lower() in ("winusb", "androidusb") or "adb" in name.lower() or pnpclass == "AndroidUsbDeviceClass":
                kind = "android_adb"
            elif pnpclass == "WPD" or service.lower() in ("wudfwpdmtp", "wpdusb"):
                kind = "mtp"
            elif vendor:
                kind = "usb"
            else:
                continue  # unknown vendor and no phone-like class: skip to avoid false positives
            key = f"{vid}:{pid}"
            # Prefer the most informative record per physical device (adb/mtp/apple over bare usb).
            rank = {"android_adb": 3, "apple": 3, "mtp": 2, "usb": 1}
            if key not in seen or rank[kind] > rank[seen[key].kind]:
                seen[key] = UsbPhone(vendor=vendor or f"USB {vid}", name=name, vid=vid, pid=pid, kind=kind,
                                     device_id=did)
    except Exception:
        pass
    finally:
        pythoncom.CoUninitialize()
    return list(seen.values())
