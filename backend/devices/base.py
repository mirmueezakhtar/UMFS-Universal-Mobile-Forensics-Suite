"""Platform-neutral device descriptions and capability assessment results."""
from __future__ import annotations

from dataclasses import dataclass, field

# Connection / authorization states shown to the investigator.
STATE_AUTHORIZED = "authorized"           # host trusted: adb "device" / iOS paired
STATE_UNAUTHORIZED = "unauthorized"       # user must accept the prompt on the phone
STATE_OFFLINE = "offline"
STATE_UNPAIRED = "unpaired"
STATE_RECOVERY = "recovery"
STATE_ERROR = "error"
STATE_MTP = "mtp_ready"                   # File-transfer storage is readable over MTP
STATE_CONNECTED = "connected"             # physically connected over USB, not yet usable (needs owner action)

# States that mean "a phone is plugged in" even if no data is accessible yet.
PRESENT_STATES = {STATE_AUTHORIZED, STATE_UNAUTHORIZED, STATE_MTP, STATE_CONNECTED, STATE_UNPAIRED, STATE_RECOVERY}

CAP_AVAILABLE = "available"
CAP_REQUIRES_ACTION = "requires_action"
CAP_UNAVAILABLE = "unavailable"
CAP_NOT_SUPPORTED = "not_supported"


@dataclass
class DeviceInfo:
    platform: str               # "android" | "ios"
    serial: str                 # adb serial or iOS UDID
    state: str
    manufacturer: str = ""
    model: str = ""
    os_version: str = ""
    lock_state: str = "unknown"  # locked / unlocked / passcode_set / unknown
    connection: str = "usb"
    details: dict[str, str] = field(default_factory=dict)
    error: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return (self.platform, self.serial)

    @property
    def display_name(self) -> str:
        name = " ".join(x for x in (self.manufacturer, self.model) if x).strip()
        return name or f"{self.platform.upper()} {self.serial}"


@dataclass
class Capability:
    category: str   # logical / backup / advanced
    name: str
    status: str
    reason: str = ""
