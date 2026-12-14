"""Thin, testable wrapper around the Android Debug Bridge executable."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from backend.core import tools
from backend.core.tools import CommandResult


@dataclass
class AdbListing:
    serial: str
    state: str
    attrs: dict[str, str]


def parse_devices_l(output: str) -> list[AdbListing]:
    """Parse `adb devices -l` output."""
    result = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("*") or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        attrs = {}
        for token in parts[2:]:
            if ":" in token:
                k, v = token.split(":", 1)
                attrs[k] = v
        result.append(AdbListing(parts[0], parts[1], attrs))
    return result


_PROP_RE = re.compile(r"^\[(?P<k>[^\]]+)\]:\s*\[(?P<v>.*)\]\s*$")


def parse_getprop(output: str) -> dict[str, str]:
    props = {}
    for line in output.splitlines():
        m = _PROP_RE.match(line.strip())
        if m:
            props[m.group("k")] = m.group("v")
    return props


class AdbClient:
    def __init__(self, adb_path: str | None):
        self.adb_path = adb_path

    @property
    def available(self) -> bool:
        return bool(self.adb_path)

    def _cmd(self, serial: str | None, *args: str, timeout: float | None = 60,
             stdout_file: Path | None = None) -> CommandResult:
        if not self.adb_path:
            return CommandResult([], -2, b"", "adb executable not found. Install Android platform-tools.")
        base = [self.adb_path] + (["-s", serial] if serial else [])
        return tools.run(base + list(args), timeout=timeout, stdout_file=stdout_file)

    def start_server(self) -> CommandResult:
        return self._cmd(None, "start-server", timeout=30)

    def devices(self) -> tuple[list[AdbListing], str]:
        res = self._cmd(None, "devices", "-l", timeout=20)
        if not res.ok:
            return [], res.stderr or res.text
        return parse_devices_l(res.text), ""

    def shell(self, serial: str, command: str, timeout: float | None = 60) -> CommandResult:
        return self._cmd(serial, "shell", command, timeout=timeout)

    def shell_to_file(self, serial: str, command: str, dest: Path, timeout: float | None = 300) -> CommandResult:
        # exec-out gives a binary-clean stream (no CRLF translation on old devices).
        return self._cmd(serial, "exec-out", command, timeout=timeout, stdout_file=dest)

    def getprop(self, serial: str) -> dict[str, str]:
        res = self.shell(serial, "getprop", timeout=20)
        return parse_getprop(res.text) if res.ok else {}

    def pull(self, serial: str, remote: str, local: Path, timeout: float | None = None) -> CommandResult:
        # -a preserves the file timestamp and mode from the device.
        return self._cmd(serial, "pull", "-a", remote, str(local), timeout=timeout)
