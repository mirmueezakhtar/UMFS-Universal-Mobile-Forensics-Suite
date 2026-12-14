# UMFS: development status (version 0.3.0)

Legend: ✅ done and tested · 🟡 implemented, needs real-device validation · ⬜ not started

## Phase 1: application, navigation, dashboard, cases, database, USB detection
* ✅ PySide6 desktop app, dark theme, 20-page navigation, active-case selector, dashboard
* ✅ Login, first-run administrator, scrypt passwords, lock-out, auto-lock, 4 roles, case-level access
* ✅ All 24 tables in SQLAlchemy plus a versioned migration runner
* ✅ Background device monitor with connect/disconnect sessions and multiple devices

## Phase 2: Android
* ✅ ADB detection, authorization state, identification, capability assessment
* ✅ USB-presence detection: a phone that is plugged in but not yet usable (debugging off / access not granted)
  is shown in Device Manager with step-by-step guidance, instead of an empty list
* 🟡 Logical acquisition via authorized ADB (properties, packages, contacts, SMS, calls, shared storage).
  Parser-tested; validate on authorized test phones (no physical device was available during development)
* 🟡 MTP media acquisition (File transfer mode, no USB debugging): copies photos, videos, audio and documents
  from shared storage with hashing and preserved timestamps. Detection logic is unit-tested; the file-copy path
  needs validation against a physical phone
* ⬜ Import of owner-exported Android backups (Google Takeout / OEM formats)

## Phase 3: iOS
* 🟡 Detection, pairing, live idevicebackup2 backup (needs libimobiledevice + a test iPhone to validate)
* ✅ Existing-backup import. Manifest.db with device-side MBFile timestamps. sms.db / AddressBook / CallHistory
* ✅ Encrypted-backup decryption with the owner's password (keybag, ManifestKey, per-file keys). The password
  is kept in memory only

## Phase 4: evidence processing
* ✅ Unified explorer, record views, media/EXIF metadata, search, export with manifest
* ⬜ Built-in video player and document rendering

## Phase 5: deleted evidence
* ✅ SQLite freelist / freeblock / unallocated / stale-WAL carving with live-row exclusion
* ✅ Historical comparison across acquisitions and backups of the same device
* ✅ Duplicate linking (SHA-256) and file-signature mismatch detection
* ⬜ Structured reconstruction of carved records into rows (currently text fragments with location)

## Phase 6: timeline, integrity, custody, reports
* ✅ Timeline, SHA-256 verification, custody transfers, hash-chained audit log, PDF/CSV/JSON reports

## Phase 7: hardening and distribution
* ✅ PyInstaller one-folder build (`scripts\build.ps1` → `dist\UMFS\UMFS.exe`)
* 🟡 Inno Setup script (`installer\umfs.iss`). Compiles automatically when Inno Setup 6 is installed
* ⬜ Application-level encrypted evidence vault (use BitLocker meanwhile). Retention policies
* ⬜ Code signing of the executable and installer
