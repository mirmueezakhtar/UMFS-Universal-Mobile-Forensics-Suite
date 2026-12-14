"""Wrapper around libimobiledevice command-line tools."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Callable

from backend.core import tools
from backend.core.config import Settings
from backend.core.tools import CommandResult


def parse_key_values(output: str) -> dict[str, str]:
    """Parse `ideviceinfo` 'Key: Value' output (top-level keys only)."""
    out = {}
    for line in output.splitlines():
        if not line or line.startswith(" ") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        out[k.strip()] = v.strip()
    return out


class IosClient:
    def __init__(self, settings: Settings):
        self.paths = {n: tools.find_imobiledevice(settings, n)
                      for n in ("idevice_id", "ideviceinfo", "idevicepair", "idevicebackup2")}

    @property
    def available(self) -> bool:
        return bool(self.paths["idevice_id"] and self.paths["ideviceinfo"])

    def _run(self, tool: str, *args: str, timeout: float | None = 30) -> CommandResult:
        exe = self.paths.get(tool)
        if not exe:
            return CommandResult([], -2, b"", f"{tool} not found. Install libimobiledevice.")
        return tools.run([exe, *args], timeout=timeout)

    def list_udids(self) -> tuple[list[str], str]:
        res = self._run("idevice_id", "-l", timeout=15)
        if not res.ok:
            return [], res.stderr.strip()
        return [l.strip() for l in res.text.splitlines() if l.strip()], ""

    def info(self, udid: str, domain: str | None = None) -> CommandResult:
        args = ["-u", udid] + (["-q", domain] if domain else [])
        return self._run("ideviceinfo", *args, timeout=30)

    def info_simple(self, udid: str) -> CommandResult:
        """Values readable without pairing (-s / --simple)."""
        return self._run("ideviceinfo", "-u", udid, "-s", timeout=20)

    def validate_pair(self, udid: str) -> CommandResult:
        return self._run("idevicepair", "-u", udid, "validate", timeout=20)

    def pair(self, udid: str) -> CommandResult:
        return self._run("idevicepair", "-u", udid, "pair", timeout=60)

    def backup(self, udid: str, out_dir: Path, on_line: Callable[[str], None] | None = None,
               should_cancel: Callable[[], bool] | None = None) -> tuple[int, str]:
        """Run a full idevicebackup2 backup, streaming output lines. Returns (returncode, tail_of_output)."""
        exe = self.paths.get("idevicebackup2")
        if not exe:
            return -2, "idevicebackup2 not found."
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        proc = subprocess.Popen([exe, "-u", udid, "backup", "--full", str(out_dir)], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
        tail: list[str] = []
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            tail = (tail + [line])[-40:]
            if on_line:
                on_line(line)
            if should_cancel and should_cancel():
                proc.terminate()
                proc.wait(10)
                return -1, "Cancelled by examiner."
        return proc.wait(), "\n".join(tail)
