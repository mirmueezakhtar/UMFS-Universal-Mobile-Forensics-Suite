"""Combined Android + iOS USB device scanner and persistence of device sightings."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core import tools
from backend.core.config import Settings
from backend.core.timeutil import utcnow
from backend.database.models import AcquisitionCapability, Device, DeviceSession

from .android.adapter import AndroidAdapter
from .android.adb import AdbClient
from .base import Capability, DeviceInfo
from .ios.adapter import IosAdapter
from .ios.lockdown import IosClient
from .mtp_adapter import MtpAdapter, PresenceAdapter

log = logging.getLogger(__name__)


@dataclass
class ScanResult:
    devices: list[DeviceInfo] = field(default_factory=list)
    warnings: dict[str, str] = field(default_factory=dict)  # platform -> message


class DeviceScanner:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.reload_tools()

    def reload_tools(self) -> None:
        self.adb = AdbClient(tools.find_adb(self.settings))
        self.android = AndroidAdapter(self.adb)
        self.ios_client = IosClient(self.settings)
        self.ios = IosAdapter(self.ios_client)
        self.mtp = MtpAdapter()
        self.presence = PresenceAdapter()
        if self.adb.available:
            self.adb.start_server()

    def scan(self) -> ScanResult:
        result = ScanResult()
        for adapter in (self.android, self.ios, self.mtp):
            try:
                devs, warn = adapter.scan()
            except Exception as exc:  # a failing platform must not hide the other one
                log.exception("Scan failed for %s", adapter.platform)
                devs, warn = [], str(exc)
            result.devices.extend(devs)
            if warn:
                result.warnings[adapter.platform] = warn
        # Surface phones that are plugged in but not yet usable, so the list is never wrongly empty.
        try:
            already = {d.key for d in result.devices}
            result.devices.extend(self.presence.phantom_devices(already))
        except Exception:
            log.exception("USB presence probe failed")
        return result

    def assess(self, info: DeviceInfo) -> list[Capability]:
        from backend.devices.base import STATE_CONNECTED, STATE_MTP
        if info.state == STATE_CONNECTED:
            return self.presence.assess(info)
        if info.state == STATE_MTP:
            return self.mtp.assess(info)
        return (self.android if info.platform == "android" else self.ios).assess(info)


def upsert_device(session: Session, info: DeviceInfo) -> Device:
    dev = session.scalar(select(Device).where(Device.platform == info.platform, Device.serial == info.serial))
    if dev is None:
        dev = Device(platform=info.platform, serial=info.serial)
        session.add(dev)
    # Only overwrite identification fields with real values; never blank out known data.
    if info.manufacturer:
        dev.manufacturer = info.manufacturer
    if info.model:
        dev.model = info.model
    if info.os_version:
        dev.os_version = info.os_version
    if info.details:
        merged = json.loads(dev.details_json or "{}")
        merged.update(info.details)
        dev.details_json = json.dumps(merged, ensure_ascii=False)
    dev.last_seen = utcnow()
    session.flush()
    return dev


def record_connection(session: Session, info: DeviceInfo) -> Device:
    dev = upsert_device(session, info)
    session.add(DeviceSession(device_id=dev.id, connection_state=info.state))
    session.commit()
    return dev


def record_disconnection(session: Session, platform: str, serial: str) -> None:
    dev = session.scalar(select(Device).where(Device.platform == platform, Device.serial == serial))
    if dev is None:
        return
    open_sessions = session.scalars(select(DeviceSession).where(DeviceSession.device_id == dev.id,
                                                                DeviceSession.disconnected_at.is_(None)))
    for s in open_sessions:
        s.disconnected_at = utcnow()
    session.commit()


def store_capabilities(session: Session, device: Device, caps: list[Capability]) -> None:
    now = utcnow()
    for c in caps:
        session.add(AcquisitionCapability(device_id=device.id, assessed_at=now, category=c.category, name=c.name,
                                          status=c.status, reason=c.reason))
    session.commit()
