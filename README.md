# UMFS — Universal Mobile Forensics Suite

**Connect. Acquire. Analyze. Recover. Verify. Report.**

UMFS is a Windows desktop application for **authorized** forensic examination of Android phones and iPhones over
USB. It detects connected devices, records the legal authorization, assesses which acquisition methods are
technically available, acquires evidence into a hash-verified vault, parses it, and produces reports.

UMFS does **not** bypass passcodes, defeat encryption, root or jailbreak devices, or use exploits. A locked or
untrusted device gets an accurate capability assessment instead.

Version 0.3.0: Phases 1–7 implemented, including cable-only MTP media acquisition and a packaged installer (see `documentation\STATUS.md`).

![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6)
![Python](https://img.shields.io/badge/python-3.12-3776AB)
![GUI](https://img.shields.io/badge/GUI-PySide6%20(Qt)-41CD52)
![Tests](https://img.shields.io/badge/tests-32%20passing-brightgreen)

---

## How it works

```mermaid
flowchart LR
    A[Connect phone<br/>USB] --> B[Detect & identify<br/>ADB / libimobiledevice / MTP]
    B --> C[Record legal authorization<br/>warrant · court order · consent]
    C --> D[Acquire<br/>Android logical · iOS backup · MTP media]
    D --> E[Evidence vault<br/>read-only originals + SHA-256 manifest]
    E --> F[Analyze<br/>contacts · SMS · calls · media · apps]
    F --> G[Deleted evidence<br/>SQLite carving · history · signatures]
    G --> H[Timeline & search]
    H --> I[Verify integrity<br/>re-hash · custody · audit chain]
    I --> J[Reports<br/>PDF · CSV · JSON]
```

1. **Detect.** A background monitor watches USB. Android phones are found with `adb`, iPhones with
   `libimobiledevice`, and phones in *File transfer* mode through Windows MTP. A phone that is plugged in but not
   yet usable is still shown, with step-by-step guidance.
2. **Assess.** For each device UMFS reports its authorization and lock state and which acquisition methods are
   actually possible. It never promises what it cannot do.
3. **Authorize.** No acquisition runs until a warrant, court order or consent reference is recorded for the case.
4. **Acquire.** Each source (contacts, SMS, call log, every folder) is copied into the evidence vault, hashed with
   SHA-256 and set read-only. The result of each source is logged as *success*, *partial*, *failed* or *skipped*.
5. **Analyze.** Parsers work on copies only and fill the case database (SQLite via SQLAlchemy). Examiners browse
   contacts, messages, call history, photos & videos, documents, app artifacts, EXIF metadata and a unified
   timeline.
6. **Recover.** Deleted-evidence analysis carves SQLite freelists, freeblocks and stale WAL frames, compares older
   and newer backups of the same device, links duplicates and flags file-signature mismatches.
7. **Verify & report.** Hashes can be re-verified at any time. Custody events and a hash-chained audit log record
   who did what and when. Reports are produced as PDF, CSV or JSON, and each report file is hashed too.

## Features

| Area | What you get |
|---|---|
| **Devices** | Android (ADB), iPhone (pairing + `idevicebackup2`), MTP media path, multiple devices at once |
| **Acquisition** | Android logical, live iOS backup, import of existing iTunes/Finder backups, decryption of encrypted iOS backups with the owner's password |
| **Evidence vault** | Read-only originals, working copies, per-job `evidence_manifest.json` with SHA-256 of every file |
| **Analysis** | Contacts, SMS/iMessage, call history, media + EXIF, documents, app artifacts, full-text search |
| **Deleted evidence** | SQLite carving, historical comparison, duplicates, signature checks |
| **Integrity** | Re-verification, chain of custody, tamper-evident hash-chained audit log |
| **Security** | Login with scrypt-hashed passwords, lock-out, auto-lock, 4 roles, case-level access |
| **Reports** | PDF (ReportLab), CSV inventory, JSON export, each hashed and logged |
| **Distribution** | PyInstaller build + Inno Setup installer |

## Project structure

```
UMFS/
├── main.py                 # application entry point
├── backend/
│   ├── devices/            # USB detection: android/ (adb), ios/ (lockdown), mtp, usb_presence
│   ├── acquisition/        # android_logical, android_mtp, ios_backup, job manager
│   ├── evidence/           # evidence vault (hashing, read-only originals, manifests)
│   ├── analysis/           # parsers: Android content, iOS backup + crypto, media, app artifacts
│   ├── recovery/           # SQLite carver, file signatures, deleted-evidence engine
│   ├── timeline/           # unified timeline builder
│   ├── reports/            # PDF / CSV / JSON report generator
│   ├── security/           # authentication, roles, hash-chained audit log
│   ├── database/           # SQLAlchemy models, sessions, migrations
│   └── core/               # config, logging, external tool discovery, time utilities
├── desktop/                # PySide6 GUI: ui/, pages/, components/, assets/
├── tests/                  # unit + integration tests on synthetic data only
├── scripts/                # setup, run, test, build and tool-install PowerShell scripts
├── installer/              # PyInstaller spec + Inno Setup script
└── documentation/          # development status
```

## Legal & ethical use

UMFS is meant for law enforcement, corporate investigators and device owners who have **lawful authority** to
examine a device. It contains no exploits, passcode cracking, encryption bypass, rooting or jailbreaking.
Locked or untrusted devices get an honest capability assessment, nothing more. You are responsible for following
the laws of your jurisdiction.

---

## 1. Installation (Windows, PowerShell)

```powershell
git clone https://github.com/<your-username>/UMFS-Universal-Mobile-Forensics-Suite.git
cd UMFS-Universal-Mobile-Forensics-Suite

# 1. Python 3.12 virtual environment + dependencies
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1

# 2. Android platform-tools (adb), downloaded from Google
powershell -ExecutionPolicy Bypass -File scripts\install_tools.ps1

# 3. Start the application
powershell -ExecutionPolicy Bypass -File scripts\run.ps1
```

Manual equivalent:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

On first start, UMFS asks you to create the **Administrator** account (a password of at least 10 characters
mixing letters with digits or symbols). Every later action is attributed to a named user.

### External tools

| Tool | Needed for | How to install |
|---|---|---|
| **adb** (Android platform-tools) | Android detection and acquisition | `scripts\install_tools.ps1`, or set its path in *Settings* |
| **libimobiledevice** (`idevice_id`, `ideviceinfo`, `idevicepair`, `idevicebackup2` + DLLs) | iPhone detection, pairing, backup | Put a Windows build in `tools\libimobiledevice\` or set the folder in *Settings* |
| **Apple device driver** | Windows ↔ iPhone USB | Install Apple's *Apple Devices* app (or iTunes) |
| **ExifTool** (optional) | Extra video/HEIC metadata | Put `exiftool.exe` in `tools\exiftool\` or set it in *Settings* |

The dashboard and *Settings › Detected tools* show which tools UMFS found.

Data locations (default `%LOCALAPPDATA%\UMFS`, override with `UMFS_DATA_DIR`):

* `umfs.db`: case database (SQLite, WAL mode)
* `evidence\<case>\<job>\original\`: preserved originals (read-only)
* `evidence\<case>\<job>\analysis\`: working copies used by parsers and *Open copy*
* `evidence\<case>\<job>\evidence_manifest.json`: per-job manifest of every file and its SHA-256
* `logs\umfs.log`: diagnostic log

---

## 2. Workflow

1. **New Investigation**: create the case. It becomes the active case in the top bar.
2. **Connect the phone.**
   * Android: enable *Developer options › USB debugging*, connect, and accept the *Allow USB debugging* prompt.
   * iPhone: unlock it, connect, and use *Device Manager › Pair iPhone*. Then tap *Trust* and enter the passcode on the phone.
3. **Device Manager**: review the identification, authorization state, lock state and capability assessment.
   Click **Record authorization** to enter the warrant, court order or consent reference. Acquisition is refused
   without it.
4. **Acquisition Center**: choose the device and the authorization, select the data categories, and start.
   Every source (contacts, SMS, call log, each folder) is recorded as *success*, *partial*, *failed* (with the
   reason) or *skipped*.
   *Import iOS backup* analyzes an existing iTunes/Finder backup folder without a device.
5. **Evidence Explorer, Contacts, Messages, Call History, Photos & Videos, Documents, Timeline, File Metadata,
   Search**: examine the evidence. Double-click a record to jump to the evidence item it came from.
6. **Evidence Integrity**: re-verify every SHA-256 and record custody transfers.
7. **Forensic Reports**: produce a PDF report, CSV inventory or JSON export. Each output is hashed and logged.

---

## 3. What each acquisition method can and cannot do

| Method | Acquires | Cannot acquire |
|---|---|---|
| **Android logical (ADB)** | `getprop` identification, installed-package list, contacts / SMS / call log via content providers (when the OS allows the shell user), shared-storage folders (`DCIM`, `Pictures`, `Download`, `Documents`, `Movies`, `Music`, `Recordings`, `Android/media`) with device timestamps preserved | Private app data in `/data/data` (sandboxed), deleted flash data (file-based encryption + TRIM), anything on a locked device that is credential-encrypted |
| **iOS backup (idevicebackup2)** | Full local backup: Messages (`sms.db`), Contacts (`AddressBook`), Call history, Camera Roll, and other data apps include in backups. **Encrypted** backups are decrypted with the owner-provided backup password | Keychain or full file system; deleted flash data; encrypted backups without the correct password |
| **iOS backup import** | The same, from an existing backup folder; copied into the vault with SHA-256 | Data newer than the backup date |
| **Advanced** | An adapter slot exists for validated vendor tools | No exploit or bypass method ships with UMFS |

### Encrypted iOS backups

If backup encryption is on, enter the owner's backup password in the Acquisition Center. The password stays in
memory for that job only. It is never written to the database, the job options, logs or the audit trail. UMFS
unlocks the backup keybag (PBKDF2 → AES key unwrap), decrypts `Manifest.db` and every file into
`evidence\<case>\<job>\derived\`, and hashes them. The encrypted originals stay preserved as category
`encrypted`, linked to their plaintext by a `decrypted_from` relationship. A wrong password decrypts nothing and
is reported as a failed source.

### Deleted Evidence analysis

*Deleted Evidence › Run deleted-evidence analysis* examines the acquired material of the active case:

* **SQLite carving**: freelist pages, freeblocks, unallocated space in leaf pages, and stale WAL frames. Text
  that still exists in live rows is discarded. What remains is reported as `deleted_remnant`, with page and
  offset. UMFS does not claim which row a fragment came from.
* **Historical comparison**: records and files present in an older acquisition or backup of the same device
  (same UDID or device) but absent from the newest one become `historical`.
* **Duplicates**: byte-identical files are linked as `duplicate_of`.
* **File signatures**: an extension that does not match the content is flagged as `unverified`.

The analysis can be re-run safely; each run replaces the previous results.

---

## 4. Evidence integrity design

* Originals are written once into `original\`, hashed (SHA-256) and set **read-only**. Parsers work only on
  copies in `analysis\` (SQLite WAL/journal companions are copied too).
* Imported backups are copied with streaming hashing, so the recorded hash is the hash of the bytes read from the
  source.
* Each job writes `evidence_manifest.json`. The manifest's own SHA-256 goes into the job coverage, the custody
  log and the report.
* *Chain of custody*: acquisition, verification, export, transfer, report and case-status events, each with the
  actor and time.
* *Audit log*: hash-chained. Each entry commits to the previous entry's hash, so any edit, deletion or reordering
  is detected by **Audit Logs › Verify chain**.
* Timestamps are stored in UTC and shown in local time with the UTC offset, or in UTC (*Settings*). EXIF capture
  times carry no time zone and are labelled *camera local time*. iOS backup file times come from the device's
  MBFile records, never from the time the file was copied.

---

## 5. Testing

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_tests.ps1
```

32 tests run on **synthetic** data only (`tests\fixtures\synthetic_ios_backup.py` builds a fake iOS backup with
clearly fake records). They cover:

* parsers: `adb devices -l`, `getprop`, `content query` (commas and newlines in bodies, refused providers),
  `ideviceinfo`, Apple/Unix time conversion, iOS 16+ `attributedBody`
* security: scrypt password hashing, account lock-out after 5 failures, role permissions, audit-chain tamper
  detection
* integration: full backup import → parsed messages, contacts and calls; EXIF; read-only originals; custody
  events; device-side timestamps; hash mismatch detection after tampering; encrypted backup preserved but not
  parsed; timeline ordering; PDF, CSV and JSON reports; export manifests; refusal to acquire without
  authorization
* encrypted backups: real keybag/AES encryption of the synthetic backup; decryption with the right password,
  clean failure with a wrong one, and a check that the password never appears in the database
* deleted evidence: carving deleted rows from freelist pages and freeblocks, stale WAL frames, live-row
  exclusion, historical comparison between two backups, duplicate links, signature checks
* GUI: the main window opens offscreen and all 20 pages refresh, both empty and with data

**Testing with real devices:** use only devices you own or are authorized to examine. Before you rely on the
Android logical results for a given phone model, validate them against a known test phone.

---

## 6. Building the Windows executable and installer

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

This produces `dist\UMFS\UMFS.exe` (PyInstaller, one-folder build). Anything in `tools\` (adb,
libimobiledevice, ExifTool) is copied next to the executable. If **Inno Setup 6** is installed
(https://jrsoftware.org/isinfo.php), the script also compiles `dist\installer\UMFS-Setup-<version>.exe` from
`installer\umfs.iss`. Uninstalling leaves case data in `%LOCALAPPDATA%\UMFS` untouched.

---

## 7. Status

See `documentation\STATUS.md` for the completed and remaining features of each phase.
