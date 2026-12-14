"""Android logical acquisition over authorized ADB."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from backend.analysis import android_content as ac
from backend.analysis.app_artifacts import ACCOUNT_RECORD
from backend.database.models import EvidenceRecord
from backend.devices.android.adb import AdbClient
from backend.evidence.store import lp

from .base import JobContext, ingest_calls, ingest_contacts, ingest_media, ingest_messages

_ACCOUNT_RE = re.compile(r"Account\s*\{name=(?P<name>.*?),\s*type=(?P<type>.*?)\}")

# Shared-storage folders an examiner can select. Paths are relative to /sdcard.
MEDIA_FOLDERS = {
    "DCIM": "Camera (DCIM)",
    "Pictures": "Pictures & screenshots",
    "Movies": "Movies",
    "Music": "Music",
    "Download": "Downloads",
    "Documents": "Documents",
    "Recordings": "Voice recordings",
    "Android/media": "App media (e.g. WhatsApp/Telegram media)",
}

DEFAULT_OPTIONS = {"contacts": True, "sms": True, "calls": True, "apps": True, "logs": True,
                   "folders": ["DCIM", "Pictures", "Download", "Documents"]}

# Shell commands captured as device "logs". Each is preserved verbatim as evidence; a command the device
# refuses is recorded as a failed source rather than hidden.
LOG_CAPTURES = [
    ("System log (logcat)", "logcat -d -v threadtime", "logcat.txt"),
    ("Registered accounts", "dumpsys account", "dumpsys_account.txt"),
    ("Secure settings", "settings list secure", "settings_secure.txt"),
    ("Global settings", "settings list global", "settings_global.txt"),
    ("System settings", "settings list system", "settings_system.txt"),
    ("Network / Wi-Fi state", "dumpsys connectivity", "dumpsys_connectivity.txt"),
    ("Recent app usage", "dumpsys usagestats", "dumpsys_usagestats.txt"),
]


class AndroidLogicalAcquisition:
    def __init__(self, ctx: JobContext, adb: AdbClient, serial: str, options: dict):
        self.ctx, self.adb, self.serial = ctx, adb, serial
        self.opts = {**DEFAULT_OPTIONS, **options}
        self.raw_dir = ctx.job_dir / "original" / "providers"
        self.raw_dir.mkdir(parents=True, exist_ok=True)

    def run(self) -> None:
        state_res = self.adb._cmd(self.serial, "get-state", timeout=15)
        if state_res.text.strip() != "device":
            raise RuntimeError(f"Device {self.serial} is not in authorized 'device' state "
                               f"({state_res.text.strip() or state_res.stderr.strip()}).")
        steps = [("Device properties", self._properties)]
        if self.opts["apps"]:
            steps.append(("Installed packages", self._packages))
        if self.opts["contacts"]:
            steps.append(("Contacts", self._contacts))
        if self.opts["sms"]:
            steps.append(("SMS / MMS", self._sms))
        if self.opts["calls"]:
            steps.append(("Call history", self._calls))
        if self.opts.get("logs", True):
            steps.append(("Device logs", self._logs))
        for folder in self.opts["folders"]:
            steps.append((f"Shared storage: /sdcard/{folder}", lambda f=folder: self._folder(f)))
        for i, (label, fn) in enumerate(steps):
            self.ctx.progress(int(100 * i / len(steps)), label)
            fn()
        self.ctx.progress(100, "Android logical acquisition finished")

    # ------------------------------------------------------------ helpers
    def _capture(self, name: str, command: str, filename: str, category: str, source_type: str):
        """Run a shell command, preserve its raw output as evidence. Returns (src, item|None, text)."""
        src = self.ctx.begin_source(name, source_type, command)
        dest = self.raw_dir / filename
        res = self.adb.shell_to_file(self.serial, command, dest)
        text = dest.read_text(encoding="utf-8", errors="replace") if dest.exists() else ""
        if not res.ok:
            self.ctx.end_source(src, "failed", f"adb exit {res.returncode}: {res.stderr.strip()[:300]}")
            return src, None, text
        failure = ac.output_failure(text) if source_type == "content_provider" else None
        # Raw output is preserved even when the provider refused, so the refusal itself is documented.
        item = self.ctx.store.register(self.ctx.session, job=self.ctx.job, source=src, path=dest,
                                       device_path=command, actor_id=self.ctx.actor_id, category=category)
        if failure:
            self.ctx.end_source(src, "failed", f"Provider refused access: {failure}", items=1)
            return src, None, text
        return src, item, text

    def _properties(self) -> None:
        src, item, text = self._capture("Device properties", "getprop", "getprop.txt", "device_info", "device_property")
        if item:
            self.ctx.end_source(src, "success", items=1, records=text.count("\n"))

    def _packages(self) -> None:
        src, item, text = self._capture("Installed packages", "pm list packages -f -i", "packages.txt", "app_list",
                                        "package_manager")
        if item:
            self.ctx.end_source(src, "success", items=1, records=sum(1 for l in text.splitlines() if l.startswith("package:")))

    def _contacts(self) -> None:
        total, items, failures = 0, 0, []
        for kind, uri in (("phone", ac.CONTACT_PHONES_URI), ("email", ac.CONTACT_EMAILS_URI)):
            src, item, text = self._capture(f"Contacts ({kind})", ac.query_command(uri, ac.CONTACT_COLS),
                                            f"contacts_{kind}.txt", "contacts", "content_provider")
            if item is None:
                failures.append(kind)
                continue
            rows = [ac.to_contact(r, kind) for r in ac.parse_rows(text, ac.CONTACT_COLS)]
            n = ingest_contacts(self.ctx, item, rows)
            self.ctx.end_source(src, "success", items=1, records=n)

    def _sms(self) -> None:
        src, item, text = self._capture("SMS / MMS", ac.query_command(ac.SMS_URI, ac.SMS_COLS), "sms.txt", "messages",
                                        "content_provider")
        if item:
            n = ingest_messages(self.ctx, item, [ac.to_message(r) for r in ac.parse_rows(text, ac.SMS_COLS)])
            self.ctx.end_source(src, "success", items=1, records=n)

    def _calls(self) -> None:
        src, item, text = self._capture("Call history", ac.query_command(ac.CALLS_URI, ac.CALL_COLS), "calls.txt",
                                        "calls", "content_provider")
        if item:
            n = ingest_calls(self.ctx, item, [ac.to_call(r) for r in ac.parse_rows(text, ac.CALL_COLS)])
            self.ctx.end_source(src, "success", items=1, records=n)

    def _logs(self) -> None:
        for name, command, filename in LOG_CAPTURES:
            self.ctx.check_cancel()
            src, item, text = self._capture(name, command, filename, "device_logs", "device_log")
            if item is None:
                continue
            records = text.count("\n")
            # Turn the accounts dump into structured Account records (shown on the Accounts view).
            if command == "dumpsys account":
                seen = set()
                n = 0
                for m in _ACCOUNT_RE.finditer(text):
                    key = (m.group("name"), m.group("type"))
                    if key in seen:
                        continue
                    seen.add(key)
                    self.ctx.session.add(EvidenceRecord(
                        item_id=item.id, record_type=ACCOUNT_RECORD, timestamp=None,
                        data_json=json.dumps({"name": m.group("name"), "type": m.group("type")})))
                    n += 1
                records = n
            self.ctx.end_source(src, "success", items=1, records=records)

    def _folder(self, folder: str) -> None:
        remote = f"/sdcard/{folder}"
        src = self.ctx.begin_source(f"Shared storage: {remote}", "filesystem", remote)
        check = self.adb.shell(self.serial, f"ls -d '{remote}'", timeout=20)
        if not check.ok or "No such file" in check.text:
            self.ctx.end_source(src, "skipped", "Folder does not exist on this device.")
            return
        local_parent = self.ctx.job_dir / "original" / "files" / "sdcard" / Path(folder).parent
        local_parent.mkdir(parents=True, exist_ok=True)
        res = self.adb.pull(self.serial, remote, local_parent)
        local_root = local_parent / Path(folder).name
        count = 0
        files_root = Path(lp(self.ctx.job_dir / "original" / "files"))
        if os.path.isdir(lp(local_root)):
            for dirpath, _dirs, files in os.walk(lp(local_root)):
                for f in files:
                    self.ctx.check_cancel()
                    p = Path(dirpath) / f
                    rel = p.relative_to(files_root).as_posix()
                    item = self.ctx.store.register(self.ctx.session, job=self.ctx.job, source=src, path=p,
                                                   device_path="/" + rel, actor_id=self.ctx.actor_id)
                    ingest_media(self.ctx, item)
                    count += 1
                    if count % 200 == 0:
                        self.ctx.session.commit()
                        self.ctx.progress(-1, f"{remote}: {count} files hashed")
        if res.ok:
            self.ctx.end_source(src, "success", items=count)
        else:
            # adb pull keeps going past unreadable files; record a partial result with the error text.
            self.ctx.end_source(src, "partial" if count else "failed",
                                f"adb pull reported: {(res.stderr or res.text).strip()[-400:]}", items=count)
